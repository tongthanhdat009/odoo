# Part of Odoo. See LICENSE file for full copyright and licensing details.

"""Silence hardcoded OdooBot answers on AI-enabled Discuss channels.

When a channel has the AI agent enabled, the async ``discuss_reply`` job
answers via the LLM gateway. Letting core ``mail.bot`` also answer would
post a canned double-reply, so ``_get_answer`` returns ``None`` there and
defers to the job. All other channels keep the standard core behaviour.
"""

from odoo import models


class MailBot(models.AbstractModel):
    _inherit = 'mail.bot'

    def _get_answer(self, channel, body, values, command=False):
        if getattr(channel.sudo(), 'ai_agent_enabled', False):
            return None
        return super()._get_answer(channel, body, values, command=command)
