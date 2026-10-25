<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# tools

## Purpose
Shared toolbox used across the server and by every addon: configuration, SQL helpers, translation, mail, safe evaluation, image/PDF rendering, profiling and vendored third-party libraries.

## Key Files
| File | Description |
|------|-------------|
| `config.py` | Global `config` singleton: CLI options, `root_path`, `addons_base_dir` / `addons_community_dir`, conf file parsing, `parse_config()` |
| `sql.py` | SQL helpers: `column_exists`, `table_exists`, `create_column`, `rename_column`, `drop_column`, `constraint`, `index` — the safe schema-migration API used by module `post_init_hook` / upgrade scripts |
| `sql_db.py` (in parent) | — see `odoo/AGENTS.md` |
| `misc.py` | `OrderedSet`, `frozendict`, `file_open`, `mute_logger`, `split_every`, `groupby`, `DEFAULT_SERVER_DATE_FORMAT` |
| `translate.py` | `TranslationError`, `_`/`_lt` internals, `_get_translation`, XML/CSV import of translation files |
| `safe_eval.py` | `safe_eval`, `const_eval`, `expr_eval` — sandboxed evaluation of user-supplied expressions (server actions, safe_eval fields) |
| `float_utils.py` | `float_round`, `float_is_zero`, `float_compare`, `float_split` — rounding helpers used by monetary code |
| `date_utils.py` | `start_of`, `end_of`, `add`, `subtract`, `relativedelta` wrappers over `dateutil`/`babel` |
| `image.py` | `Image` wrapper: resize, crop, convert, base64 helpers |
| `mail.py` | Email helpers: `email_split`, `email_normalize`, `email_validate`, header parsing |
| `i18n.py` | Locale helpers, `get_locale`, country/language mapping |
| `func.py` | Functional helpers: `lazy_property`, `consteq`, `frozendict` helpers, `Conditional` |
| `cache.py` | Generic LRU-ish cache utilities |
| `lru.py` | LRU cache implementations used by the ORM cache |
| `intervals.py` | Interval arithmetic for availability/resource planning |
| `barcode.py` | Barcode encoding helpers |
| `convert.py` | CSV → Python value conversion |
| `template_inheritance.py` | View inheritance merge helpers |
| `view_validation.py` | XML view schema validation |
| `xml_utils.py` | XML helpers (file removal, cleanup) |
| `profiler.py` | `Profiler` context manager and `%` profiling helpers |
| `speedscope.py` | Speedscope-format trace export for the profiler |
| `js_transpiler.py` | Frontend asset transpilation (SCSS/Less, JS) |
| `sourcemap_generator.py` | Source map generation for bundled assets |
| `rendering_tools.py` | Report rendering helpers |
| `pdf/` | PDF generation helpers (wkhtmltopdf-oriented) |
| `populate.py` | Base data population helpers used by `odoo-bin populate` |
| `test_reports.py` | Helpers to build test report artifacts |
| `mimetypes.py`, `num2words.py`, `parse_version.py`, `pycompat.py`, `which.py`, `osutil.py`, `appdirs.py`, `set_expression.py`, `query.py`, `urls.py`, `version_tag_reset.py`, `cloc.py`, `gc.py`, `constants.py` | Small single-purpose utilities |
| `babel/`, `arabic_reshaper/`, `zeep/`, `_vendor/` | **Vendored third-party** — do not edit |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `data/` | Static data files (`files/sRGB2014.icc` — ICC colour profile used for image conversion) |
| `_vendor/` | Vendored `send_file`, `sessions`, `useragents` helpers |
| `babel/` | Vendored Babel subset for currency/territory names |
| `zeep/` | Vendored SOAP client used by EDI modules |
| `pdf/` | PDF rendering helpers |
| `arabic_reshaper/` | Vendored Arabic text reshaping |

## For AI Agents

### Working In This Directory
- Never edit the vendored subdirectories (`_vendor/`, `babel/`, `zeep/`, `arabic_reshaper/`) — upstream sync overwrites them.
- `safe_eval` is a trust boundary: never widen its allowed builtins/locals for user-facing features.
- `sql.py` helpers are the sanctioned way to alter schema from Python — prefer them over raw `cr.execute("ALTER TABLE ...")`, which will not survive a field rename or a fresh install.
- `config` is a global singleton read at import time in many places — mutate it early (in `cli/` or a `parse_config` hook), not mid-request.

### Testing Requirements
Covered by `odoo/addons/base/tests/`: `test_sql.py`, `test_query.py`, `test_misc.py`, `test_float.py`, `test_date_utils.py`, `test_translate.py`, `test_profiler.py`, `test_cloc.py`.

### Common Patterns
```python
from odoo.tools import float_round, mute_logger, sql
from odoo.tools.translate import _
```

## Dependencies

### Internal
- `odoo/init.py` (bootstrap), `odoo/orm` (consumes `misc`, `sql`, `translate`)

### External
- `python-dateutil`, `babel`, `pytz`, `Pillow`, `reportlab`, `lxml`, `psycopg2`
