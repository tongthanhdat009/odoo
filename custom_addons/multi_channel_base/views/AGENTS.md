# views

**Parent context:** `../AGENTS.md`
**Generated:** 2026-10-30 · **Updated:** 2026-10-30

## Purpose
Back-office UI: channel form + Channel Ops dashboard (jobs/logs/alerts/audit lists).

## Key Files
| File | Description |
|------|-------------|
| `sale_channel_views.xml` | `sale.channel` tree/form + action |
| `channel_ops_views.xml` | Ops lists: sync jobs (+graph/form), order logs, sync alerts, API audits |

## For AI Agents

### Working In This Directory
- View extension pattern: `<record model="ir.ui.view"><field name="inherit_id" ref="module.xml_id"/></record>`. New operational model → add list view here or it is invisible in Ops.

## Manual Notes
