<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# tests

## Purpose
The Odoo test framework: base test cases, the tag selector, the suite runner and the test-result objects. Addons import from `odoo.tests.common`; the framework itself lives here.

## Key Files
| File | Description |
|------|-------------|
| `common.py` | `BaseCase`, `TransactionCase`, `SingleTransactionCase`, `HttpCase`, `tagged`, `standalone`, `new_test_user`, `ChromeBrowser`, `freeze_time`, `Approx`, `users` decorator, `RecordCapturer`, `test_xsd` |
| `case.py` | `TestCase` base class, result hooks, `setUp`/`tearDown` plumbing, retry/skip handling |
| `tag_selector.py` | `TagsSelector` — parses `--test-tags` specs: `[-]<tag>[/file][/<module>][:class][.method][[params]]` |
| `suite.py` | Builds the unittest suites per module, applies tag filters, module-level setup/teardown |
| `loader.py` | Test discovery and module test loading (`get_test_modules`) |
| `result.py` | `OdooTestResult` — unittest result subclass that collects errors/failures/skips and aggregates into a global report |
| `form.py` | Form helpers for `HttpCase` — fills and submits views programmatically |
| `shell.py` | Shell-mode helpers (`odoo-bin shell` integration) |
| `test_cursor.py` | `TestCursor` — cursor wrapper used to assert on SQL executed during a test |
| `dummy.js`, `dummy.xml` | Fixtures used by the test suite |

## Subdirectories
None.

## For AI Agents

### Working In This Directory
- `TransactionCase` runs each test inside a transaction that is rolled back — the default for logic tests. `HttpCase` inherits from it and additionally drives a browser.
- `SavepointCase` lives in `odoo/addons/base/tests/common.py` (`SavepointCaseWithUserDemo`); the framework itself ships `SingleTransactionCase`, which commits inside one transaction and rolls it back at the end.
- `standalone` marks a test that must run outside the module transaction (e.g. tests that open their own cursor or restart the server).
- Tag selection syntax: `--test-tags '/module:Class.method'`, `--test-tags '[-]post_install'`, `--test-tags 'standard'`. Comma-separated specs combine; `-` excludes.
- `test_cursor.py` lets a test assert the SQL a piece of code issues — use it to verify no redundant queries instead of eyeballing logs.

### Testing Requirements
Every new non-trivial behavior in an addon needs one runnable check. Smallest form that fails if the logic breaks: a `TransactionCase` in the addon's `tests/` package.

### Common Patterns
```python
from odoo.tests.common import TransactionCase, tagged

@tagged('post_install', '-at_install')
class TestMyConnector(TransactionCase):
    def test_partner_sync(self):
        partner = self.env['res.partner'].create({'name': 'ACME'})
        self.assertEqual(partner.x_connector_state, 'pending')
```

## Dependencies

### Internal
- `odoo/orm/` (Environment, registry), `odoo/modules/module.py` (module discovery for the suite), `odoo/tools/` (misc, config)
