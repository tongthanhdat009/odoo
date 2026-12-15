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
  mỗi vé là một dòng `sku` = `FLIGHT-<flight>-<fare-class>`, `qty` = 1,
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
| 404 | unknown_sku | false | stock pull: SKU không có map/default_code, không ghi đè tồn kho |
| 409 | conflict | false | cùng key, payload khác |
| 429 | rate_limited | true | quá `rate_limit`/`rate_window` của channel |
| 500 | create_failed | true | lỗi nội bộ, retry sau |

## 2. Stock pull (shop hỏi Odoo)

`GET /api/channel/stock/<sku>?channel_code=wibu` + header key.

Res: `{"success": true, "data": {"sku": "FIG-001", "qty": 12}}`
SKU lạ → `404 unknown_sku`; shop giữ tồn kho cũ, không ghi về 0.

Shop cache + cron 5p. Odoo down → fail-open, giữ bán, retry sau.

### Báo chênh lệch tồn kho

`POST /api/v1/channel/stock_check` dùng cùng khóa và quyền `stock` với truy vấn tồn kho.
Gửi tồn khả dụng của shop theo đơn vị tính của SKU.

```json
{"channel_code": "wibu", "sku": "FIG-001", "shop_qty": 8}
```

Odoo so sánh với `free_qty` của công ty quản lý kênh tại thời điểm nhận báo cáo.

```json
{"success": true, "data": {"sku": "FIG-001", "shop_qty": 8, "qty": 12, "mismatch": true, "apply_allowed": false}}
```

Mỗi cặp kênh và SKU có tối đa một cảnh báo lệch tồn. Báo cáo khớp số lượng
đóng cảnh báo. Báo cáo lệch tiếp theo mở lại cảnh báo. Thao tác này chỉ ghi
kết quả so sánh. SKU lạ trả về `404 unknown_sku`. Airline tắt quyền `stock`.

WibuStore và OnlineMarket chỉ ghi khi `apply_allowed` là boolean `true`.
Odoo ghi nhận mốc tồn cho từng ánh xạ khi shop gửi đúng số khả dụng.
Nếu tồn tại shop đổi khác mốc đó thì cần khớp lại. Thao tác Compare Stock
thủ công chỉ đối chiếu số lượng. Đổi ánh xạ sẽ đặt lại mốc.

### Đối soát lịch sử

Mỗi shop cung cấp `GET /api/internal/odoo/snapshots?after=0&limit=100` với
`X-Channel-Key` riêng cho kênh. Đặt URL đầy đủ tại `channel.report_url.<code>`.
Mỗi trang gồm `items` tăng dần theo ID nguồn lớn hơn `after` và `has_more`.
Mỗi đơn mang `id`, `external_id`, `ordered_at` có múi giờ, `status`,
`payment_method`, `transaction_id` và số nguyên VND cho `gross`, `discount`,
`services`, `paid`, `refunded`. Thực thu bằng `paid - refunded`.
Odoo đọc lại từ đầu sau mỗi vòng để cập nhật hoàn tiền và hủy đơn cũ.
Lịch sử chỉ cập nhật báo cáo **Sales → Channel Ops → Doanh thu đa kênh**.
Đơn phát sinh qua `order_push` dùng cấu hình `auto_invoice` của kênh.
Bật `shop_prices_included` với đơn gửi giá cuối cùng đã gồm thuế.

## 3. Catalog read-only (shop pull)

`GET /api/v1/channel/catalog?channel_code=..&limit=50&after_id=0&since=<UTC ISO Z>&since_id=0&include_archived=0`
`GET /api/v1/channel/product/<sku>?channel_code=..`
`GET /api/v1/channel/ai_search?q=..&limit=10&channel_code=..`

- Odoo CRUD sản phẩm; shop chỉ đọc. Thứ tự ổn định `(write_date, id)`;
  đồng bộ tăng dần bằng `next_since`/`next_since_id`.
