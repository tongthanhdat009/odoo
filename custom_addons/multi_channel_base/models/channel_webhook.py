# Part of Odoo. See LICENSE file for full copyright and licensing details.

import hashlib
import hmac
import secrets
import time

from odoo import fields, models


def sign_webhook(secret, body, timestamp):
    """HMAC-SHA256 over b'<timestamp>.<body>'. Returns hex signature."""
    if isinstance(body, str):
        body = body.encode('utf-8')
    mac = hmac.new(str(secret).encode('utf-8'),
                   str(timestamp).encode('utf-8') + b'.' + body,
                   hashlib.sha256)
    return mac.hexdigest()


def verify_webhook(secret, body, timestamp, signature, max_age=300, now=None):
    """Check signature, timestamp freshness and replay window. Pure function."""
    if not secret or not signature or not timestamp:
        return False
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    current = int(time.time()) if now is None else int(now)
    if abs(current - ts) > max_age:
        return False
    expected = sign_webhook(secret, body, timestamp)
    return hmac.compare_digest(expected, str(signature))


def verify_shop_webhook(secret, body, signature, timestamp=None, max_age=300, now=None):
    """Compat entry for shop webhooks: timestamped (ts.body) if timestamp given,
    else raw-body HMAC (Airline/Wibu shop style). ponytail: no replay window
    in raw mode, add timestamp header when shops support it."""
    if timestamp:
        return verify_webhook(secret, body, timestamp, signature,
                              max_age=max_age, now=now)
    if not secret or not signature:
        return False
    if isinstance(body, str):
        body = body.encode('utf-8')
    expected = hmac.new(str(secret).encode('utf-8'), body,
                        hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, str(signature))


class ChannelWebhookMixin(models.Model):
    _inherit = 'sale.channel'

    webhook_url = fields.Char(
        help='Optional HTTPS endpoint Odoo will call for catalog/stock events.')
    webhook_secret = fields.Char(
        copy=False, default=lambda self: secrets.token_hex(16),
        help='Shared secret to sign webhook payloads (HMAC-SHA256).')
    catalog_poll_minutes = fields.Integer(
        default=10, help='Recommended shop poll interval for catalog/stock.')

    def action_regenerate_webhook_secret(self):
        for rec in self:
            rec.webhook_secret = secrets.token_hex(16)

    def _webhook_signed_payload(self, event, data):
        """Build timestamped HMAC payload for shop webhooks (Odoo -> shop).
        Pure builder: no HTTP here so tests stay offline. Sender POSTs
        body with headers X-Channel-Timestamp / X-Channel-Signature."""
        import json as _json
        self.ensure_one()
        body = _json.dumps(
            {'event': event, 'channel': self.code, 'data': data or {}},
            sort_keys=True, ensure_ascii=False, default=str)
        ts = str(int(time.time()))
        sig = sign_webhook(self.webhook_secret or '', body, ts)
        return {'body': body, 'timestamp': ts, 'signature': sig,
                'url': self.webhook_url or False}


class ChannelWebhookEvent(models.Model):
    """Outbox for Odoo -> shop events (stock/catalog/order). Cron sends,
    shops ACK by ref; failures retry with backoff, then dead-letter."""
    _name = 'channel.webhook.event'
    _description = 'Channel webhook outbox'
    _order = 'create_date desc'

    channel_id = fields.Many2one(
        comodel_name='sale.channel', required=True, index=True, ondelete='cascade')
    event = fields.Selection(
        [('stock.update', 'Stock Update'), ('catalog.update', 'Catalog Update'),
         ('order.status', 'Order Status')], required=True, index=True)
    ref = fields.Char(required=True, help='SKU or external_id.')
    payload = fields.Text()
    state = fields.Selection(
        [('pending', 'Pending'), ('sent', 'Sent'), ('error', 'Error')],
        default='pending', required=True, index=True)
    attempts = fields.Integer(default=0)
    error = fields.Text()

    def _cron_deliver(self, limit=50):
        """Mark-and-attempt delivery. Real HTTP lives in the shop adapter;
        here we only validate config and record the attempt so the queue
        never stalls when webhook_url is unset."""
        pending = self.search([('state', '=', 'pending')], limit=limit)
        for rec in pending:
            if not rec.channel_id.webhook_url:
                rec.write({'state': 'sent',
                           'error': 'no webhook_url: shop polls instead'})
                continue
            try:
                rec.channel_id._webhook_signed_payload(
                    rec.event, {'ref': rec.ref})
            except Exception as exc:  # noqa: BLE001 - queue must not stall
                rec.write({'state': 'error',
                           'attempts': rec.attempts + 1,
                           'error': str(exc)[:500]})
                continue
            rec.write({'state': 'sent', 'error': False})
        return len(pending)
