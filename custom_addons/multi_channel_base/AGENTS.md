# multi_channel_base

## Purpose
Central ERP hub: Odoo is master (product/stock/accounting) for 3 external
shops that push orders in and pull stock/catalog out. One Odoo DB, one
`sale.channel` + one company per shop (`wibu`, `onlinemarket`, `airline`).
Contract: `SYNC_CONTRACT.md`. No core patches — pure `_inherit` + new models.

## Key Files
| File | Description |
|------|-------------|
| `__manifest__.py` | `19.0.1.5.0`, depends `sale_management, stock, account` |
| `SYNC_CONTRACT.md` | HTTP contract (auth, errors, idempotency, lifecycle, scopes) |
| `models/sale_channel.py` | `sale.channel` (code/key/company/scopes/rate), `channel.product.map`, `channel.order.log` |
| `models/sale_order_channel.py` | `_inherit sale.order`: `channel_id/external_id/payment_method/channel_status`, order creation, lifecycle mapping, company-scoped stock |
| `models/channel_audit.py` | Per-request audit + DB-backed rate limit + 90-day retention |
| `models/channel_job.py` | Async queue: `confirm/create_invoice/post_invoice/register_payment`, SKIP LOCKED claim, backoff, dead-letter, requeue |
| `models/channel_alert.py` | Dedup missing-map alerts + 30m cron |
| `models/channel_ai.py` | Human-gated AI suggestions (allowlist, stale check) |
| `models/channel_trace.py` | Agent tool-call log (allowlist enforced, no-CoT) |
| `models/channel_webhook.py` | HMAC sign/verify, channel webhook secret |
| `controllers/channel_api.py` | All routes `type='http'` + services returning `(body, status, audit_info)`; `/api/channel/*` legacy + `/api/v1/*` |
| `wizard/channel_map_import.py` | CSV import with preview/validation, never writes ambiguous rows |
| `data/channel_cron.xml` | Crons: sync jobs 1m, missing-map 30m, audit retention 1d |
| `security/` | ACLs + company record rule for channels |
| `views/` | Channel form + Channel Ops dashboard (jobs/logs/alerts/audit) |
| `migrations/19.0.1.1.0/` | Backfill `payment_method` from legacy `note='payment=<code>'` |
| `tests/test_channel_api_p{0..4}.py` | 54 tests: services, HTTP, concurrency, lifecycle, scopes, AI |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `controllers/` | HTTP boundary + `service_*` functions (see `controllers/AGENTS.md`) |
| `models/` | All persistent models (see `models/AGENTS.md`) |
| `tests/` | 54-test suite (see `tests/AGENTS.md`) |
| `security/` | ACLs + company record rule (see `security/AGENTS.md`) |
| `views/` | Channel form + Ops dashboard (see `views/AGENTS.md`) |
| `data/` | Cron data (see `data/AGENTS.md`) |
| `wizard/` | CSV map import (see `wizard/AGENTS.md`) |
| `migrations/` | Upgrade-path scripts (see `migrations/AGENTS.md`) |

## For AI Agents

### Working In This Directory
- Service functions are pure `(env, ...) -> (dict, status, info)` so tests
  and gateway call them without HTTP. Controllers only parse/audit/respond.
- Every write path is idempotent: order log unique `(channel, external_id)`
  + payload fingerprint (conflict on mismatch); jobs unique
  `(channel, operation, external_id)` with result replay.
- `payment_method` is informational only — never marks anything paid.
  Payment arrives only via `register_payment` on posted invoices.
- Approval gate: `_check_confirm_approval` blocks confirm over
  `channel.agent_approve_over` without an approved `kind='approval'` suggestion.
- Airline channel: `external_id` = PNR (opaque), no stock sync.

### Testing Requirements
- See root `AGENTS.md` for the exact DB/docker/test commands.
- Concurrency must go through HTTP threads (`allow_requests(all_requests=True)`),
  never `Registry.cursor()` threads (test-mode shares one connection).
- `ir.cron` methods are tested by calling them directly, never by sleeping.

### Common Patterns
- New channel operation = service function + route pair + scope check
  (`scope_catalog/stock/order_read/order_write/ai`) + audit operation entry.
- New async work = `channel.sync.job` operation + `_run_<op>` handler
  (idempotent, UserError = permanent, other exceptions = retry).
- New AI-appliable field = extend `SUGGESTION_ALLOWLIST` in `channel_ai.py`
  (never financial/stock/order fields).
