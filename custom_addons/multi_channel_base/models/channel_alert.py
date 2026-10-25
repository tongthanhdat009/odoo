# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo import fields, models


class ChannelSyncAlert(models.Model):
    """Deduped operational alerts (missing SKU maps, ...). One open alert per
    (channel, kind, ref): the cron never spams duplicates."""
    _name = 'channel.sync.alert'
    _description = 'Channel sync alert'
    _order = 'create_date desc'

    channel_id = fields.Many2one(
        comodel_name='sale.channel', required=True, index=True, ondelete='cascade')
    kind = fields.Selection(
        [('missing_map', 'Missing SKU map')], required=True, index=True)
    ref = fields.Char(required=True, help='SKU or external reference.')
    state = fields.Selection(
        [('new', 'New'), ('acknowledged', 'Acknowledged'), ('resolved', 'Resolved')],
        default='new', required=True, index=True)

    _open_alert_uniq = models.Constraint(
        'unique(channel_id, kind, ref)', 'Alert already open for this reference.')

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
        seen = set()
        Product = self.env['product.product'].sudo()
        for log in logs:
            sku = (log.error or '').split('Unknown SKU:', 1)[-1].strip()[:128]
            if not sku or (log.channel_id.id, sku) in seen:
                continue
            seen.add((log.channel_id.id, sku))
            if Product._channel_resolve(log.channel_id, sku):
                continue
            exists = self.sudo().search([
                ('channel_id', '=', log.channel_id.id),
                ('kind', '=', 'missing_map'),
                ('ref', '=', sku),
                ('state', 'in', ('new', 'acknowledged')),
            ], limit=1)
            if not exists:
                self.sudo().create({
                    'channel_id': log.channel_id.id,
                    'kind': 'missing_map',
                    'ref': sku,
                })
                created += 1
        return created
