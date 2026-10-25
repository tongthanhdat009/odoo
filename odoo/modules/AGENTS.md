<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# modules

## Purpose
Addon (module) management: discovery on the addons path, manifest parsing, dependency graph, install/upgrade of module data, migration scripts, and database neutralization.

## Key Files
| File | Description |
|------|-------------|
| `module.py` | `Manifest` class, `get_module_path`, `get_modules`, `get_manifest`, `initialize_sys_path()` (builds `odoo.addons.__path__`), `load_script` |
| `module_graph.py` | Dependency graph: `Graph` class, load-order computation, cycle detection, upgrade/add/remove decisions |
| `loading.py` | Install/upgrade machinery: `load_modules`, `load_openerp_module`, `load_data`, `load_markup`, migration triggers, `MigrationManager` |
| `migration.py` | `MigrationManager` — runs `migrations/<version>/` scripts per module, and `post-migrate.py` hooks |
| `db.py` | DB-level helpers used by migration scripts (`initialize_db`, `uninitialize_db`, `add_foreign_key`, `drop_workaround_tables`) |
| `neutralize.py` | Neutralize mode: strips demo/business data while keeping structure, for SaaS-style trial databases |
| `registry/__init__.py` | Re-export shim: `Registry`, `DummyRLock`, `_REGISTRY_CACHES`, `_CACHES_BY_KEY` from `odoo.orm.registry` |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `registry/` | Compatibility shim for `odoo.orm.registry` |

## For AI Agents

### Working In This Directory
- A module is a directory containing `__init__.py` **and** `__manifest__.py` — that pair is also the test used by `config._is_addons_path` to decide whether a directory is an addons dir.
- Manifest keys that drive behaviour: `depends` (load order + dependency install), `data` (ordered list of XML/CSV to load), `external_dependencies`, `post_init_hook` / `uninstall_hook` / `pre_init_hook`, `assets`, `demo`, `installable`, `auto_install`, `version`, `license`.
- `initialize_sys_path()` is what makes a directory discoverable. New addons-path entries must be directories holding at least one module.
- Migration scripts live in `<module>/migrations/<version>/` (module-local) or `odoo/upgrade_code/` (repo-wide, see `odoo/upgrade_code/AGENTS.md`).

### Testing Requirements
Covered by `odoo/addons/base/tests/test_module.py`, `test_module_graph.py`, `test_install.py`, `test_uninstall.py`, `test_neutralize.py`, `test_data_module_install.py`.

### Common Patterns
```python
# __manifest__.py
{
    'name': 'My Connector',
    'version': '19.0.1.0.0',
    'depends': ['sale_management', 'account'],
    'data': ['security/ir.model.access.csv', 'views/res_partner_views.xml'],
    'installable': True,
}
```

## Dependencies

### Internal
- `odoo/orm/registry.py` (registry lifecycle), `odoo/tools/` (config, convert, translate, sql)
