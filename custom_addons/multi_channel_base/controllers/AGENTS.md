# controllers

**Parent context:** `../AGENTS.md`
**Generated:** 2026-10-30 · **Updated:** 2026-10-30

## Purpose
HTTP boundary of `multi_channel_base`: one `ChannelApi` controller, all routes `type='http'` + `auth='public'` with manual auth. Business logic lives in module-level `service_*` functions `(env, ...) -> (body, status, audit_info)` so tests and the gateway call them without HTTP. Legacy `/api/channel/*` + `/api/v1/*` route pairs.

## Key Files
| File | Description |
|------|-------------|
| `channel_api.py` | All routes + services: `service_order_push/stock/catalog/product/get_order/cancel_order` (sync reads), `_enqueue_op` + `service_requeue/get_job` (async), `service_ai_search/suggest/trace` (AI) |
| `__init__.py` | Imports `channel_api` |

## For AI Agents

### Working In This Directory
- New endpoint = `service_*` function + route pair + scope check (`scope_catalog/stock/order_read/order_write/ai`) + `_audit` operation entry. Controllers only parse/audit/respond.
- Every write path idempotent: order log unique `(channel, external_id)` + payload fingerprint; jobs unique `(channel, operation, external_id)`.
- `payment_method` informational only, never marks paid. Approval gate `_check_confirm_approval` blocks confirm over `channel.agent_approve_over` without approved `kind='approval'` suggestion.
- Airline `external_id` = PNR opaque, no stock sync.

### Testing Requirements
- Services tested via `../tests/test_channel_api_p{0..4}.py`; concurrency only through HTTP threads (`HttpCase` + `allow_requests`), never `Registry.cursor()` threads.

## Dependencies

### Internal
- `../models/` — `sale.channel`, order creation/lifecycle, jobs, audit, AI, traces
- `../SYNC_CONTRACT.md` — HTTP contract this implements

## Manual Notes
