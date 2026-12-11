# Odoo Multi-Channel & AI Gateway

Odoo fork extending ERP workflows with a multi-channel e-commerce sync module and a FastAPI AI Gateway.

Live demo: https://odoo.jadt.io.vn/

## Architecture

- **`custom_addons/multi_channel_base`** — Odoo as source of truth for catalog/stock sync, async job queue (`confirm`, `invoice`, `refund`, `return`, `payment`), HMAC-signed 2-way webhooks (`channel.webhook.event`), dead-letter queue, reconciliation, and 90-day audit logs.
- **`ai_gateway`** — FastAPI service connecting OpenAI-compatible LLMs to 5 allowlisted Odoo tools via the channel API (no direct DB writes), backed by 100+ unit and agent evaluation tests.

## Quick Start (AI Gateway)

```bash
# Run offline unit + agent eval tests
ai_gateway/.venv/bin/python -m pytest ai_gateway/tests/ -q

# Run gateway service
ODOO_BASE_URL=http://odoo:8069 ODOO_API_KEY=<channel_key> \
GATEWAY_API_KEY=<local_key> ai_gateway/.venv/bin/python -m uvicorn ai_gateway.app:app
```
