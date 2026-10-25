<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# fields

## Purpose
Public facade over `odoo/orm/` for the field types, `Command` and the new `Domain` object. This is the `odoo.fields` namespace that addons import.

## Key Files
| File | Description |
|------|-------------|
| `__init__.py` | Re-exports: `Field`, `Id`, `Json`, `Boolean`, `Integer`, `Float`, `Monetary`, `Char`, `Text`, `Html`, `Selection`, `Date`, `Datetime`, `Many2one`, `Many2many`, `One2many`, `Many2oneReference`, `Reference`, `Properties`, `PropertiesDefinition`, `Binary`, `Image`, `Command`, `Domain`, `NO_ACCESS`, `parse_field_expr` |

## Subdirectories
None.

## For AI Agents

### Working In This Directory
- Shim file, import-only — logic stays in `odoo/orm/fields*.py`.
- `odoo.fields.Domain` is the 19.0 domain object; `odoo.osv.expression` is deprecated in its favour.
- `Command` (IntEnum) is how x2many fields are written: `[(Command.CREATE, 0, {...}), (Command.SET, ids)]`.
- `Properties` (dynamic JSON-schema fields) and `PropertiesDefinition` are the newest field types — check `odoo/orm/fields_properties.py` before using them.

### Testing Requirements
Covered by `odoo/addons/base/tests/test_orm.py` and `test_form_create.py`.

### Common Patterns
```python
from odoo.fields import Char, Many2one, Selection, Command, Domain
```

## Dependencies

### Internal
- `odoo/orm/fields.py` and the `fields_*.py` family, `odoo/orm/commands.py`, `odoo/orm/domains.py`
