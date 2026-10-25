<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# odoo

## Purpose
Server runtime package: the ORM, the HTTP/RPC stack, the CLI, the module (addon) manager, the test framework and the shared toolbox. Everything an addon can legally import comes from here.

`odoo/` has no `__init__.py` — it is an implicit namespace package. `odoo/init.py` performs bootstrap work (Python version assert, GC tuning, monkeypatch application) and must be imported first via `import odoo.init`.

## Key Files
| File | Description |
|------|-------------|
| `init.py` | Bootstrap: version assert, GC thresholds, `_monkeypatches.patch_init()`, publishes `odoo.SUPERUSER_ID`, `odoo._`, `odoo._lt`, `odoo.Command` |
| `__main__.py` | `python -m odoo` entry |
| `release.py` | Version tuple, `MIN_PY_VERSION` (3.10), `MAX_PY_VERSION` (3.14), `MIN_PG_VERSION` (13) |
| `exceptions.py` | Exception hierarchy used across the server and addons (`UserError`, `ValidationError`, `AccessError`, `MissingError`, `RedirectWarning`, ...) |
| `http.py` | HTTP framework: `http.route`, `http.request`, `http.Response`, session/auth handling, routing table backed by `ir.http` (110 KB — the single largest file in the package) |
| `netsvc.py` | XML-RPC / JSON-RPC / Net-RPC service dispatch |
| `sql_db.py` | Connection pool and cursor abstraction (`BaseCursor`, `Cursor`, `db_connect`) |
| `logging.py` | Odoo log record setup (`odoo.tools.log`), DB log levels |
| `loglevels.py` | Numeric log level constants (`INFO`, `DEBUG`, `RUNBOT`, ...) |
| `import_xml.rng` | RelaxNG schema used to validate imported XML data files |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `orm/` | The Odoo 19 ORM: models, fields, registry, domains, environments (see `orm/AGENTS.md`) |
| `api/` | Public re-export shim: `Environment`, `model`, `depends`, `constrains`, `onchange`, `private` (see `api/AGENTS.md`) |
| `models/` | Public re-export shim: `Model`, `TransientModel`, `AbstractModel`, `BaseModel` (see `models/AGENTS.md`) |
| `fields/` | Public re-export shim: all field types + `Command` + `Domain` (see `fields/AGENTS.md`) |
| `osv/` | Deprecated `odoo.osv.expression`; superseded by `odoo.fields.Domain` (see `osv/AGENTS.md`) |
| `tools/` | Shared utilities: config, SQL helpers, translation, mail, safe_eval, PDF, image (see `tools/AGENTS.md`) |
| `cli/` | Command-line entrypoints (`odoo-bin <command>`) (see `cli/AGENTS.md`) |
| `service/` | Server services: HTTP server, DB management, model/external API, security (see `service/AGENTS.md`) |
| `modules/` | Addon discovery, manifests, dependency graph, install/upgrade, migration, neutralize (see `modules/AGENTS.md`) |
| `tests/` | Test framework: `TransactionCase`, `HttpCase`, tags, suite runner (see `tests/AGENTS.md`) |
| `addons/` | Core `base` module + engine-level test addons (see `addons/AGENTS.md`) |
| `upgrade_code/` | Version-to-version code migration scripts (see `upgrade_code/AGENTS.md`) |
| `_monkeypatches/` | Third-party library patches applied at startup (see `_monkeypatches/AGENTS.md`) |

`odoo/upgrade/` exists but is empty — no module there, no AGENTS.md.

## For AI Agents

### Working In This Directory
- Addon authors import from the public shims (`odoo.models`, `odoo.fields`, `odoo.api`, `odoo.exceptions`, `odoo.tools`, `odoo.http`) — `odoo/orm/__init__.py` states explicitly: "developers should not import directly from here".
- `odoo/fields/Domain` is the 19.0 replacement for the old domain strings/`odoo.osv.expression`; it is still a `str` subclass, so string domains keep working.
- `_` is the translation helper (`from odoo import _`); `_lt` is the lazy variant. The "private method" decorator is `odoo.api.private`, not `odoo._`.

### Testing Requirements
- Framework internals are tested from `odoo/addons/base/tests/` (e.g. `test_orm.py`, `test_registry.py`, `test_search.py`, `test_cli.py`, `test_install.py`).
- Run the engine suite with `python odoo-bin -d test_db -i base --test-enable --stop-after-init`, or a narrower `--test-tags` selector.

### Common Patterns
- Circular-import discipline: `odoo/init.py` imports `_monkeypatches` first, then ORM pieces; `odoo/orm/__init__.py` imports `odoo.init` before anything else.
- Lazy imports inside functions are the norm in `http.py` and `service/` to keep startup time down.

## Dependencies

### Internal
- `odoo/orm/` — model and field machinery used by every other subpackage
- `odoo/modules/` — resolves `odoo.addons.__path__` and manifests
- `odoo/tools/config.py` — global config singleton consumed by CLI, server and ORM

### External
- werkzeug (WSGI), psycopg2, lxml, requests, Pillow, reportlab — see `../requirements.txt`
