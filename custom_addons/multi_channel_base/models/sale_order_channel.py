# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo import _, fields, models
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

    channel_id = fields.Many2one(comodel_name='sale.channel', index=True, ondelete='set null')
    external_id = fields.Char(index=True)
    payment_method = fields.Selection(
        selection=PAYMENT_METHODS, default='unknown', required=True, index=True,
        help='How the shopper paid. Informational only: never marks the '
             'order as paid. Payment is recorded via account.payment.')
    channel_status = fields.Selection(
        selection=CHANNEL_STATUS, default='pending', required=True, index=True,
        help='Integration status of the channel push.')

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
        except (TypeError, ValueError):
            raise UserError(_('Invalid qty for SKU %s: %r', sku, item.get('qty')))
        if qty <= 0:
            raise UserError(_('Qty must be > 0 for SKU %s: %r', sku, item.get('qty')))
        try:
            price = float(item.get('price_vnd', 0))
        except (TypeError, ValueError):
            raise UserError(_('Invalid price_vnd for SKU %s: %r', sku, item.get('price_vnd')))
        if price < 0:
            raise UserError(_('price_vnd must be >= 0 for SKU %s: %r', sku, item.get('price_vnd')))
        product = self.env['product.product'].sudo()._channel_resolve(channel, sku)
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
        for it in items:
            product, qty, price = order_env._channel_validate_item(channel, it)
            lines.append(Command.create({
                'product_id': product.id,
                'product_uom_qty': qty,
                'price_unit': price,
            }))
        # P0: order stays a draft quotation. No confirm, no delivery, no invoice.
        # `note` carries the shopper free-text note only, never payment data.
        return order_env.create({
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
