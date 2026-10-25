<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# cli

## Purpose
The `odoo-bin` command dispatcher. Each submodule in this package defines one command; `odoo/cli/command.py` auto-registers every `Command` subclass it finds, so adding a command is "drop a file named after the command in this package".

## Key Files
| File | Description |
|------|-------------|
| `command.py` | `Command` base class, the `commands` registry, `main()` dispatch, `load_internal_commands()`, `load_addons_commands()` (addons may ship `cli/<cmd>.py` to extend the CLI) |
| `server.py` | `odoo-bin server` / `odoo-bin` — starts the HTTP+worker server (default command) |
| `start.py` | `odoo-bin start` — starts the server as a background daemon |
| `db.py` | `odoo-bin db` — database management (create, copy, dump, restore, rename, drop) |
| `shell.py` | `odoo-bin shell` — interactive IPython/REPL with an `env` bound |
| `module.py` | `odoo-bin module` — module-level operations (install/uninstall via `module.command` API) |
| `scaffold.py` | `odoo-bin scaffold` — generates a new addon skeleton from `templates/` |
| `upgrade_code.py` | `odoo-bin upgrade_code` — runs the scripts in `odoo/upgrade_code/` |
| `populate.py` | `odoo-bin populate` — fills empty tables with generated demo data |
| `i18n.py` | `odoo-bin i18n` — imports/exports translation `.po`/`.csv` files |
| `neutralize.py` | `odoo-bin neutralize` — strips business data from a database |
| `obfuscate.py` | `odoo-bin obfuscate` — obfuscates source in a distribution |
| `deploy.py` | `odoo-bin deploy` — deployment helper |
| `cloc.py` | `odoo-bin cloc` — counts lines of code per module |
| `help.py` | `odoo-bin help` — prints command usage |
| `templates/` | Scaffold templates: `default/`, `l10n_payroll/`, `theme/` |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `templates/` | Skeleton sources for `odoo-bin scaffold` |

## For AI Agents

### Working In This Directory
- A command file must be named after the command and define a `Command` subclass whose `name` equals the module name — `Command.__init_subclass__` raises `ValueError` otherwise.
- Commands are auto-discovered; do not add a manual registry entry.
- `main()` calls `initialize_sys_path()` before running a command, so `--addons-path` is honoured everywhere.
- `odoo-bin` (`odoo/cli/server.py`) is the default command — `odoo-bin -d db --addons-path=addons` starts the server.

### Testing Requirements
CLI behaviour is covered by `odoo/addons/base/tests/test_cli.py`; the scaffold templates by `odoo/addons/base/tests/test_install_addons/`.

### Common Patterns
```python
from odoo.cli.command import Command

class MyCommand(Command):
    description = "What it does"
    def run(self, args):
        ...
```

## Dependencies

### Internal
- `odoo/modules/module.py` (`initialize_sys_path`, `load_script`), `odoo/tools/config.py`
