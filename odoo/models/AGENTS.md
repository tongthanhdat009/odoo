<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# models

## Purpose
Public facade over `odoo/orm/` for the model base classes and table objects. This is the `odoo.models` namespace that addons import.

## Key Files
| File | Description |
|------|-------------|
| `__init__.py` | Re-exports: `BaseModel`, `Model`, `AbstractModel`, `TransientModel`, `MetaModel`, `Constraint`, `Index`, `UniqueIndex`, plus helpers (`check_company_domain_parent_of`, `parse_read_group_spec`, `regex_order`, `to_record_ids`, `fix_import_export_id_paths`, `check_method_name`, `check_object_name`, `check_pg_name`) and constants (`LOG_ACCESS_COLUMNS`, `MAGIC_COLUMNS`, `READ_GROUP_*`) |

## Subdirectories
None.

## For AI Agents

### Working In This Directory
- Shim file, import-only. The real implementation is `odoo/orm/models.py`.
- `AbstractModel` = not persisted (mixins like `mail.thread`); `TransientModel` = wizard records, auto-purged; `Model` = persisted table.
- `Constraint` / `Index` / `UniqueIndex` are the declarative DB-object API (from `odoo/orm/table_objects.py`); the older `_sql_constraints` list form still works.

### Testing Requirements
Covered by `odoo/addons/base/tests/test_orm.py`.

### Common Patterns
```python
from odoo import models, fields

class ResPartner(models.Model):
    _inherit = 'res.partner'
```

## Dependencies

### Internal
- `odoo/orm/models.py`, `odoo/orm/models_transient.py`, `odoo/orm/model_classes.py`, `odoo/orm/table_objects.py`, `odoo/orm/utils.py`
