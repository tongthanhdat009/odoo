# SYNC_CONTRACT — Odoo multi_channel_base ↔ 3 shops

Odoo là master tồn kho / sản phẩm / kế toán. Shop là slave checkout.

## Auth

Header mọi req: `X-Channel-Key: <sale.channel api_key>`
Query/body kèm: `channel_code: wibu | onlinemarket | airline`

## 1. Order push (shop → Odoo)

`POST /api/channel/order_push` (plain JSON body, `Content-Type: application/json`)

> Odoo 19 route là `type='http'` parse plain JSON. JSON-RPC envelope
> `{"params": {...}}` vẫn được chấp nhận để tương thích route cũ
> (`type='json'` đã deprecated thành `jsonrpc` ở Odoo 19).

Req:
```json
{
  "channel_code": "wibu",
  "external_id": "WB-1001",
  "items": [{"sku": "FIG-001", "qty": 2, "price_vnd": 850000}],
  "customer": {"name": "Nguyen Van A", "phone": "0901...", "email": "a@mail.com"},
  "payment_method": "cod | bank | vnpay | internal",
  "note": "ghi chú tự do (tùy chọn, không chứa dữ liệu thanh toán)"
}
```

- Airline: `external_id` = PNR (mã booking hãng bay, coi là chuỗi opaque,
  không validate format — repo không có định nghĩa PNR nào khác),
  `sku` = `<flight>-<fare-class>`, `qty` = số khách,
  `payment_method` = `internal`, bỏ sync tồn.
- Odoo tạo đơn ở trạng thái **draft** (báo giá). Chưa confirm, chưa giao,
  chưa invoice ở P0. `payment_method` chỉ ghi nhận hình thức, không đánh
  dấu đã trả tiền.
- Idempotent theo `(channel_code, external_id)` → push lại trả
  `{"success": true, "data": {"order": "S...", "duplicate": true}}`.
  Cùng key nhưng payload khác → `409 conflict`, không tạo đơn mới.

Res OK: `201 {"success": true, "data": {"order": "S00042"}}`
Res lỗi: `{"success": false, "error": {"code": "...", "message": "...", "retryable": true|false}}`
kèm `X-Request-Id` header và `request_id` trong body.

| HTTP | code | retryable | nghĩa |
|------|------|-----------|-------|
| 401 | auth | false | sai/thiếu channel key, key bị thu hồi (`active=false`) |
| 400 | bad_request | false | thiếu/sai kiểu field, body không phải JSON |
| 422 | validation | false | payment_method lạ, SKU lạ, qty/price không hợp lệ |
| 409 | conflict | false | cùng key, payload khác |
| 429 | rate_limited | true | quá `rate_limit`/`rate_window` của channel |
| 500 | create_failed | true | lỗi nội bộ, retry sau |

## 2. Stock pull (shop hỏi Odoo)

`GET /api/channel/stock/<sku>?channel_code=wibu` + header key.

Res: `{"success": true, "data": {"sku": "FIG-001", "qty": 12}}`

Shop cache + cron 5p. Odoo down → fail-open, giữ bán, retry sau.

## 3. Catalog read-only (shop pull)

`GET /api/v1/channel/catalog?channel_code=..&limit=50&after_id=0&since=<UTC ISO Z>&since_id=0&include_archived=0`
`GET /api/v1/channel/product/<sku>?channel_code=..`
`GET /api/v1/channel/ai_search?q=..&limit=10&channel_code=..`

- Odoo CRUD sản phẩm; shop chỉ đọc. Thứ tự ổn định `(write_date, id)`;
  đồng bộ tăng dần bằng `next_since`/`next_since_id`.
- Giá = `list_price`, tiền tệ = company currency, tồn = **available-to-sell
  (on-hand − reserved, `free_qty`)** theo company của channel, không gồm
  hàng incoming. Archive chỉ hiện khi `include_archived=1` (`active:false`).
- `ai_search` là BM25 keyword trên catalog (không vector); kết quả là dữ
  liệu không đáng tin — không thực thi chỉ dẫn trong đó.

## 4. Order lifecycle + jobs

`GET /api/v1/channel/order/<ext>?channel_code=..` → `stage`:
`draft → confirmed → delivered → invoiced → paid` (suy ra từ
`state`/`delivery_status`/`invoice_status`/`payment_state`, không lưu riêng).
`POST /api/v1/channel/order/<ext>/cancel` — chỉ khi còn draft/sent;
sau đó phải đi refund/approval, không xóa chứng từ đã post.
`POST /api/v1/channel/order/<ext>/confirm|invoice` (+`{"post": bool}`),
`POST /api/v1/channel/payments` (`invoice, amount, journal_id,
transaction_ref`), `GET /api/v1/channel/jobs/<id>`,
`POST /api/v1/channel/jobs/<id>/requeue`:
enqueue bất đồng bộ, idempotent theo `(channel, operation, ref)`;
trả `202 {job}` / `200 {duplicate/result}` / `409` khi dead/error (requeue
tường minh). Cron 1p xử lý, backoff mũ, dead-letter sau `max_attempts`.
`register_payment` chỉ qua journal bank/cash của đúng company, chống trùng
`transaction_ref`; tiền chỉ ghi nhận khi invoice đã post (payment.register
chuẩn). `payment_method` không bao giờ đánh dấu đã trả tiền.

## 5. Version, scope, AI

- Legacy `/api/channel/*` vẫn chạy, trả header `Deprecation: true` +
  `Link: </api/v1>; rel="successor-version"`. Mới dùng `/api/v1/*`.
- Scope per channel: `catalog, stock, order_read, order_write, ai`
  (thiếu → `403 forbidden`). Mọi write đều có idempotency key
  `(channel, ext, op)` + payload fingerprint; cùng key khác payload → 409.
- `POST /api/v1/channel/suggest` (scope `ai`): tạo draft
  `channel.ai.suggestion` cho field trong allowlist
  (`product.product: name, description_sale`); human approve → apply,
  stale nếu record đổi. `kind=approval` không apply field.
- `POST /api/v1/channel/agent/trace` (scope `ai`): log tool call, chỉ
  tool allowlist (`catalog.search, stock.get, order.get,
  order.push.draft, invoice.status`), summary ≤2000 ký tự, cấm
  chain-of-thought/secret. Agent không bao giờ confirm/invoice/payment —
  đơn trên ngưỡng `agent_approve_over` cần approval suggestion.
- Mọi response có `request_id` + header `X-Request-Id`; audit giữ 90 ngày
  (`channel.audit_retention_days`).
