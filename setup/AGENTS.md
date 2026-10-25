<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# setup

## Purpose
Packaging scripts: build the source distribution, produce OS packages (Debian, Fedora, Windows, rpm) and check dependency versions across releases.

## Key Files
| File | Description |
|------|-------------|
| `package.py` | Builds the release tarball (`odoo_<version>.tar.gz`) — collects the `odoo/` package, the `addons/` tree, `setup.py`, `requirements.txt` and the licence files |
| `package.dfsrc` | Instructions for the Debian source package build |
| `package.dfdebian` | Debian binary package build rules |
| `package.dffedora` | Fedora/RPM package build rules |
| `package.dfwine` | Windows installer build rules |
| `requirements-check.py` | Compares `requirements.txt` versions across releases against distribution-provided packages and reports divergence |
| `debinstall.sh` | Installs the Debian package and its dependencies |
| `odoo` | Standalone launcher equivalent to `odoo-bin` |
| `odoo-wsgi.example.py` | Example WSGI entrypoint for running Odoo behind an external WSGI server (gunicorn, uWSGI) |
| `rpm/` | RPM spec fragments |
| `win32/` | Windows-specific packaging files |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `rpm/` | RPM spec files |
| `win32/` | Windows packaging resources |

## For AI Agents

### Working In This Directory
- `package.py` is a release tool: it moves files around and builds tarballs. Do not run it casually — it writes to disk outside this tree.
- `odoo-wsgi.example.py` is the reference for production deployments behind a WSGI server; copy it rather than editing it.
- Packaging output must not be committed.

### Testing Requirements
No automated tests here; `setup.py` and `requirements-check.py` are run manually during the release process.

### Common Patterns
```bash
python setup/package.py            # build the release tarball
python setup/requirements-check.py  # dependency divergence report
```

## Dependencies

### Internal
- `odoo/release.py` (version metadata), `setup.py` (package metadata)

### External
- `pexpect`, `setuptools`, `debhelper`, `rpmbuild`, `wine` (for the Windows target)
