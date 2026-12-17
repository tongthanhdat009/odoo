# Part of Odoo. See LICENSE file for full copyright and licensing details.

import hashlib
import math
import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command

PAYMENT_METHODS = [
    ('cod', 'Cash on Delivery'),
    ('bank', 'Bank Transfer'),
    ('vnpay', 'VNPay'),
    ('internal', 'Internal'),
    ('unknown', 'Unknown'),
]
PAYMENT_METHOD_CODES = {code for code, _ in PAYMENT_METHODS}

CHANNEL_STATUS = [
    ('pending', 'Pending'),
    ('done', 'Done'),
    ('error', 'Error'),
]
# Allowed integration-status transitions. 'done' is terminal; 'error' may be
# retried back to 'pending' by a new push, then to 'done' on success.
CHANNEL_STATUS_TRANSITIONS = {
    'pending': ('done', 'error'),
    'error': ('pending',),
    'done': (),
}


class SaleOrderChannel(models.Model):
    _inherit = 'sale.order'

    channel_id = fields.Many2one(comodel_name='sale.channel', index=True, ondelete='set null', copy=False)
    external_id = fields.Char(index=True, copy=False)
    payment_method = fields.Selection(
        selection=PAYMENT_METHODS, default='unknown', required=True, index=True,
        help='How the shopper paid. Informational only: never marks the '
             'order as paid. Payment is recorded via account.payment.')
    channel_status = fields.Selection(
        selection=CHANNEL_STATUS, default='pending', required=True, index=True, copy=False,
        help='Integration status of the channel push.')

    def _approval_snapshot(self):
        self.ensure_one()
        lines = [(line.product_id.id, line.name, line.product_uom_qty, line.product_uom_id.id,
                  line.price_unit, line.discount, line.tax_ids.ids) for line in self.order_line]
        values = (self.company_id.id, self.channel_id.id, self.external_id, self.partner_id.id,
                  self.currency_id.id, self.amount_total, lines)
        return hashlib.sha256(repr(values).encode()).hexdigest()

    is_airline_order = fields.Boolean(compute='_compute_is_airline_order')

    @api.depends('channel_id.code')
    def _compute_is_airline_order(self):
        for order in self:
            order.is_airline_order = order.channel_id.sudo().code == 'airline'

    def write(self, vals):
        if {'channel_id', 'external_id', 'company_id'} & vals.keys():
            for order in self.filtered('channel_id'):
                if (vals.get('channel_id', order.channel_id.id) != order.channel_id.id
                        or vals.get('external_id', order.external_id) != order.external_id
                        or vals.get('company_id', order.company_id.id) != order.company_id.id):
                    raise UserError(self.env._('Kênh, mã đơn và công ty của đơn đã nhập phải được giữ cố định.'))
        return super().write(vals)

    @api.constrains('state', 'channel_id')
    def _require_airline_approval(self):
        from .channel_job import _check_confirm_approval

        for order in self.filtered(lambda rec: rec.state == 'sale' and rec.channel_id.sudo().code == 'airline'):
            allowed, _suggestion_id = _check_confirm_approval(self.env, order.channel_id.sudo(), order, request=False)
            if not allowed:
                raise UserError(self.env._('Đơn Airline cần quản lý duyệt trước khi xác nhận.'))

    def action_request_channel_approval(self):
        from .channel_job import _check_confirm_approval

        self.ensure_one()
        self.check_access('write')
        if (self.channel_id.code != 'airline' or self.state not in ('draft', 'sent')
                or self.channel_id.company_id != self.company_id):
            raise UserError(self.env._('Chỉ có thể gửi duyệt đơn Airline đang chờ xác nhận.'))
        approved, _suggestion_id = _check_confirm_approval(self.env, self.channel_id, self)
        message = self.env._('Đơn đã được duyệt.') if approved else self.env._('Đã gửi đơn tới mục Duyệt đơn từ kênh.')
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'message': message, 'type': 'success'}}

    @api.model
    def _channel_orders_by_ref(self, channel, refs):
        orders = self.search([
            ('channel_id', '=', channel.id), ('company_id', '=', channel.company_id.id),
            ('external_id', 'in', refs),
        ])
        grouped = orders.grouped('external_id')
        result = {ref: matches for ref, matches in grouped.items() if len(matches) == 1}
        duplicates = grouped.keys() - result.keys()
        if duplicates:
            # Older copies can share a reference. Only the original push can disambiguate them.
            logs = self.env['channel.order.log'].search([
                ('channel_id', '=', channel.id), ('external_id', 'in', list(duplicates)),
                ('state', '=', 'done'), ('sale_order_id', '!=', False),
            ])
            for log in logs:
                if log.sale_order_id in grouped[log.external_id]:
                    result[log.external_id] = log.sale_order_id
        return result

    def _channel_set_status(self, new_status):
        allowed = CHANNEL_STATUS_TRANSITIONS.get(self.channel_status, ())
        if new_status not in allowed:
            raise UserError(
                _('Invalid channel status transition: %s -> %s',
                  self.channel_status, new_status))
        self.channel_status = new_status

    def _channel_lifecycle(self):
        """Map the real sale/stock/account states to one integration stage.

        Stages: cancel, draft, confirmed, delivered, invoiced, paid.
        No single Odoo field holds this; it is derived, never stored."""
        self.ensure_one()
        if self.state == 'cancel':
            stage = 'cancel'
        elif self.state in ('draft', 'sent'):
            stage = 'draft'
        else:
            stage = 'confirmed'
            if getattr(self, 'delivery_status', False) == 'full':
                stage = 'delivered'
            if self.invoice_status == 'invoiced':
                stage = 'invoiced'
                invoices = self.invoice_ids.filtered(
                    lambda m: m.move_type == 'out_invoice')
                if invoices and all(
                        inv.payment_state == 'paid' for inv in invoices):
                    stage = 'paid'
        return {
            'stage': stage,
            'sale_state': self.state,
            'delivery_status': getattr(self, 'delivery_status', False) or None,
            'invoice_status': self.invoice_status,
        }

    def _channel_validate_item(self, channel, item):
        """Validate one push line. Returns (product, qty, price)."""
        if not isinstance(item, dict):
            raise UserError(_('Invalid item, must be an object: %r', item))
        sku = (item.get('sku') or '').strip() if isinstance(item.get('sku'), str) else ''
        if not sku:
            raise UserError(_('Item SKU is required: %r', item))
        try:
            qty = float(item.get('qty', 1))
        except (TypeError, ValueError, OverflowError):
            raise UserError(_('Invalid qty for SKU %s: %r', sku, item.get('qty')))
        if not math.isfinite(qty) or qty <= 0 or isinstance(item.get('qty'), bool):
            raise UserError(_('Qty must be > 0 for SKU %s: %r', sku, item.get('qty')))
        try:
            price = float(item.get('price_vnd', 0))
        except (TypeError, ValueError, OverflowError):
            raise UserError(_('Invalid price_vnd for SKU %s: %r', sku, item.get('price_vnd')))
        if price < 0 or not math.isfinite(price * qty) or isinstance(item.get('price_vnd'), bool):
            raise UserError(_('price_vnd must be >= 0 for SKU %s: %r', sku, item.get('price_vnd')))
        product = self.env['product.product'].sudo()._channel_resolve(channel, sku)
        if not product and channel.code == 'airline' and re.fullmatch(r'(?:FLIGHT-[0-9]+-[0-9]+|SVC-[0-9]+)', sku):
            service = channel.airline_service_id
            if service.active and service.type == 'service' and service.company_id == channel.company_id:
                product = service
        if not product:
            raise UserError(_('Unknown SKU: %s', sku))
        return product, qty, price

    def _channel_create_order(self, channel, external_id, items, customer, payment_method, note=''):
        # Build the whole order in the channel's company: the product/line
        # company check compares against env.companies, not the order company.
        order_env = self.sudo().with_context(allowed_company_ids=[channel.company_id.id])
        Partner = order_env.env['res.partner']
        if payment_method not in PAYMENT_METHOD_CODES or payment_method == 'unknown':
            raise UserError(_('Invalid payment_method: %r', payment_method))
        if not isinstance(customer, dict):
            raise UserError(_('Invalid customer, must be an object.'))
        email = (customer.get('email') or '').strip() if isinstance(customer.get('email'), str) else ''
        phone = (customer.get('phone') or '').strip() if isinstance(customer.get('phone'), str) else ''
        partner = None
        partner_domain = [('company_id', 'in', [False, channel.company_id.id])]
        if email:
            partner = Partner.search(partner_domain + [('email', '=', email)], limit=1)
        if not partner and phone:
            partner = Partner.search(partner_domain + [('phone', '=', phone)], limit=1)
        if not partner:
            partner = Partner.create({
                'company_id': channel.company_id.id,
                'name': customer.get('name') or _('Channel customer'),
                'email': email or False,
                'phone': phone or False,
            })
        lines = []
        collected = 0
        for it in items:
            product, qty, price = order_env._channel_validate_item(channel, it)
            collected += qty * price
            line = {
                'product_id': product.id,
                'product_uom_qty': qty,
                'price_unit': price,
            }
            if product == channel.airline_service_id:
                line['name'] = f"{product.name} · {it['sku']}"
            lines.append(Command.create(line))
        order = order_env.create({
            'partner_id': partner.id,
            'company_id': channel.company_id.id,
            'channel_id': channel.id,
            'external_id': external_id,
            'payment_method': payment_method,
            'channel_status': 'done',
            'client_order_ref': '%s/%s' % (channel.code, external_id),
            'order_line': lines,
            'note': note or False,
        })
        if channel.shop_prices_included:
            order._channel_apply_collected_total(collected)
        return order

    def _channel_apply_collected_total(self, collected):
        self.ensure_one()
        for line in self.order_line:
            taxes = line.tax_ids
            if not taxes or all(taxes.mapped('price_include')):
                continue
            details = taxes._get_tax_details(
                line.price_unit, line.product_uom_qty, special_mode='total_included',
                rounding_method='round_globally', product=line.product_id, product_uom=line.product_uom_id,
            )
            included = sum(tax['tax_amount'] for tax in details['taxes_data'] if tax['tax'].price_include)
            line.price_unit = (details['total_excluded'] + included) / line.product_uom_qty
        if self.currency_id.name != 'VND' or self.currency_id.compare_amounts(self.amount_total, collected):
            raise UserError(_('Tổng đơn sau thuế khác số tiền shop gửi. Kiểm tra thuế và làm tròn.'))


