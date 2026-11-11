# Part of Odoo. See LICENSE file for full copyright and licensing details.

"""Discuss bot: answer channel messages with the AI gateway agent.

Enable per discuss.channel (AI Agent + sale channel for tenant scope).
New user messages enqueue a channel.sync.job ('discuss_reply', async via
the 1-minute cron); the job calls POST {gateway}/agent/run and posts the
answer as OdooBot. The bot never answers its own messages."""

import json
import logging

import requests

from odoo import _, api, fields, models
from odoo.tools.mail import html2plaintext

_logger = logging.getLogger(__name__)

GATEWAY_PARAM = 'channel_ai.gateway_url'
GATEWAY_DEFAULT = 'http://localhost:8090'
DISCUSS_FALLBACK_PARAM = 'channel_ai.discuss_fallback'
REPLY_BUDGET_SECONDS = 90


def _odoobot_id(env):
    return env['ir.model.data']._xmlid_to_res_id('base.partner_root')


class DiscussChannel(models.Model):
    _inherit = 'discuss.channel'

    ai_agent_enabled = fields.Boolean(
        string='AI Agent', default=False,
        help='OdooBot answers new messages in this channel via the AI gateway.')
    ai_sale_channel_id = fields.Many2one(
        comodel_name='sale.channel', string='AI Sale Channel',
        ondelete='set null',
        help='Tenant scope sent to the gateway (channel_code).')

    def _message_post_after_hook(self, message, msg_vals):
        res = super()._message_post_after_hook(message, msg_vals)
        for channel in self:
            channel._enqueue_ai_reply(message, msg_vals)
        return res

    def _enqueue_ai_reply(self, message, msg_vals):
        if not self.ai_agent_enabled or not self.ai_sale_channel_id:
            return False
        if self.env.context.get('skip_ai_reply'):
            return False
        if (msg_vals.get('author_id') == _odoobot_id(self.env)
                or msg_vals.get('message_type') != 'comment'):
            return False
        task = html2plaintext(message.body or '').strip()[:2000]
        if not task:
            return False
        payload = json.dumps({
            'discuss_channel_id': self.id,
            'message_id': message.id,
            'task': task,
        })
        try:
            self.env['channel.sync.job'].create({
                'channel_id': self.ai_sale_channel_id.id,
                'operation': 'discuss_reply',
                'external_id': 'discuss:%d:%d' % (self.id, message.id),
                'payload': payload,
            })
        except Exception:  # noqa: BLE001 - duplicate enqueue is harmless
            _logger.exception('enqueue discuss_reply failed')
            return False
        return True
