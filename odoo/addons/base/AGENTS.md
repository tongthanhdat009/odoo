<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# base

## Purpose
The `base` kernel module — installed on every database and depended on by everything else. It defines the base models (`res.*` and `ir.*`), the security groups and access rules, the menus, the QWeb view engine bindings, the report engine, the demo data and the base test suite.

## Key Files
| File | Description |
|------|-------------|
| `__manifest__.py` | Module manifest: `data` list defines the load order of every XML/CSV/SQL file below |
| `__init__.py` | Imports `models`, `wizard`, `report` |
| `models/res_partner.py` | `res.partner` — the contact model, most extended model in Odoo |
| `models/res_users.py`, `res_users_settings.py`, `res_users_deletion.py` | `res.users`, its settings and deletion flow |
| `models/res_company.py`, `res_country.py`, `res_currency.py`, `res_lang.py`, `res_bank.py` | Company, country, currency, language, bank models |
| `models/res_groups.py`, `res_groups_privilege.py` | Groups, categories and group privileges |
| `models/res_config.py` | `res.config.settings` — the settings screen mechanism |
| `models/ir_model.py`, `ir_fields.py`, `ir_ui_view.py`, `ir_ui_menu.py`, `ir_actions.py`, `ir_actions_report.py` | Metadata models: model registry, field metadata, views, menus, actions, reports |
| `models/ir_attachment.py`, `ir_asset.py`, `ir_binary.py` | Attachments, front-end assets, binary storage |
| `models/ir_cron.py`, `ir_autovacuum.py` | Scheduled actions and the autovacuum worker |
| `models/ir_sequence.py`, `ir_default.py`, `ir_config_parameter.py`, `ir_filters.py`, `ir_logging.py` | Sequences, defaults, system parameters, saved filters, `ir.logging` |
| `models/ir_module.py`, `ir_module_category` (in data) | Module registry and categories |
| `models/ir_mail_server.py`, `ir_http.py`, `ir_rule.py`, `ir_qweb.py`, `ir_qweb_fields.py` | Outgoing mail servers, routing rules, record rules, QWeb engine |
| `models/ir_demo.py`, `ir_demo_failure.py` | Demo-data helpers |
| `models/ir_exports.py`, `ir_profile.py`, `ir_embedded_actions.py` | CSV export, profiling, embedded actions |
| `models/avatar_mixin.py`, `image_mixin.py`, `decimal_precision.py` | Reusable mixins (avatar, image, decimal precision) |
| `models/properties_base_definition.py`, `properties_base_definition_mixin.py` | Dynamic-properties definitions |
| `models/report_layout.py`, `report_paperformat.py` | Report layout and paper format |
| `models/res_device.py` | Device/notification model |
| `security/base_groups.xml`, `base_security.xml` | Base groups, users/portal/public groups |
| `security/ir.model.access.csv` | Default access rights for the base models |
| `data/*.xml`, `data/*.csv`, `data/base_data.sql`, `data/neutralize.sql` | Base data, demo data, neutralize-mode SQL |
| `views/` | Views for all base models |
| `wizard/` | Base wizards (e.g. menu creation) |
| `report/` | Report templates and report actions |
| `rng/` | RelaxNG schemas for the views/data files |
| `static/` | Front-end assets (JS, SCSS, images, XLS templates) |
| `i18n/` | 63 locale `.po` files + `base.pot` template |
| `tests/common.py` | `BaseCommon`, `TransactionCaseWithUserDemo`, `HttpCaseWithUserDemo`, `SavepointCaseWithUserDemo`, `TransactionCaseWithUserPortal`, `HttpCaseWithUserPortal`, `MockSmtplibCase` — the base classes most addon tests extend |
| `tests/test_*.py` | ~100 engine test modules (ORM, registry, views, install, i18n, SQL, cron, ...) |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `models/` | Base model definitions |
| `security/` | Groups, access rights, record rules |
| `data/` | XML/CSV/SQL data loaded at install |
| `views/` | XML views |
| `wizard/` | TransientModel wizards |
| `report/` | QWeb report templates |
| `static/` | JS/SCSS/images |
| `i18n/` | Translations |
| `rng/` | XML schema for data files |
| `tests/` | Engine test suite |

## For AI Agents

### Working In This Directory
- `base` is upstream code. A connector feature belongs in its own addon that `_inherit`s these models — do not add fields to `base`.
- The manifest `data` order is load-bearing: `res.partner` data must load before `res.users`, views before menus, and so on.
- `ir.model.access.csv` rows grant CRUD on models; a new model added by an addon needs its own ACL row, not a change here.
- `base_data.sql` / `neutralize.sql` are raw SQL run at install/neutralize time — keep them idempotent.
- `tests/common.py` provides the case classes addon tests import; extend those instead of copying them.

### Testing Requirements
The engine suite lives here. Run the whole base suite with `python odoo-bin -d <db> -i base --test-enable --stop-after-init`; narrow it with `--test-tags '/base:test_search'`.

### Common Patterns
Inheritance from a business addon:
```python
from odoo import fields, models

class ResPartner(models.Model):
    _inherit = 'res.partner'
    x_connector_id = fields.Char(string='External ID', index=True, copy=False)
```

## Dependencies

### Internal
- `odoo/orm/` (BaseModel, fields), `odoo/tools/` (translate, sql), `odoo/http.py` (via `ir.http`), `odoo/modules/` (install/upgrade)
