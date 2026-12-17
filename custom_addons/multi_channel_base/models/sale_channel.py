# Part of Odoo. See LICENSE file for full copyright and licensing details.

import secrets

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


OPS_METRICS = {
    'order_error_count': ('channel.order.log', 'action_channel_order_log', [('state', '=', 'error')]),
    'job_error_count': ('channel.sync.job', 'action_channel_sync_job', [('state', 'in', ('error', 'dead'))]),
    'stock_mismatch_count': ('channel.sync.alert', 'action_channel_sync_alert',
                             [('kind', '=', 'stock_mismatch'), ('state', '!=', 'resolved')]),
    'reconcile_count': ('channel.payment.reconcile', 'action_channel_payment_reconcile',
                        [('state', '!=', 'confirmed')]),
}


class SaleChannel(models.Model):
    _name = 'sale.channel'
    _description = 'External Sales Channel'
    _order = 'code'

    code = fields.Char(required=True, index=True, help='e.g. wibu, onlinemarket, airline')
    name = fields.Char(required=True)
    api_key = fields.Char(required=True, copy=False, default=lambda self: secrets.token_hex(16),
                          groups='base.group_system')
    active = fields.Boolean(
        default=True, help='Uncheck to revoke API access immediately.')
    company_id = fields.Many2one(
        comodel_name='res.company', required=True,
        default=lambda self: self.env.company)
    currency_id = fields.Many2one(
        comodel_name='res.currency', related='company_id.currency_id',
        readonly=True, store=True)
    journal_id = fields.Many2one(
        comodel_name='account.journal',
        domain="[('type', 'in', ('bank', 'cash')), ('company_id', '=', company_id)]",
        help='Default bank/cash journal for ordinary reconciliation (no VNPay/bank auto).')
    rate_limit = fields.Integer(
        default=120, help='Max API calls per rate window. 0 means unlimited.')
    rate_window = fields.Integer(
        default=60, help='Rate-limit window in seconds.')
    scope_catalog = fields.Boolean(default=True, help='Allow catalog/product reads.')
    scope_stock = fields.Boolean(default=True, help='Allow stock reads.')
    scope_order_read = fields.Boolean(default=True, help='Allow order reads.')
    scope_order_write = fields.Boolean(default=True, help='Allow pushes, cancels, enqueues.')
    scope_ai = fields.Boolean(default=False, help='Allow AI suggest/trace calls. Off by default.')
    agent_approve_over = fields.Float(
        default=0.0,
        help='Orders above this untaxed/total amount need an approved approval '
             'suggestion before confirm. 0 disables the rule (admin sets per company).')
    auto_invoice = fields.Boolean(
        default=False,
        help='Paid pushes auto-run confirm, create invoice plus post, register payment.')
    shop_prices_included = fields.Boolean(string='Giá shop đã gồm thuế', default=False, groups='base.group_system')
    airline_service_id = fields.Many2one(
        'product.product', string='Dịch vụ vé và tiện ích Airline', groups='base.group_system',
        domain="[('type', '=', 'service'), ('company_id', '=', company_id)]")
    order_log_ids = fields.One2many('channel.order.log', 'channel_id')
    sync_job_ids = fields.One2many('channel.sync.job', 'channel_id')
    sync_alert_ids = fields.One2many('channel.sync.alert', 'channel_id')
    reconcile_ids = fields.One2many('channel.payment.reconcile', 'channel_id')
    order_error_count = fields.Integer(compute='_compute_ops_counts')
    job_error_count = fields.Integer(compute='_compute_ops_counts')
    stock_mismatch_count = fields.Integer(compute='_compute_ops_counts')
    reconcile_count = fields.Integer(compute='_compute_ops_counts')

    _code_uniq = models.Constraint('unique(code)', 'Channel code must be unique.')

    @api.depends('order_log_ids.state', 'sync_job_ids.state', 'sync_alert_ids.kind',
                 'sync_alert_ids.state', 'reconcile_ids.state')
    def _compute_ops_counts(self):
        for field, (model, _action, domain) in OPS_METRICS.items():
            counts = dict(self.env[model]._read_group(
                [('channel_id', 'in', self.ids)] + domain, ['channel_id'], ['__count']))
            for channel in self:
                channel[field] = counts.get(channel, 0)

    def action_open_issues(self):
        self.ensure_one()
        self.check_access('read')
        _model, action_id, domain = OPS_METRICS[self.env.context['metric']]
        action = self.env['ir.actions.actions']._for_xml_id('multi_channel_base.' + action_id)
        action['domain'] = [('channel_id', '=', self.id)] + domain
        action['context'] = {'default_channel_id': self.id}
        return action

    @api.constrains('rate_limit', 'rate_window')
    def _check_rate(self):
        for rec in self:
            if rec.rate_limit < 0 or (rec.rate_limit and rec.rate_window <= 0):
                raise ValidationError(_('Rate limit must be >= 0 and window > 0.'))

    def action_regenerate_key(self):
        for rec in self:
            rec.api_key = secrets.token_hex(16)

    @api.constrains('company_id', 'airline_service_id', 'code')
    def _check_airline_service(self):
        for channel in self:
            service = channel.sudo().airline_service_id
            if service and (channel.code != 'airline' or service.type != 'service'
                            or service.company_id != channel.company_id):
                raise ValidationError(_('Chọn sản phẩm dịch vụ thuộc công ty Airline.'))

    def _channel_default_journal(self):
        """Company-scoped bank/cash journal for ordinary reconciliation.
        Never auto-creates VNPay/bank online journals."""
        self.ensure_one()
        if self.journal_id and self.journal_id.company_id == self.company_id \
                and self.journal_id.type in ('bank', 'cash'):
            return self.journal_id
        journal = self.env['account.journal'].sudo().search([
            ('type', 'in', ('bank', 'cash')),
            ('company_id', '=', self.company_id.id),
        ], limit=1)
        return journal

    @api.constrains('journal_id', 'company_id')
    def _check_journal_company(self):
        for rec in self:
            if rec.journal_id and rec.journal_id.company_id != rec.company_id:
                raise ValidationError(
                    _('Journal %s must belong to channel company %s.')
                    % (rec.journal_id.name, rec.company_id.name))
            if rec.journal_id and rec.journal_id.type not in ('bank', 'cash'):
                raise ValidationError(
                    _('Channel journal must be bank or cash (ordinary reconciliation only).'))


