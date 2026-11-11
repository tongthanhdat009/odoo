# UI Mockup: Chat + Duyệt Suggestion (đề xuất, chưa implement)

> Mục tiêu: cho admin (1) chat thử với agent ngay trong Odoo,
> (2) duyệt/áp dụng các suggestion draft mà agent tạo ra.
> Không đụng core Odoo, chỉ thêm views vào `multi_channel_base`.

## Phương án

| # | Phương án | Ưu | Nhược |
|---|-----------|-----|-------|
| A | Discuss sẵn có + toggle AI từng kênh (đã làm) | 0 UI mới, chat thật realtime | Không xem được trace, không duyệt suggestion tại chỗ |
| B | Trang Odoo-native "AI Center" (khuyến nghị) | Cùng stack, phân quyền Odoo, nhanh (~1-2 ngày) | Không đẹp như SPA |
| C | SPA riêng gọi gateway `:8090` | Đẹp, realtime | Thêm stack, auth riêng, duy trì 2 nơi |

Khuyến nghị: **B**. Giữ A đang chạy cho chat realtime; thêm AI Center cho test + duyệt.

## Màn hình 1 — AI Center / Chat thử nghiệm

```
┌ AI Center ── [Chat] [Suggestions (3)] [Traces] ─────────────┐
│ Kênh: [onlinemarket ▾]   Budget: [90s    ]  [ ▶ Chạy ]       │
│ ┌──────────────────────────────┬───────────────────────────┐ │
│ │ 💬 Chat                      │ 🔍 Tool trace             │ │
│ │ 👤 E2E còn hàng không?       │ 1. catalog.search         │ │
│ │ 🤖 Hết hàng (tồn 0).         │    q="E2E" → 1 sp · 73ms  │ │
│ │    Giá 200.000 USD.          │ 2. stock.get              │ │
│ │ 👤 Tạo draft đơn 2 cái?      │    sku=E2E-MKT-001        │ │
│ │ 🤖 Đã tạo draft #SO042 …     │    qty=0 · 20ms           │ │
│ │    [Xem đơn] [Duyệt confirm] │ approval: na              │ │
│ │ [Nhập tin nhắn…            ] │                           │ │
│ └──────────────────────────────┴───────────────────────────┘ │
└──────────────────────────────────────────────────────────────┘
```

- Chat gọi `POST /agent/run` đồng bộ (hiển thị spinner), phải hiện trace
  từng tool ngay bên phải (đọc từ `channel.agent.trace` theo correlation).
- Nút "Duyệt confirm" chỉ hiện khi suggestion kind=`approval` (vượt ngưỡng).
- Lịch sử chat lưu vào `discuss.channel` riêng (VD kênh "AI Lab") để có
  realtime + bus miễn phí, thay vì state trong RAM.

## Màn hình 2 — Suggestions (duyệt trước khi áp dụng)

```
┌ AI Center ── [Chat] [Suggestions (3)] [Traces] ─────────────┐
│ Lọc: [Tất cả ▾] [kind ▾] [chỉ draft ☑]                      │
│ ┌───────────┬───────────┬───────────┬───────────┐           │
│ │ DRAFT (3) │ APPROVED  │ APPLIED   │ REJECTED  │           │
│ │┌─────────┐│           │           │           │           │
│ ││#275 desc││           │           │           │           │
│ ││E2E…     ││           │           │           │           │
│ ││[Duyệt]  ││           │           │           │           │
│ ││[Từ chối]││           │           │           │           │
│ │└─────────┘│           │           │           │           │
│ └───────────┴───────────┴───────────┴───────────┘           │
│ Click card → form: kind, target (model/res_id/field), nội    │
│ dung mới vs cũ (diff), nút Duyệt / Áp dụng / Từ chối.       │
└──────────────────────────────────────────────────────────────┘
```

- Dùng kanban native trên `channel.ai.suggestion` (đã có state
  draft/approved/applied/rejected + nút action_approve/reject/apply).
- Chỉ thêm: menu "AI Center", action kanban, filter draft, diff view cũ/mới.

## Màn hình 3 — Traces (giám sát)

- List view sẵn có trên `channel.agent.trace` + graph theo tool/ngày.
- Thêm search filter `dead/error` + nút Requeue (giống Sync Jobs).

## Dữ liệu & phân quyền

- Tái dùng: `channel.ai.suggestion`, `channel.agent.trace`,
  `channel.sync.job` (discuss_reply). Không thêm model mới (trừ khi cần
  lưu session chat → dùng luôn `discuss.channel`).
- Quyền: chỉ group `sales_team.group_sale_manager` thấy AI Center;
  chat Discuss giữ nguyên quyền kênh.

## Khối lượng (ước tính)

1. Menu + action AI Center, kanban suggestion: ~0.5 ngày
2. Chat test trong Odoo (gọi gateway sync + hiện trace): ~0.5–1 ngày
3. Diff cũ/mới + nút duyệt inline: ~0.5 ngày
4. Polish (typing indicator, badge 🤖 trên tin bot): ~0.5 ngày

Tổng ~2–3 ngày. Không chạm core, test theo mẫu `test_discuss_bot.py`.

## Câu hỏi cho bạn

1. Làm phương án B (Odoo-native) hay C (SPA riêng)?
2. Chat test có cần lưu lịch sử không, hay chỉ playground 1 phiên?
3. Suggestion loại `approval` (vượt ngưỡng tiền) có cần thêm người duyệt
   thứ 2 (4-eyes) không?
