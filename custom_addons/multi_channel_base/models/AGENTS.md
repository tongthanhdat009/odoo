# models

**Parent context:** `../AGENTS.md`
**Generated:** 2026-10-30 · **Updated:** 2026-10-30

## Purpose
All persistent models of `multi_channel_base`: `sale.channel` master + `_inherit sale.order` extension + operational models (jobs, audit, alerts, AI, traces, webhook secret).

## Key Files
| File | Description |
|------|-------------|
| `sale_channel.py` | `sale.channel` (code/key/company/scopes/rate), `channel.product.map`, `channel.order.log` unique `(channel, external_id)` |
| `sale_order_channel.py` | `_inherit sale.order`: `channel_id/external_id/payment_method/channel_status`, order creation + lifecycle, company-scoped stock |
| `channel_job.py` | `channel.sync.job`: async `confirm/create_invoice/post_invoice/register_payment`, SKIP LOCKED claim, backoff, dead-letter, requeue |
| `channel_audit.py` | `channel.api.audit` per-request log + DB-backed rate limit, 90-day retention |
| `channel_alert.py` | `channel.sync.alert` dedup missing-map alerts + 30m cron |
| `channel_ai.py` | `channel.ai.suggestion` human-gated suggestions, `SUGGESTION_ALLOWLIST` (never financial/stock/order fields) |
| `channel_trace.py` | `channel.agent.trace` agent tool-call log, allowlist enforced, no CoT |
| `channel_webhook.py` | HMAC sign/verify, channel webhook secret |
| `__init__.py` | Load order: base models before `_inherit` extensions |

## For AI Agents

### Working In This Directory
- `_sql_constraints` ignored in Odoo 19 — use `models.Constraint`/`UniqueIndex`; call `env.flush_all()` before raw SQL reads.
- New AI-appliable field = extend `SUGGESTION_ALLOWLIST` in `channel_ai.py` only.
- New async work = `channel.sync.job` operation + `_run_<op>` handler (idempotent, `UserError` = permanent, other exceptions = retry).

### Testing Requirements
- See `../tests/`; never point runs at `odoo_prod`.

## Dependencies

### Internal
- `sale_management, stock, account` (see `../__manifest__.py`)

## Manual Notes
