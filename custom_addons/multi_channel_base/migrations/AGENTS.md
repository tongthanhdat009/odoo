# migrations

**Parent context:** `../AGENTS.md`
**Generated:** 2026-10-30 · **Updated:** 2026-10-30

## Purpose
Upgrade-path scripts only. One version dir so far: backfill `payment_method`/`channel_status` for pre-P0 channel orders.

## Key Files
| File | Description |
|------|-------------|
| `19.0.1.1.0/post-migration.py` | Copies exact `note='payment=<cod\|bank\|vnpay\|internal>'` codes; anything else → `'unknown'` for human review, never inferred |

## For AI Agents

### Working In This Directory
- Migrations run once on upgrade (`mc_base_test` covers the path). Backfills never infer payment data — unknown stays `unknown`.

## Manual Notes
