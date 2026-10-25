<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# _monkeypatches

## Purpose
Runtime patches applied to the standard library and to third-party libraries before Odoo imports them. Loaded by `odoo/init.py` via `_monkeypatches.patch_init()` — the very first thing the server does, so patches must not depend on the ORM.

## Key Files
| File | Description |
|------|-------------|
| `__init__.py` | Lazy monkeypatcher: `patch_init()` registers a `PatchImportHook` so each submodule's `patch_module(module)` runs when its target is imported (immediately if already loaded) |
| `_cpython.py` | CPython-level patches (e.g. `str`/`dict` internals, `sys` behaviour) |
| `ast.py` | `ast` module fixes (literal evaluation, node handling) |
| `bs4.py` | BeautifulSoup behaviour fixes |
| `csv.py` | `csv` module fixes (dialect handling, field size) |
| `docutils.py` | docutils fixes used by the doc build |
| `email.py` | `email` header parsing fixes |
| `locale.py` | `locale` fixes |
| `lxml.py` | lxml fixes (serialization, XPath) |
| `markupsafe.py` | MarkupSafe behaviour fixes |
| `mimetypes.py` | mimetype database fixes |
| `num2words.py` | `num2words` fixes (locale data) |
| `OpenSSL.py` | OpenSSL / TLS behaviour fixes |
| `pytz.py` | pytz deprecation fixes |
| `re.py` | `re` module fixes |
| `requests.py` | `requests` fixes (certifi bundle, proxies) |
| `site.py` | `site` customisation (paths, `customize_import`) |
| `stdnum.py` | `stdnum` (VAT numbers) fixes |
| `urllib3.py` | urllib3 fixes (warnings, retry) |
| `werkzeug.py` | Werkzeug fixes (routing, form parsing) |
| `xlrd.py`, `xlsxwriter.py`, `xlwt.py` | Spreadsheet library fixes |
| `zeep.py` | SOAP client fixes used by EDI modules |

## Subdirectories
None.

## For AI Agents

### Working In This Directory
- Patches are **global** — they change behaviour for the whole process, including third-party code and the stdlib. Keep them minimal and behaviour-preserving.
- `patch_init()` runs before the ORM is importable; anything that touches `odoo.tools` or the ORM must not run from a patch hook.
- Never add a dependency here. A patch that requires a package Odoo does not already depend on breaks the install.
- Do not stack patches on the same library across modules — check the existing file before adding a new one.

### Testing Requirements
Covered by `odoo/addons/base/tests/test_init.py` and the per-library test modules (`test_mimetypes.py`, `test_num2words_*.py`, `test_deprecation.py`).

### Common Patterns
```python
# odoo/_monkeypatches/example.py
def patch_module(module):
    """Called with the imported target module."""
    module.something = patched
```

## Dependencies

### Internal
- `odoo/init.py` — calls `patch_init()` at bootstrap
