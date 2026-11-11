# security

**Parent context:** `../AGENTS.md`
**Generated:** 2026-10-30 · **Updated:** 2026-10-30

## Purpose
ACLs + company record rule for channel models. All channel access gated to `base.group_user`; audit/traces read-only.

## Key Files
| File | Description |
|------|-------------|
| `ir.model.access.csv` | Per-model CRUD grants; `channel.api.audit` / `channel.agent.trace` read-only (`1,0,0,0` / `1,1,0,0`) |
| `channel_rules.xml` | Company record rule scoping `sale.channel` |

## For AI Agents

### Working In This Directory
- New model → add ACL row here or installs fail on access. Keep audit/trace non-writable by UI.
- Never widen grants to fix a test failure — fix the sudo/scope in code instead.

## Manual Notes
