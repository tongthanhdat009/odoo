<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# debian

## Purpose
Debian/Ubuntu packaging for the `odoo` package: control metadata, maintainer scripts, systemd units, logrotate and apt configuration.

## Key Files
| File | Description |
|------|-------------|
| `control` | Package metadata: source and binary package stanzas, dependencies (fonts, wkhtmltopdf, PostgreSQL client libs) |
| `changelog` | Debian changelog — new version entries go on top, dated and attributed |
| `copyright` | Copyright and licensing statement |
| `rules` | `debhelper` build rules (build, install, clean targets) |
| `install` | Files installed into the package beyond the standard build output |
| `init` | SysV init script (legacy) |
| `odoo.conf` | Shipped default Odoo configuration file |
| `odoo.service` | systemd unit for the Odoo server |
| `odoo.docs` | Installed documentation files |
| `odoo.links` | Symlinks created in the package |
| `logrotate` | Log rotation rules for `odoo.log` |
| `postinst`, `postrm` | Maintainer scripts (user creation, service enable/disable) |
| `lintian-overrides` | lintian exceptions |
| `py3dist-overrides` | `dh_python3` overrides |
| `rules` → `source/` | `source/format` and `source/options` — source package format (`3.0 (quilt)`) and options |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `source/` | `source/format` and `source/options` — Debian source package format and build options |

## For AI Agents

### Working In This Directory
- Packaging metadata only; no application code. Runtime behaviour comes from `odoo/` and `addons/`.
- `changelog` entries are appended at the top with the release version and date — follow the existing format exactly.
- `odoo.conf` is the shipped default config; changing it changes the default for every Debian install.
- `rules` uses `dh $@` with the standard sequence plus an Odoo-specific `override_dh_auto_build` that calls the packaging script.

### Testing Requirements
Build locally with `dpkg-buildpackage -us -uc -b` inside a Debian container; `lintian` must pass with the shipped `lintian-overrides`.

### Common Patterns
```bash
dpkg-buildpackage -us -uc -b
```

## Dependencies

### Internal
- `setup.py`, `setup/package.py`, `odoo-bin`, `requirements.txt`

### External
- `debhelper`, `dh-python`, `python3-setuptools`, `postgresql-client`, `wkhtmltopdf`, system fonts
