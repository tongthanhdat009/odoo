<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# service

## Purpose
Runtime services that back the server process: the WSGI/HTTP server, database lifecycle, the external model API (XML-RPC/JSON-RPC dispatch), security enforcement helpers and the common entrypoints.

## Key Files
| File | Description |
|------|-------------|
| `server.py` | `ThreadedServer` — WSGI server bootstrap, worker/thread management, cron scheduling, `preload_registries` / `postload_registries` hooks, signal handling |
| `db.py` | Database service: create, duplicate, dump/restore, rename, drop, `exp_duplicate_database` |
| `model.py` | `model` service — the external business-logic API (`/web/dataset/call_kw`, `execute`, `eval`); enforces access rights and per-company rules |
| `security.py` | `check` service — login/authentication, password check, session validation |
| `common.py` | `common` service — `version`, `login`, `authenticate`, `about`, `timezone` — the cross-RPC entrypoints |

## Subdirectories
None.

## For AI Agents

### Working In This Directory
- `model.py` is the trust boundary for RPC callers: it resolves the model, checks access rights (`check_access_rights` / `check_access_rule`) and the record rules before dispatching. Do not bypass it by calling ORM methods from an unprotected route.
- `server.py` owns the preloading lifecycle. `preload_registries` loads model classes before workers fork; `postload_registries` initialises data after. Registry init order matters when adding new models.
- Cron (`ir.cron`) execution is driven from `server.py`; the cron worker thread picks jobs from the DB.
- Services are dispatched by name from `netsvc.py` — a service name not registered there is unreachable.

### Testing Requirements
Covered by `odoo/addons/base/tests/test_http_case.py`, `test_db_cursor.py` and `odoo/addons/base/tests/test_install.py`.

### Common Patterns
Adding a controller belongs in an addon's `controllers/` directory using `http.route`, not in `odoo/service/`.

## Dependencies

### Internal
- `odoo/http.py` (request/response objects), `odoo/netsvc.py` (dispatch table), `odoo/sql_db.py` (cursors), `odoo/orm/registry.py` (per-db registry)
