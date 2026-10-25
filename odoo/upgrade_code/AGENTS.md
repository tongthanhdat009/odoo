<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# upgrade_code

## Purpose
Repo-wide code-migration scripts that run when the server upgrades across a version boundary. They rewrite source files in place (and/or migrate data) so that code written for an older Odoo keeps working after an upgrade.

## Key Files
| File | Description |
|------|-------------|
| `17.5-00-example.py` | Template showing the expected shape of a migration script |
| `17.5-01-tree-to-list.py` | Converts a tree-shaped structure to a list |
| `18.1-00-sql-constraint.py` | Rewrites `_sql_constraints` declarations |
| `18.1-02-route-jsonrpc.py` | Rewrites `type="json"` routes to `type="jsonrpc"` |
| `18.2-00-l10n-translate.py` | Rewrites translation imports |
| `18.3-00-l10n-fiscal-position-taxes.py` | Rewrites fiscal-position tax definitions |
| `18.5-00-deprecated-properties.py` | Rewrites deprecated `properties` field usage |
| `18.5-00-domain-dynamic-dates.py` | Rewrites dynamic-date domains |
| `18.5-00-no-tax-tag-invert.py` | Rewrites tax-tag inversion usage |

## Subdirectories
None.

## For AI Agents

### Working In This Directory
- Naming is `<from-version>-<seq>-<slug>.py`, e.g. `18.1-02-route-jsonrpc.py`. The leading number is the version being upgraded **from**.
- The entry point is a module-level `upgrade(file_manager)` function. `file_manager` yields file wrappers with `.path`, `.addon` and `.content`; you mutate `file.content` in place and call `file_manager.print_progress(done, total)`. The runner rewrites files whose suffix is one of `.py .js .css .scss .xml .csv .po .pot`.
- Scripts must be **idempotent** — a file may already contain the new form.
- Do not edit an already-released script: add a new one with the next sequence number.

### Testing Requirements
Run one script: `python odoo-bin upgrade_code --script 18.1-02-route-jsonrpc --addons-path=addons` (see `odoo/cli/upgrade_code.py`); `--dry-run` lists the files that would change without writing them. `--from`/`--to` run a version range. `17.5-00-example.py` is the reference implementation.

### Common Patterns
```python
def upgrade(file_manager):
    files = [f for f in file_manager if f.path.suffix == '.py']
    for i, file in enumerate(files):
        file.content = file.content.replace('old', 'new')
        file_manager.print_progress(i, len(files))
```

## Dependencies

### Internal
- `odoo/cli/upgrade_code.py` — runner
- `odoo/tools/misc.py` — file manager helpers
