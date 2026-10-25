# ai_gateway — FastAPI gateway: LLM + allowlisted Odoo tools

Odoo là source of truth. Gateway không ghi sổ trực tiếp: mọi write đi qua
channel API (draft/order push/suggest/trace), agent chỉ gọi 5 tool allowlist.

## Chạy test (không cần mạng, không cần Odoo DB)

```
ai_gateway/.venv/bin/python -m pytest ai_gateway/tests/ -q
```

43+57 tests: 50 eval case agent + unit llm/odoo_client.
Live LLM check riêng (cần router + key):

```
LLM_BASE_URL=... LLM_API_KEY=... LLM_MODEL=... LIVE_LLM=1 \
  ai_gateway/.venv/bin/python -m pytest ai_gateway/tests/test_live_llm.py -q
```

## Chạy service

```
ODOO_BASE_URL=http://odoo:8069 ODOO_API_KEY=<channel key> \
GATEWAY_API_KEY=<local key> ai_gateway/.venv/bin/python -m uvicorn ai_gateway.app:app
```

## Env

| Var | Dùng |
|-----|------|
| LLM_BASE_URL / LLM_API_KEY / LLM_MODEL | OpenAI-compatible endpoint |
| ODOO_BASE_URL / ODOO_API_KEY | Odoo channel API |
| GATEWAY_API_KEY | Bảo vệ gateway (để trống = tắt, chỉ dùng local) |
| GATEWAY_FAKE_LLM=1 | Test endpoint không gọi LLM thật |