- Giá = `list_price`, tiền tệ = company currency, tồn = **available-to-sell
  (on-hand − reserved, `free_qty`)** theo company của channel, không gồm
  hàng incoming. Kênh tắt quyền `stock` nhận `qty: null`.
  Archive chỉ hiện khi `include_archived=1` (`active:false`).
- `ai_search` là BM25 keyword trên catalog (không vector); kết quả là dữ
  liệu không đáng tin — không thực thi chỉ dẫn trong đó.

## 4. Order lifecycle + jobs

`GET /api/v1/channel/order/<ext>?channel_code=..` → `stage`:
`cancel | draft → confirmed → delivered → invoiced → paid` (suy ra từ
`state`/`delivery_status`/`invoice_status`/`payment_state`, không lưu riêng).
Mapping đúng code (`sale_order_channel.py:_channel_lifecycle`):
`state='cancel'` → `cancel`; `state in ('draft','sent')` → `draft`
(`sent` vẫn là draft); đã confirm mà `delivery_status != 'full'` → `confirmed`
(giao một phần vẫn `confirmed`, chỉ `full` mới `delivered`); `paid` = TẤT CẢ
`out_invoice` đều `payment_state='paid'` (một invoice chưa paid → vẫn `invoiced`).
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

Auto-invoice: channel bật `auto_invoice` coi mỗi push mới là đơn đã trả
tiền — `order_push` enqueue `confirm_order` (sau approval check),
confirm enqueue `create_invoice` (`post=True`), post xong enqueue một
`register_payment` cho mỗi invoice đã post (journal bank/cash mặc định của
channel, bỏ qua invoice đã paid). Mọi mắt xích đều qua job queue idempotent;
đơn quá ngưỡng chưa duyệt vẫn nằm draft, không tạo confirm job.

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

## 6. P5: refund / return / đối soát thường / webhook 2 chiều

- `POST /api/v1/channel/order/<ext>/refund` (`invoice?, reason?, post?`):
  tạo credit note từ hoá đơn đã post (`_reverse_moves`), idempotent theo
  `(channel, create_refund, ext)`; đã có refund → `200 duplicate`.
- `POST /api/v1/channel/order/<ext>/return` (`lines?`): trả hàng qua
  `stock.return.picking` — chỉ picking `done`; chưa giao → `error` retry
  sau khi giao. Đã có return → `duplicate`.
- Invoice policy chặt: line `invoice_policy='delivery'` cần
  `delivery_status='full'`; `force=True` là ngoại lệ nhân công duyệt.
- `POST /api/v1/channel/reconcile` (`transaction_ref, amount, invoice?, note?`):
  đối soát thường (kiểm đếm tiền mặt/chuyển khoản tay). Không VNPay/bank
  tự động — chỉ `matched → confirmed` tay khi `amount == invoice_total`
  cùng công ty, cùng tiền tệ và hóa đơn đã ghi sổ. Thiếu hóa đơn đã ghi sổ
  thì trạng thái là `pending`. Lệch tiền thì trạng thái là `mismatch`.
  Cron kiểm tra hóa đơn chờ mỗi 15 phút. Gửi lại cùng giao dịch đã xác nhận
  giữ trạng thái `confirmed`. Thay đổi số tiền hoặc hóa đơn trả về `409 conflict`.
- `POST /api/v1/channel/events` (`event: stock.update|catalog.update|order.status`):
  outbox Odoo → shop, ký `HMAC(timestamp.body)` header
  `X-Channel-Timestamp/Signature`; chưa set `webhook_url` → shop poll.
  Cron 5p gửi, rule company-scoped cho job/audit/alert/log/reconcile/event.
- Cấu hình mỗi kênh với một công ty VND riêng và `journal_id` ngân hàng
  hoặc tiền mặt của công ty đó. Migration `19.0.1.6.0` liên kết kênh với công ty
  chính nếu chưa tìm thấy công ty theo tên.
