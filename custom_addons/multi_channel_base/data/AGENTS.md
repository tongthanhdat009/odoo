# data

**Parent context:** `../AGENTS.md`
**Generated:** 2026-10-30 · **Updated:** 2026-10-30

## Purpose
Cron data: job pump, missing-map alerts, audit retention. Loaded via manifest `data` in order.

## Key Files
| File | Description |
|------|-------------|
| `channel_cron.xml` | `process_sync_jobs` 1m, `missing_map_alerts` 30m, audit retention 1d |

## For AI Agents

### Working In This Directory
- Cron methods tested by direct call (`model._cron_process_jobs()`, `model._cron_missing_map_alerts()`), never by sleeping.

## Manual Notes
