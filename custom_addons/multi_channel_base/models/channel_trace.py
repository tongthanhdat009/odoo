# Part of Odoo. See LICENSE file for full copyright and licensing details.

import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Agent tool allowlist. Mirrored in ai_gateway/agent.py; the server enforces
# it on every trace call. Anything else is rejected, never executed.
AGENT_TOOLS = [
    ('catalog.search', 'Catalog Search'),
    ('stock.get', 'Stock Get'),
    ('order.get', 'Order Get'),
    ('order.push.draft', 'Order Push Draft'),
    ('invoice.status', 'Invoice Status'),
]
AGENT_TOOL_CODES = {code for code, _ in AGENT_TOOLS}
BANNED_TOOL_MARKERS = ('chain_of_thought', 'reasoning', 'system_prompt', 'secret')

_EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
_PHONE_RE = re.compile(r'(?<!\d)(?:\+?\d[\d .\-()]{7,}\d)(?!\d)')


def mask_pii(text):
    """Mask email/phone before storing trace text. Mirrors ai_gateway mask."""
    text = _EMAIL_RE.sub('[redacted-email]', text or '')
    return _PHONE_RE.sub('[redacted-phone]', text)


class ChannelAgentTrace(models.Model):
    """Append-only log of agent tool calls. Stores masked summaries only:
    no chain-of-thought, no secrets, no raw PII. Size-capped."""
    _name = 'channel.agent.trace'
    _description = 'Channel agent trace'
    _order = 'create_date desc'

    correlation_id = fields.Char(required=True, index=True)
    channel_id = fields.Many2one(
        comodel_name='sale.channel', index=True, ondelete='cascade')
    tool = fields.Selection(selection=AGENT_TOOLS, required=True, index=True)
    ref = fields.Char()
    ok = fields.Boolean(default=True)
    error = fields.Char()
    latency_ms = fields.Integer()
    approval = fields.Selection(
        [('na', 'N/A'), ('pending', 'Pending'), ('approved', 'Approved'),
         ('denied', 'Denied')], default='na', required=True)

    def _check_payload(self, summary):
        if not isinstance(summary, str):
            raise UserError(_('Trace summary must be text.'))
        if len(summary) > 2000:
            raise UserError(_('Trace summary too large (max 2000).'))
        lowered = summary.lower()
        for marker in BANNED_TOOL_MARKERS:
            if marker in lowered:
                raise UserError(_('Trace must not contain %s.') % marker)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('ref'):
                vals['ref'] = mask_pii(vals['ref'])[:128]
            if vals.get('error'):
                vals['error'] = mask_pii(vals['error'])[:500]
            if vals.get('correlation_id'):
                vals['correlation_id'] = mask_pii(vals['correlation_id'])[:128]
        return super().create(vals_list)
