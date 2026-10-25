# Part of Odoo. See LICENSE file for full copyright and licensing details.

import secrets

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class SaleChannel(models.Model):
    _name = 'sale.channel'
    _description = 'External Sales Channel'
    _order = 'code'

    code = fields.Char(required=True, index=True, help='e.g. wibu, onlinemarket, airline')
    name = fields.Char(required=True)
    api_key = fields.Char(required=True, copy=False, default=lambda self: secrets.token_hex(16))
    active = fields.Boolean(
        default=True, help='Uncheck to revoke API access immediately.')
    company_id = fields.Many2one(
        comodel_name='res.company', required=True,
        default=lambda self: self.env.company)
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

    _code_uniq = models.Constraint('unique(code)', 'Channel code must be unique.')

    @api.constrains('rate_limit', 'rate_window')
    def _check_rate(self):
        for rec in self:
            if rec.rate_limit < 0 or (rec.rate_limit and rec.rate_window <= 0):
                raise ValidationError(_('Rate limit must be >= 0 and window > 0.'))

    def action_regenerate_key(self):
        for rec in self:
            rec.api_key = secrets.token_hex(16)


class ChannelProductMap(models.Model):
    _name = 'channel.product.map'
    _description = 'SKU mapping: Odoo product <-> external SKU'

    channel_id = fields.Many2one(comodel_name='sale.channel', required=True, ondelete='cascade')
    product_id = fields.Many2one(comodel_name='product.product', required=True, ondelete='cascade')
    external_sku = fields.Char(required=True, index=True)

    _channel_sku_uniq = models.Constraint(
        'unique(channel_id, external_sku)', 'External SKU must be unique per channel.')
    _channel_product_uniq = models.Constraint(
        'unique(channel_id, product_id)', 'Product already mapped for this channel.')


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
