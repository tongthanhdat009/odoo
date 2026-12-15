# Part of Odoo. See LICENSE file for full copyright and licensing details.

from datetime import timedelta

from odoo import api, fields, models


class ChannelApiAudit(models.Model):
    """Per-request audit trail for channel APIs.

    Never stores API keys, tokens, payment data or raw PII — only the
    channel, operation, business ref, outcome and a payload hash.
    Doubles as the DB-backed rate-limit counter, so limits hold across
    multiple workers (approximate under exact-window races, by design).
    """
    _name = 'channel.api.audit'
    _description = 'Channel API request audit'
    _order = 'create_date desc'

    channel_id = fields.Many2one(
        comodel_name='sale.channel', index=True, ondelete='cascade')
    channel_code = fields.Char(index=True)
    operation = fields.Selection(
        [('order_push', 'Order Push'), ('stock', 'Stock'),
         ('stock_check', 'Stock Check'),
         ('catalog', 'Catalog'), ('order_read', 'Order Read'),
         ('order_cancel', 'Order Cancel'), ('confirm', 'Confirm'),
         ('invoice', 'Invoice'), ('payment', 'Payment'),
         ('refund', 'Refund'), ('return', 'Return'),
         ('reconcile', 'Reconcile'), ('webhook', 'Webhook'),
         ('requeue', 'Requeue')],
        required=True, index=True)
    ref = fields.Char(help='external_id or SKU, never PII.')
    state = fields.Selection(
        [('ok', 'OK'), ('error', 'Error')], default='ok', required=True, index=True)
    error_code = fields.Char()
    latency_ms = fields.Integer()
    correlation_id = fields.Char(index=True)
    payload_hash = fields.Char()

    @api.model
    def _check_rate_limit(self, channel):
        """True if the channel may proceed. Counts this model's rows, so it
        works across workers (approximate under exact-window races, by design)."""
        limit = channel.rate_limit or 0
        if not limit:
            return True
        window = channel.rate_window or 60
        since = fields.Datetime.to_string(
            fields.Datetime.now() - timedelta(seconds=window))
        count = self.sudo().search_count([
            ('channel_id', '=', channel.id),
            ('create_date', '>=', since),
        ])
        return count < limit

    def _cron_retention(self):
        """Delete audit rows older than the configured retention (days)."""
        days = 90
        try:
            days = int(self.env['ir.config_parameter'].sudo().get_param(
                'channel.audit_retention_days', '90'))
        except (TypeError, ValueError):
            days = 90
        if days <= 0:
            return 0
        cutoff = fields.Datetime.to_string(
            fields.Datetime.now() - timedelta(days=days))
        old = self.search([('create_date', '<', cutoff)])
        n = len(old)
        old.unlink()
        return n
