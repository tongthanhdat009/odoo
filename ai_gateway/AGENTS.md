# ai_gateway

## Purpose
FastAPI gateway between LLM providers and the Odoo channel API. The LLM
proposes; only 5 allowlisted tools execute; Odoo stays source of truth.
No direct ORM/SQL/accounting access from here — ever.

## Key Files
| File | Description |
|------|-------------|
| `app.py` | FastAPI: `/health`, `/suggest`, `/agent/run` (optional `GATEWAY_API_KEY`) |
| `llm.py` | OpenAI-compatible client (parses SSE `data:` streams) + `FakeLLM` scripted stand-in |
| `odoo_client.py` | Thin wrapper: catalog.search, stock.get, order.get, order.push.draft, invoice.status |
| `agent.py` | Capped loop (max steps/tool calls/budget), PII masking, deny-on-unknown-tool |
| `requirements.txt` | fastapi, httpx, uvicorn, pytest |
| `tests/test_agent_evals.py` | 50 offline eval cases (read/draft/authz/injection/approval/dup/malformed/budget/pii) |
| `tests/test_gateway_units.py` | Client/unit tests, no network |
| `tests/test_live_llm.py` | Live provider check, skipped unless `LIVE_LLM=1` |
| `.venv/` | Local venv (uv); recreate with `uv venv .venv && uv pip install -r requirements.txt` |

## Subdirectories
| Directory | Purpose |
|-----------|---------|
| `tests/` | Offline unit + eval suites, live-LLM check (see `tests/AGENTS.md`) |

## For AI Agents

### Working In This Directory
- Tool allowlist lives in TWO places that must match: `agent.py ALLOWLIST`
  and Odoo `channel_trace.py AGENT_TOOL_CODES`. Banned: invoice.create,
  payment.validate, stock.adjust, raw SQL/shell/HTTP.
- Never send chain-of-thought, secrets, or raw PII to Odoo: trace summaries
  are masked text only (`mask_pii`), enforced server-side too.
- Approval flow is server-side: over-threshold confirms return 403
  `approval_required` + suggestion id. The agent must stop and report, never retry-confirm.
- Eval rule: every case asserts invariants (no banned tools, tenant-scoped,
  no secret leak), not just task success. Keep 50 cases; add a case per new
  bypass class discovered.

### Testing Requirements
- Default suite is fully offline: `ai_gateway/.venv/bin/python -m pytest ai_gateway/tests/ -q`
- Live check only with router creds:
  `LLM_BASE_URL=... LLM_API_KEY=... LLM_MODEL=... LIVE_LLM=1 pytest ai_gateway/tests/test_live_llm.py -q`
- Gateway tests never touch Odoo DB (stub `StubOdoo` in evals).
