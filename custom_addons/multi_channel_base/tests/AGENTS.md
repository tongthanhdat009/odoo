# tests

**Parent context:** `../AGENTS.md`
**Generated:** 2026-10-30 · **Updated:** 2026-10-30

## Purpose
54 tests for `multi_channel_base`: services, HTTP, concurrency, lifecycle, scopes, AI. `test_order_push.py` is the minimal order-push smoke case.

## Key Files
| File | Description |
|------|-------------|
| `test_channel_api_p0.py` | Service-level cases + concurrent-push `HttpCase` + HTTP round-trip cases |
| `test_channel_api_p1.py` | Part 1 suite (see file header for scope) |
| `test_channel_api_p2.py` | Part 2 suite |
| `test_channel_api_p3.py` | Part 3 suite |
| `test_channel_api_p4.py` | Part 4 suite |
| `test_order_push.py` | Minimal order-push smoke test |
| `__init__.py` | Test package import |

## For AI Agents

### Working In This Directory
- Concurrency via HTTP threads (`HttpCase` + `allow_requests(all_requests=True)`), never `Registry.cursor()` threads (test-mode shares one connection).
- `ir.cron` methods called directly, never slept. Uncommitted fixtures invisible to raw SQL.
- Run one module: `.venv/bin/python odoo-bin -d mc_base_test --db_host=127.0.0.1 --db_port=55432 --db_user=wq_pipeline --db_password=wq_local_only --addons-path=$PWD/addons,$PWD/odoo/addons,$PWD/custom_addons -u multi_channel_base --test-enable --stop-after-init`; subset with `--test-tags '/multi_channel_base:Class.test_method'`.
- WARNING: `--addons-path` uses commas (`,`), NOT colons (`:`) — colon yields 0 tests collected.

### Testing Requirements
- DBs `mc_base_test` (upgrade path) / `mc_base_fresh` (fresh install); never `odoo_prod`.

## Manual Notes
