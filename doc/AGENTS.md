<!-- Parent: ../AGENTS.md -->
<!-- Generated: 2026-10-22 | Updated: 2026-10-22 -->

# doc

## Purpose
Contributor-facing legal documentation: the Odoo Contributor License Agreement and the CLA signature tooling. User documentation lives in a separate repository, not here.

## Key Files
| File | Description |
|------|-------------|
| `cla/ccla-1.0.md` | Corporate Contributor License Agreement |
| `cla/icla-1.0.md` | Individual Contributor License Agreement |
| `cla/sign-cla.md` | Instructions for signing the CLA |
| `cla/stats.py` | Parses signed CLA records and reports statistics |
| `cla/corporate/` | Per-company signed CLA records |
| `cla/individual/` | Per-individual signed CLA records |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `cla/` | CLA texts and signature records |
| `cla/corporate/` | Corporate CLA signatures |
| `cla/individual/` | Individual CLA signatures |

## For AI Agents

### Working In This Directory
- Legal text — do not edit the agreement wording. Only `stats.py` is code.
- `cla/individual/` and `cla/corporate/` hold signature records; they are append-only.

### Testing Requirements
None.

### Common Patterns
```bash
python doc/cla/stats.py
```

## Dependencies

### Internal
None.

### External
- Standard library only (`stats.py` parses git/SHA-signed records).
