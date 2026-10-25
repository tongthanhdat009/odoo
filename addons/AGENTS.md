<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# addons

## Purpose
The 640 business addons shipped with Odoo 19 Community + Enterprise apps. Each subdirectory is an installable module discovered on the module search path. This is the tree where an e-commerce connector module belongs.

## Key Files
There is no shared file at this level — every entry is a module directory with `__init__.py` + `__manifest__.py`.

| Module family | Count | What it covers |
|---------------|-------|----------------|
| `l10n_*` | 233 | Localisations: chart of accounts, taxes, e-invoicing/EDI per country |
| `website*` | 55 | Website builder, portal, e-commerce front end, slides, forum, events |
| `pos*` | 42 | Point of Sale: UI, sessions, orders, payment acquirers, self-order |
| `hr*` | 28 | Employees, attendance, holidays, recruitment, skills, expenses, timesheets |
| `sale*` | 29 | Sales pipeline, orders, product configurators |
| `payment*` | 24 | Payment acquirers (Stripe, Adyen, PayPal, Mollie, ...) |
| `account*` | 18 | Invoicing, taxes, payment, fiscal reports, EDI/UBL, Peppol |
| `project*` | 18 | Projects, tasks, stages, sprints |
| `spreadsheet*` | 15 | Odoo Spreadsheet + dashboards |
| `mass_mailing*` | 12 | Mailing campaigns, SMS campaigns, event/slide campaigns |
| `mrp*` | 11 | Manufacturing, BOM, work orders, subcontracting |
| `stock*` | 9 | Inventory, stock moves, replenishment, landed costs |
| `purchase*` | 9 | Purchase orders, requisitions, vendor bills |
| `event*` | 8 | Events, tickets, booths, exhibitors |
| `crm*` | 6 | CRM pipeline, leads, opportunities |
| `mail*` | 5 | Mail thread, mail client (`mail`, `mail_bot*`, `mail_group`, `mail_plugin`) |
| `product*` | 5 | Product, variants, matrix, expiry, margin |
| `google*` | 5 | Google account, calendar, gmail, recaptcha, address autocomplete |
| others | 126 | 17 `test_*` integration suites, 12 `auth_*` (LDAP, OAuth, TOTP, passkey, password policy), 10 `base_*` utilities, `web*`, `cloud_storage*`, `microsoft*`, `iot*`, `iap*`, `delivery*`, `survey*`, `sms*`, `snailmail*`, `resource*`, `portal*`, `html_*`, `calendar*`, `barcodes*`, `gamification*`, `rpc`, `bus`, `uom`, `utm`, `digest`, `fleet`, `maintenance`, `repair`, `rating`, `privacy_lookup`, `social_media`, `theme_default`, `transifex`, `link_tracker`, `loyalty`, `lunch`, `partner_autocomplete`, `partnership`, `onboarding`, `certificate`, `phone_validation`, `marketing_card`, `web_tour`, `web_unsplash`, `web_hierarchy` |

## Subdirectories
One directory per module — see the table above. Each contains its own `AGENTS.md` only if it has been documented individually; by default the module's `README.md` and `__manifest__.py` are the reference.

## For AI Agents

### Working In This Directory
- **Standard module layout** — do not invent a different one:
  ```
  my_connector/
    __init__.py          # from . import models, controllers, wizards
    __manifest__.py      # name, version, depends, data, assets, installable
    models/              # ORM models
    controllers/         # http.route endpoints
    views/               # XML views
    data/                # XML/CSV data files
    security/            # ir.model.access.csv, ir_rules.xml
    wizard/              # TransientModel wizards
    report/              # QWeb report templates
    static/              # JS/SCSS/images
    tests/               # TransactionCase tests
    i18n/                # translations
    README.md            # module description
  ```
- The connector should be a **new module** that depends on the business modules it touches (`sale_management`, `account`, `website_sale`, `payment`), not a fork of any of them.
- Every model needs an ACL row in `security/ir.model.access.csv` or it will be unreadable/unwritable at runtime even if the code is correct.
- `_inherit` extends an existing model; `_name` + `_inherit` (via `_inherits`) creates a delegated variant. Prefer plain `_inherit`.
- Version string convention in the manifest: `19.0.1.0.0` (series `.major.minor.patch`).
- Translation strings must go through `from odoo import _` — never f-string a translatable literal into a user-facing message.

### Testing Requirements
- Each module's tests live in `<module>/tests/` and are run by installing/updating the module with `--test-enable`.
- `python odoo-bin -d <db> -i my_connector --test-enable --stop-after-init` runs them.
- Use `TransactionCase` from `odoo.tests.common`; use `HttpCase` only when you need a browser.

### Common Patterns
- External ID mapping for a connector: a dedicated model (e.g. `connector.external.id`) storing `(connector, local_id, remote_id)` with a unique constraint — never hardcode remote IDs in business tables.
- Idempotency: webhook/import handlers must be safe to replay, so key incoming payloads on their remote identifier.
- Use `self.env['ir.cron']` scheduling or `odoo.service` jobs for polling instead of background threads in the module.

## Dependencies

### Internal
- `odoo/addons/base/` (base models), sibling modules in this tree, `odoo/orm/`, `odoo/http.py`, `odoo/tools/`

### External
- Per-module `external_dependencies` in the manifest (python packages, npm packages, system binaries such as `wkhtmltopdf` or `pdftotext`)