class ProductProductChannel(models.Model):
    _inherit = 'product.product'

    def _channel_resolve(self, channel, sku):
        if not sku:
            return None
        mapping = self.env['channel.product.map'].sudo().search(
            [('channel_id', '=', channel.id), ('external_sku', '=', sku)], limit=1)
        if mapping:
            product = mapping.product_id
            if product.company_id and product.company_id != channel.company_id:
                return None
            return product
        return self.sudo().search([
            ('default_code', '=', sku),
            ('company_id', 'in', [False, channel.company_id.id]),
        ], limit=1)

    def _channel_lookup(self, channel, sku):
        """Return (product_or_None, resolved) for one SKU on this channel.
        Resolved is False only when neither a map nor a default_code matched,
        so callers can refuse to treat an unknown SKU as zero stock."""
        product = self._channel_resolve(channel, sku)
        return product, bool(product)

    def _channel_free_qty(self, channel, sku, product=None):
        """Available-to-sell for one SKU: on-hand minus reserved (free_qty),
        scoped to the channel company. Incoming/forecast stock excluded.
        Pass product from _channel_lookup to skip a second resolution."""
        if product is None:
            product = self._channel_resolve(channel, sku)
        if not product:
            return 0.0
        # Stock aggregates all allowed warehouses. with_company() adds to that set.
        return product.with_context({}, allowed_company_ids=[channel.company_id.id]).free_qty
