# wizard

**Parent context:** `../AGENTS.md`
**Generated:** 2026-10-30 · **Updated:** 2026-10-30

## Purpose
CSV map import with preview/validation: `channel.map.import` (transient) + `channel.map.import.line` rows. Never writes ambiguous rows.

## Key Files
| File | Description |
|------|-------------|
| `channel_map_import.py` | `TransientModel` pair: parse CSV → preview lines → validated write |
| `channel_map_import_views.xml` | Wizard form + action |
| `__init__.py` | Wizard import |

## For AI Agents

### Working In This Directory
- Ambiguous SKU matches stay in preview, never auto-written. Keep both models `TransientModel`.

## Manual Notes
