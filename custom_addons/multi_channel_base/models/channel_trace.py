# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo import _, fields, models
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