class ChannelProductMap(models.Model):
    _name = 'channel.product.map'
    _description = 'SKU mapping: Odoo product <-> external SKU'

    channel_id = fields.Many2one(comodel_name='sale.channel', required=True, ondelete='cascade')
    product_id = fields.Many2one(comodel_name='product.product', required=True, ondelete='cascade')
    external_sku = fields.Char(required=True, index=True)
    stock_verified = fields.Boolean(readonly=True, copy=False, groups='base.group_system')
    verified_qty = fields.Float(readonly=True, copy=False, groups='base.group_system')
    last_shop_check = fields.Datetime(string='Shop kiểm tra lần cuối', readonly=True, copy=False, index=True)

    def _prepare_create_values(self, vals_list):
        prepared = super()._prepare_create_values(vals_list)
        if not self.env.su and any(vals.get('last_shop_check') for vals in prepared):
            raise AccessError(self.env._('Thời điểm kiểm tra do shop cung cấp.'))
        return prepared

    def write(self, vals):
        if not self.env.su and 'last_shop_check' in vals:
            raise AccessError(self.env._('Thời điểm kiểm tra do shop cung cấp.'))
        if {'channel_id', 'product_id', 'external_sku'} & vals.keys():
            self.check_access('write')
            self.sudo().write({'stock_verified': False, 'verified_qty': 0, 'last_shop_check': False})
        return super().write(vals)

    _channel_sku_uniq = models.Constraint(
        'unique(channel_id, external_sku)', 'External SKU must be unique per channel.')
    _channel_product_uniq = models.Constraint(
        'unique(channel_id, product_id)', 'Product already mapped for this channel.')

    @api.constrains('product_id', 'channel_id')
    def _check_product_company(self):
        for rec in self:
            if rec.product_id.company_id and rec.product_id.company_id != rec.channel_id.company_id:
                raise ValidationError(_('The product must be shared or belong to the channel company.'))


class ChannelOrderLog(models.Model):
    _name = 'channel.order.log'
    _description = 'Inbound order push log (idempotent by external_id)'
    _order = 'create_date desc'

    channel_id = fields.Many2one(comodel_name='sale.channel', required=True, ondelete='cascade')
    external_id = fields.Char(required=True, index=True)
    payload = fields.Text()
    payload_hash = fields.Char(
        index=True,
        help='SHA256 of the canonical push payload. Same key + different '
             'hash means a conflicting retry, not a duplicate.')
    state = fields.Selection(
        [('done', 'Done'), ('error', 'Error')],
        default='done', required=True, index=True)
    error = fields.Text()
    sale_order_id = fields.Many2one(comodel_name='sale.order', ondelete='set null')

    _channel_external_uniq = models.Constraint(
        'unique(channel_id, external_id)', 'Duplicate push for this external order.')
