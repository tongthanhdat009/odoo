<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# api

## Purpose
Public facade over `odoo/orm/` for the decorators, the `Environment` and the typing aliases. This is the `odoo.api` namespace that addons import.

## Key Files
| File | Description |
|------|-------------|
| `__init__.py` | Re-exports from `odoo.orm`: `Environment`, `NewId`, `SUPERUSER_ID`, decorators (`model`, `depends`, `depends_context`, `constrains`, `onchange`, `ondelete`, `readonly`, `private`, `autovacuum`, `deprecated`, `model_create_multi`), and types (`ContextType`, `DomainType`, `IdType`, `Self`, `ValuesType`) |

## Subdirectories
None.

## For AI Agents

### Working In This Directory
- This file is a **shim on purpose** — "This is an `__init__.py` file to avoid merge conflicts on `odoo/api.py`." Keep it import-only; put logic in `odoo/orm/`.
- `SUPERUSER_ID` is exported here but the canonical value lives in `odoo/orm/utils.py`.
- `private` is the decorator for internal methods (Odoo ≤16 used `odoo._` for this; in 19 `odoo._` is the translation helper).

### Testing Requirements
No dedicated tests here; decorator behaviour is covered by `odoo/addons/base/tests/test_api.py` and `test_deprecation.py`.

### Common Patterns
```python
from odoo.api import Environment, constrains, depends, model
```

## Dependencies

### Internal
- `odoo/orm/decorators.py`, `odoo/orm/environments.py`, `odoo/orm/identifiers.py`, `odoo/orm/types.py`, `odoo/orm/utils.py`
