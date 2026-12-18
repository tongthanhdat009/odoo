# Part of Odoo. See LICENSE file for full copyright and licensing details.

# ruff: noqa: I001 - import order is load order: base models first,
# extensions (_inherit) after, otherwise the registry cannot resolve parents.
from . import sale_channel
from . import sale_order_channel
from . import channel_audit
from . import channel_alert
from . import channel_webhook
from . import channel_job
from . import channel_ai
from . import channel_trace
from . import channel_reconcile
from . import channel_discuss_bot
from . import mail_bot
from . import shop_report
from . import channel_hub
from . import hub_customer
from . import hub_operator
from . import channel_menu
