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
| ODOO_TIMEOUT | Timeout gọi Odoo (giây, mặc định 20) |

## Vận hành (P5)

- Odoo là source of truth: refund/return/reconcile chỉ qua job bất đồng bộ
  (`confirm|invoice|refund|return|payment`), gateway không gọi trực tiếp.
- Đối soát: shop báo `(transaction_ref, amount)` → `POST /api/v1/channel/reconcile`
  (tay, không VNPay/bank auto). Gateway chỉ đọc `invoice.status`.
- Webhook 2 chiều: shop → Odoo (order push HMAC), Odoo → shop qua outbox
  `channel.webhook.event` (cron 5p, ký `X-Channel-Timestamp/Signature`).
  Chưa cấu hình `webhook_url` → shop poll `stock/catalog` 5–10p.
- Giám sát: cron job 1p + dead-letter (`Sync Jobs` filter dead/error → Requeue),
  audit 90 ngày, alert missing-map 30p, reconcile auto-match 15p.
- Live DB: không test trên `odoo_prod`; dùng `mc_base_test` / `mc_base_fresh`
  trên `127.0.0.1:55432` theo `odoo/AGENTS.md`.
  Test P5: `test_channel_api_p5.py` (refund idempotent, invoice-policy chặt,
  return cần done picking, reconcile tay, webhook ký + outbox).
