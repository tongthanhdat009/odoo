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
