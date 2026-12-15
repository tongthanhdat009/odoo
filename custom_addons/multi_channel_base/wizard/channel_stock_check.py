# Part of Odoo. See LICENSE file for full copyright and licensing details.

import math

from odoo import _, fields, models
from odoo.exceptions import UserError


class ChannelStockCheck(models.TransientModel):
    _name = 'channel.stock.check'
    _description = 'Compare shop stock with Odoo'

    channel_id = fields.Many2one('sale.channel', required=True, domain=[('scope_stock', '=', True)])
    sku = fields.Char(string='External SKU', required=True)
    shop_qty = fields.Float(string='Shop available', required=True)

    def action_compare(self):
        self.ensure_one()
        channel = self.channel_id
        if not channel.active or not channel.scope_stock:
            raise UserError(_('Select an active channel with stock access.'))
        if not math.isfinite(self.shop_qty) or self.shop_qty < 0:
            raise UserError(_('Shop available quantity must be non-negative.'))
        sku = self.sku.strip()
        product = self.env['product.product']._channel_resolve(channel, sku)
        if not product:
            raise UserError(_('Unknown SKU: %s', sku))
        data = self.env['channel.sync.alert']._record_stock_check(channel, sku, product, self.shop_qty)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'type': 'warning' if data['mismatch'] else 'success',
                'title': _('Stock mismatch') if data['mismatch'] else _('Quantities match'),
                'message': _('%s · Shop %s · Odoo %s', sku, self.shop_qty, data['qty']),
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
