# Part of Odoo. See LICENSE file for full copyright and licensing details.

from psycopg2 import IntegrityError

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare


class ChannelSyncAlert(models.Model):
    """Deduped operational alerts (missing SKU maps, ...). One open alert per
    (channel, kind, ref): the cron never spams duplicates."""
    _name = 'channel.sync.alert'
    _description = 'Channel sync alert'
    _order = 'create_date desc'

    channel_id = fields.Many2one(
        comodel_name='sale.channel', required=True, index=True, ondelete='cascade')
    kind = fields.Selection(
        [('missing_map', 'Missing SKU map'), ('stock_mismatch', 'Stock mismatch')],
        required=True, index=True)
    ref = fields.Char(required=True, help='SKU or external reference.')
    shop_qty = fields.Float(string='Shop available', readonly=True)
    odoo_qty = fields.Float(string='Odoo available', readonly=True)
    checked_at = fields.Datetime(readonly=True)
    state = fields.Selection(
        [('new', 'New'), ('acknowledged', 'Acknowledged'), ('resolved', 'Resolved')],
        default='new', required=True, index=True)

    _open_alert_uniq = models.Constraint(
        'unique(channel_id, kind, ref)', 'Alert already open for this reference.')

    @api.model
    def _record_stock_check(self, channel, sku, product, shop_qty):
        odoo_qty = product._channel_free_qty(channel, sku, product)
        mismatch = bool(float_compare(shop_qty, odoo_qty, precision_rounding=product.uom_id.rounding))
        alert = self.search([
            ('channel_id', '=', channel.id), ('kind', '=', 'stock_mismatch'), ('ref', '=', sku),
        ], limit=1)
        values = {'shop_qty': shop_qty, 'odoo_qty': odoo_qty, 'checked_at': fields.Datetime.now()}
        if alert:
            if not mismatch:
                values['state'] = 'resolved'
            elif alert.state == 'resolved':
                values['state'] = 'new'
            alert.write(values)
        elif mismatch:
            try:
                with self.env.cr.savepoint():
                    self.create(dict(values, channel_id=channel.id, kind='stock_mismatch', ref=sku))
            except IntegrityError:
                raise UserError(_('A concurrent stock report was recorded. Please retry.'))
        return {'sku': sku, 'qty': odoo_qty, 'shop_qty': shop_qty, 'mismatch': mismatch}

    def _cron_missing_map_alerts(self, since_hours=24):
        """Scan recent failed pushes for unknown SKUs and open one alert per
        (channel, sku) that still cannot be resolved. Returns alert count."""
        from datetime import timedelta
        cutoff = fields.Datetime.to_string(
            fields.Datetime.now() - timedelta(hours=since_hours))
        logs = self.env['channel.order.log'].sudo().search([
            ('state', '=', 'error'),
            ('create_date', '>=', cutoff),
            ('error', '=like', 'Unknown SKU:%'),
        ])
        created = 0
        alerts = self.sudo().search([('kind', '=', 'missing_map'), ('state', '!=', 'resolved')])
        Product = self.env['product.product'].sudo()
        for alert in alerts:
            if Product._channel_resolve(alert.channel_id, alert.ref):
                alert.state = 'resolved'
        seen = set()
        for log in logs:
            sku = (log.error or '').split('Unknown SKU:', 1)[-1].strip()[:128]
            if not sku or (log.channel_id.id, sku) in seen:
                continue
            seen.add((log.channel_id.id, sku))
            if Product._channel_resolve(log.channel_id, sku):
                continue
            alert = self.sudo().search([
                ('channel_id', '=', log.channel_id.id),
                ('kind', '=', 'missing_map'),
                ('ref', '=', sku),
            ], limit=1)
            if alert.state == 'resolved':
                alert.state = 'new'
                created += 1
            elif not alert:
                self.sudo().create({
                    'channel_id': log.channel_id.id,
                    'kind': 'missing_map',
                    'ref': sku,
                })
                created += 1
        return created
