from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Domain


MANAGERS = 'sales_team.group_sale_manager'


def _customer_orders(channel, partner):
    return [
        ('company_id', '=', channel.company_id.id),
        ('channel_id', '=', channel.id),
        ('partner_id', '=', partner.id),
    ]


class CustomerLink(models.Model):
    _name = 'channel.hub.customer.link'
    _description = 'Liên kết khách hàng đã xác minh'
    _rec_name = 'partner_id'
    _order = 'create_date desc'

    channel_id = fields.Many2one('sale.channel', 'Kênh gốc', required=True, ondelete='cascade')
    partner_id = fields.Many2one('res.partner', 'Khách hàng', required=True, ondelete='cascade')
    peer_channel_id = fields.Many2one('sale.channel', 'Kênh liên kết', required=True, ondelete='cascade')
    peer_partner_id = fields.Many2one('res.partner', 'Khách tại kênh liên kết', required=True, ondelete='cascade')
    verified = fields.Boolean('Tôi đã xác minh hai hồ sơ thuộc cùng một khách hàng')

    _unique_pair = models.UniqueIndex(
        '((LEAST(channel_id, peer_channel_id)), (GREATEST(channel_id, peer_channel_id)), '
        '(CASE WHEN channel_id < peer_channel_id THEN partner_id ELSE peer_partner_id END), '
        '(CASE WHEN channel_id < peer_channel_id THEN peer_partner_id ELSE partner_id END))',
        'Hai hồ sơ đã được liên kết.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        links = super().create(vals_list)
        for link in links:
            if not link.verified or link.channel_id == link.peer_channel_id:
                raise ValidationError(self.env._('Cần xác minh khách hàng tại hai kênh khác nhau.'))
            for channel, partner in [(link.channel_id, link.partner_id), (link.peer_channel_id, link.peer_partner_id)]:
                channel.check_access('read')
                partner.check_access('read')
                if not self.env['sale.order'].search(_customer_orders(channel, partner), limit=1):
                    raise ValidationError(self.env._('Khách hàng cần có đơn tại kênh đã chọn.'))
        return links


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    hub_activity_ids = fields.Many2many('sale.order', compute='_compute_hub_customer', groups=MANAGERS)
    hub_receipt_ids = fields.Many2many('channel.shop.order', compute='_compute_hub_customer', groups=MANAGERS)
    hub_link_ids = fields.Many2many('channel.hub.customer.link', compute='_compute_hub_customer', groups=MANAGERS)
    hub_net = fields.Float('Thực chi sau hoàn (VND)', digits=(16, 0), compute='_compute_hub_customer', groups=MANAGERS)
    hub_purchases = fields.Integer('Đơn đã mua', compute='_compute_hub_customer', groups=MANAGERS)
    hub_recent = fields.Integer('Đơn mua trong 90 ngày', compute='_compute_hub_customer', groups=MANAGERS)
    hub_last_purchase = fields.Datetime('Lần mua gần nhất', compute='_compute_hub_customer', groups=MANAGERS)
    hub_support = fields.Boolean(compute='_compute_hub_support', groups=MANAGERS)

    @api.depends_context('uid')
    def _compute_hub_support(self):
        enabled = 'jadt.request' in self.env and self.env['jadt.request'].has_access('read')
        for order in self:
            order.hub_support = enabled

    def action_hub_support(self):
        self.ensure_one()
        self.check_access('read')
        if not self.env.user.has_group(MANAGERS) or not self.hub_support or not self.channel_id:
            raise ValidationError(self.env._('Cần quyền đọc phiếu hỗ trợ và hồ sơ khách hàng.'))
        pairs = {(row.company_id.id, row.partner_id.id) for row in self.hub_activity_ids}
        domain = Domain.OR([
            [('company_id', '=', company), ('partner_id', '=', partner)] for company, partner in pairs
        ])
        return {
            'type': 'ir.actions.act_window', 'name': self.env._('Lịch sử hỗ trợ'),
            'res_model': 'jadt.request', 'views': [(False, 'list'), (False, 'form')],
            'domain': list(domain & Domain('kind', '!=', 'feedback')),
            'context': {'create': False, 'edit': False, 'delete': False},
        }

    def _hub_link_domain(self):
        self.ensure_one()
        return [
            ('channel_id.company_id', 'in', self.env.companies.ids),
            ('peer_channel_id.company_id', 'in', self.env.companies.ids),
            '|', '&', ('channel_id', '=', self.channel_id.id), ('partner_id', '=', self.partner_id.id),
            '&', ('peer_channel_id', '=', self.channel_id.id), ('peer_partner_id', '=', self.partner_id.id),
        ]

    def action_hub_links(self):
        self.ensure_one()
        self.check_access('read')
        self.env['channel.hub.customer.link'].check_access('read')
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Liên kết đã xác minh'),
            'res_model': 'channel.hub.customer.link',
            'views': [(False, 'list'), (False, 'form')],
            'domain': self._hub_link_domain(),
            'context': {'default_channel_id': self.channel_id.id, 'default_partner_id': self.partner_id.id},
        }

    @api.depends('partner_id', 'channel_id', 'company_id')
    @api.depends_context('allowed_company_ids', 'uid')
    def _compute_hub_customer(self):
        since = fields.Datetime.now() - timedelta(days=90)
        for order in self:
            links = self.env['channel.hub.customer.link'].search(order._hub_link_domain())
            domains = [_customer_orders(order.channel_id, order.partner_id)] if order.channel_id else []
            for link in links:
                if link.channel_id == order.channel_id:
                    domains.append(_customer_orders(link.peer_channel_id, link.peer_partner_id))
                else:
                    domains.append(_customer_orders(link.channel_id, link.partner_id))
            activity = self.search(Domain.OR(domains), order='date_order desc, id desc')
            receipts = self.env['channel.shop.order'].search([
                ('sale_order_id', 'in', activity.ids), ('company_id.currency_id.name', '=', 'VND'),
            ]).filtered(lambda row: row.channel_id == row.sale_order_id.channel_id
                        and row.company_id == row.sale_order_id.company_id
                        and row.external_id == row.sale_order_id.external_id)
            purchases = receipts.filtered(lambda row: row.status in ('paid', 'partial_refund') and row.net > 0)
            order.hub_link_ids = links
            order.hub_activity_ids = activity
            order.hub_receipt_ids = receipts
            order.hub_net = sum(receipts.mapped('net'))
            order.hub_purchases = len(purchases)
            order.hub_recent = len(purchases.filtered(lambda row: row.ordered_at >= since))
            order.hub_last_purchase = purchases[:1].ordered_at
