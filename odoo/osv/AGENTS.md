<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# osv

## Purpose
Legacy OpenERP-era domain expression helpers. **Deprecated in 19.0** in favour of `odoo.fields.Domain`.

## Key Files
| File | Description |
|------|-------------|
| `__init__.py` | Emits `DeprecationWarning`: "Since 19.0, odoo.osv is deprecated use odoo.fields.Domain" |
| `expression.py` | `AND`, `OR`, `normalize_domain`, `TRUE_DOMAIN`, `FALSE_DOMAIN`, `is_leaf` and friends |

## Subdirectories
None.

## For AI Agents

### Working In This Directory
- Do not use `odoo.osv.expression` in new code — use `odoo.fields.Domain` (`from odoo.fields import Domain`). Legacy string domains still work everywhere.
- Importing `odoo.osv` raises a `DeprecationWarning`; addons that must stay on 16/17 compatibility can suppress it, but 19-only code should not import the package at all.

### Testing Requirements
Covered by `odoo/addons/base/tests/test_expression.py`.

### Common Patterns
```python
# deprecated
from odoo.osv import expression
domain = expression.AND([a, b])

# 19.0
from odoo.fields import Domain
domain = Domain([a, b])
```

## Dependencies

### Internal
- `odoo/orm/domains.py` — the modern implementation
