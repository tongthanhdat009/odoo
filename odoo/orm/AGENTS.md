<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# orm

## Purpose
The Odoo 19 ORM implementation: model base classes, the field system, the per-database registry, the transaction/environment layer and the new `Domain` object. This is the largest and most load-bearing part of the server (~20 k LOC in 23 files). Public re-exports live in `odoo/api/`, `odoo/models/`, `odoo/fields/`; addons should import from those, not from here.

## Key Files
| File | Description |
|------|-------------|
| `models.py` | `MetaModel` metaclass, `BaseModel` (7149 LOC — CRUD, `search`/`read_group`, `_compute` dispatch, `@api.onchange`, constraints), `Model`, `RecordCache`, `ReversibleComparator` |
| `fields.py` | `Field` base class (1938 LOC): descriptors, compute/inverse/related/store, `depends` triggering, `convert_to_cache`/`convert_to_column`/`convert_to_record` |
| `fields_relational.py` | `Many2one`, `One2many`, `Many2many`, `PrefetchMany2one` — ondelete semantics, comodel resolution, prefetching |
| `fields_textual.py` | `Char`, `Text`, `Html`, `LangProxyDict` |
| `fields_numeric.py` | `Integer`, `Float`, `Monetary` (currency rounding, `company_currency_id`) |
| `fields_temporal.py` | `Date`, `Datetime` (`BaseDate` with tz-aware helpers) |
| `fields_selection.py` | `Selection` (string, function- or list-based) |
| `fields_binary.py` | `Binary`, `Image` (image-mixin integration, attachment storage) |
| `fields_misc.py` | `Boolean`, `Json`, `Id` |
| `fields_properties.py` | `Properties` / `PropertiesDefinition` / `Property` — JSON-schema-backed dynamic fields |
| `fields_reference.py` | `Reference`, `Many2oneReference` |
| `domains.py` | `Domain` object and its subclasses (`DomainAnd`, `DomainOr`, `DomainNot`, `DomainBool`, `DomainCondition`, `DomainCustom`) with optimisation passes |
| `environments.py` | `Environment` (context + model + su + cr), `Transaction`, `Cache`, `Starred` |
| `registry.py` | `Registry` (per-database model registry, lazy load, `Registry.new`), `DummyRLock`, `TriggerTree` |
| `decorators.py` | `@model`, `@depends`, `@depends_context`, `@constrains`, `@onchange`, `@ondelete`, `@readonly`, `@private`, `@autovacuum`, `@deprecated`, `@model_create_multi` |
| `model_classes.py` | Model-class introspection helpers (`is_model_class`, `is_model_definition`) |
| `models_transient.py` | `TransientModel` (auto-purged wizard records) |
| `table_objects.py` | `TableObject`, `Constraint`, `Index`, `UniqueIndex` — declarative DB-level constraints |
| `commands.py` | `Command` IntEnum (`create`, `update`, `delete`, `unlink`, `link`, `clear`, `set`) for x2many writes |
| `identifiers.py` | `NewId` — pseudo-id for records in `NewId`/onchange context |
| `utils.py` | `SUPERUSER_ID`, `check_method_name`, `check_object_name`, `check_pg_name`, `parse_field_expr`, `OriginIds` |
| `types.py` | Typing aliases: `ContextType`, `DomainType`, `IdType`, `Self`, `ValuesType` |
| `__init__.py` | Docstring-only module; imports `odoo.init` first |

## Subdirectories
None.

## For AI Agents

### Working In This Directory
- `odoo/orm/__init__.py` says it plainly: "We export the needed features in various packages and developers should not import directly from here." Addon code must use `odoo.models` / `odoo.fields` / `odoo.api`.
- `MetaModel` builds model classes at class-creation time: `_name`/`_inherit`/`_inherits`/`_description`/`_table`/`_auto`/`_order`/`_rec_name` are consumed there, and `_abstract`/`_transient` are decided by the base class (`AbstractModel` / `TransientModel` / `Model`).
- Field semantics that bite: `compute` fields need `compute` + `depends` and are never stored unless `store=True`; `related` fields mirror the comodel and must not be written directly; `copy=False` blocks duplication; `ondelete` on a Many2one sets the DB FK action.
- `Domain` is a `str` subclass — `str(domain)` still yields the legacy string form, so both styles interoperate.

### Testing Requirements
- ORM behaviour is covered in `odoo/addons/base/tests/`: `test_orm.py`, `test_search.py`, `test_cache.py`, `test_registry.py`, `test_transactions.py`, `test_form_create.py`, `test_overrides.py`.
- Run with `python odoo-bin -d <db> -u base --test-enable --test-tags '/base:test_search' --stop-after-init`.

### Common Patterns
- Compute + inverse + search pattern for stored computed fields:
  ```python
  @api.depends('partner_id.email')
  def _compute_email(self):
      for rec in self:
          rec.email = rec.partner_id.email
  ```
- `@api.onchange` runs only in the UI/form flow; `@api.constrains` runs on write/create and must raise `ValidationError`.
- `_sql_constraints` (list of `(name, definition, message)`) for DB-level invariants; `models.Constraint` / `models.Index` are the newer declarative equivalents.

## Dependencies

### Internal
- `odoo/init.py` — bootstrap, must be imported before ORM symbols
- `odoo/tools/` — `config`, `sql` helpers, `misc` (ordered set, frozendict), `translate`
- `odoo/osv/expression.py` — legacy expression helpers still used internally by `domains.py`

### External
- psycopg2 (cursor layer), `babel` (date helpers via `odoo/tools`)
