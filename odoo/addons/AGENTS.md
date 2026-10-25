<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# addons

## Purpose
Addons that ship **with the server package** rather than with the business-apps tree: the mandatory `base` kernel module, plus `test_*` modules that exercise engine-level features in isolation.

## Key Files
| File | Description |
|------|-------------|
| `base/` | The `base` kernel module — every model Odoo uses exists here or is inherited from it (see `base/AGENTS.md`) |
| `test_access_rights.py` → `test_access_rights/` | ACL and record-rule behaviour |
| `test_action_bindings/` | Action bindings |
| `test_assetsbundle/` | Asset bundle building |
| `test_auth_custom/` | Custom authentication flows |
| `test_convert/` | CSV/XML data conversion |
| `test_converter/` | Data-file converters |
| `test_data_module/`, `test_data_module_install/` | Data-only modules and their installation |
| `test_http/` | HTTP layer |
| `test_inherit/`, `test_inherit_depends/` | Model and view inheritance semantics |
| `test_inherits/`, `test_inherits_depends/` | Delegation inheritance (`_inherits`) |
| `test_lint/` | Lint checks over the addon tree |
| `test_main_flows/` | End-to-end business flows |
| `test_mimetypes/` | Mimetype detection |
| `test_orm/` | ORM behaviour |
| `test_read_group/` | `read_group` implementation |
| `test_rpc/` | JSON-RPC / XML-RPC |
| `test_search_panel/` | Search panel |
| `test_testing_utilities/` | The test framework itself |
| `test_translation_import/` | Translation import |
| `test_uninstall/` | Module uninstall |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `base/` | Core kernel module (see `base/AGENTS.md`) |

## For AI Agents

### Working In This Directory
- `base` is not optional — it is the kernel: `res.partner`, `res.users`, `res.company`, `ir.*` models, access rights, menus and the base security groups live there. Every other module depends on it.
- The `test_*` modules here are **engine** tests: they exist to test Odoo itself, not a business feature. A new business feature does not belong in this directory.
- `odoo/addons/` and `addons/` are both on the module search path; `base` is resolved from `odoo/addons/base`.

### Testing Requirements
The `test_*` modules are installed as ordinary modules but their assertions target the engine. Run one with `python odoo-bin -d <db> -i test_orm --test-enable --stop-after-init`.

### Common Patterns
Extending a base model from an addon:
```python
class ResPartner(models.Model):
    _inherit = 'res.partner'
```

## Dependencies

### Internal
- `odoo/orm/` (model machinery), `odoo/modules/` (manifest + load), `odoo/addons/base/` (base models)
