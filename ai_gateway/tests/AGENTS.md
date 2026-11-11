# tests

**Parent context:** `../AGENTS.md`
**Generated:** 2026-10-30 · **Updated:** 2026-10-30

## Purpose
Offline suites for the gateway: unit tests (no network) + 50 deterministic agent evals (no LLM, no Odoo DB) + one live-LLM check (skipped unless `LIVE_LLM=1`).

## Key Files
| File | Description |
|------|-------------|
| `test_gateway_units.py` | `llm.py` (ok/HTTP-error/bad-schema) + `odoo_client.py` (ok/error/non-JSON) + `FakeLLM` script |
| `test_agent_evals.py` | 50 cases via `FakeLLM` script + `StubOdoo`: every case asserts invariants (tools ⊆ `ALLOWLIST`, agent-channel scope, no secret leak, approval-gated stops) not just task success |
| `test_live_llm.py` | Live provider check, skipped unless `LIVE_LLM=1` |

## For AI Agents

### Working In This Directory
- Eval rule: add a case per new bypass class discovered, keep 50+; assert invariants, not success text.
- Tool allowlist lives in TWO places that must match: `agent.py ALLOWLIST` + Odoo `channel_trace.py AGENT_TOOL_CODES`.

### Testing Requirements
- `ai_gateway/.venv/bin/python -m pytest ai_gateway/tests/ -q` (offline default)
- Live: `LLM_BASE_URL=... LLM_API_KEY=... LLM_MODEL=... LIVE_LLM=1 pytest ai_gateway/tests/test_live_llm.py -q`

## Manual Notes
