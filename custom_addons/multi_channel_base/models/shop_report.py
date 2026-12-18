import base64
from collections import Counter
from datetime import datetime, timedelta, timezone
from io import BytesIO

import xlsxwriter
from psycopg2 import IntegrityError

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

PAGE_SIZE = 100
MONEY = ('gross', 'services', 'discount', 'paid', 'refunded')
STATUSES = [
    ('pending', 'Chờ thanh toán'), ('paid', 'Đã thu'), ('cancelled', 'Đã hủy'),
    ('partial_refund', 'Hoàn một phần'), ('refunded', 'Đã hoàn'),
]
MATCHES = [
    ('pending', 'Chưa thu'), ('missing', 'Thiếu chứng từ'), ('matched', 'Khớp'),
    ('mismatch', 'Chênh lệch'), ('deposit', 'Thu một phần'),
]
TRANSACTIONS = [
    ('unchecked', 'Chờ đồng bộ'), ('na', 'Chưa phát sinh thu'),
    ('no_ref', 'Thiếu mã giao dịch'), ('missing', 'Thiếu bản đối soát'),
    ('duplicate', 'Trùng mã trên nhiều đơn'), ('mismatch', 'Lệch tiền hoặc hóa đơn'),
    ('pending', 'Khớp tiền, chờ đối chiếu hóa đơn'),
    ('matched', 'Khớp giao dịch'), ('confirmed', 'Đã xác nhận'),
]
METHODS = {'cod': 'Thu hộ (COD)', 'bank': 'Chuyển khoản', 'vnpay': 'VNPay', 'internal': 'Nội bộ'}
AMOUNTS = ('paid', 'refunded', 'net', 'discount', 'services')


def _snapshot(item, after):
    if not isinstance(item, dict) or type(item.get('id')) is not int or not after < item['id'] <= 2147483647:
        raise ValueError
    values = {'source_id': item['id']}
    for key, limit in [('external_id', 128), ('transaction_id', 256), ('payment_method', 64)]:
        value = item.get(key)
        if not isinstance(value, str) or len(value) > limit or '\x00' in value:
            raise ValueError
        values[key] = value.strip() or False
    if not values['external_id'] or item.get('status') not in dict(STATUSES):
        raise ValueError
    values['status'] = item['status']
    timestamp = datetime.fromisoformat(item['ordered_at'].replace('Z', '+00:00'))
    if not timestamp.tzinfo:
        raise ValueError
    values['ordered_at'] = timestamp.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)
    for key in MONEY:
        value = item[key]
        if type(value) not in (int, float) or not 0 <= value <= 9007199254740991 or value != int(value):
            raise ValueError
        values[key] = int(value)
    values['net'] = values['paid'] - values['refunded']
    return values


class ShopOrder(models.Model):
    _name = 'channel.shop.order'
    _description = 'Đối soát đơn hàng từ shop'
    _rec_name = 'external_id'
    _order = 'ordered_at desc, id desc'

    channel_id = fields.Many2one('sale.channel', string='Kênh', required=True, index=True, ondelete='restrict')
    company_id = fields.Many2one('res.company', string='Công ty', required=True, index=True)
    currency_id = fields.Many2one('res.currency', related='company_id.currency_id')
    source_id = fields.Integer(required=True)
    external_id = fields.Char('Mã đơn', required=True)
    ordered_at = fields.Datetime('Ngày đặt', required=True, index=True)
    status = fields.Selection(STATUSES, string='Trạng thái', required=True)
    transaction_id = fields.Char('Mã giao dịch', index='btree_not_null')
    transaction_state = fields.Selection(
        TRANSACTIONS, string='Đối soát giao dịch', required=True, default='unchecked', index=True,
        help='Đối chiếu mã và số tiền trước hoàn tại lần đồng bộ gần nhất.',
    )
    payment_method = fields.Char('Thanh toán')
    gross = fields.Monetary('Tiền hàng / vé')
    services = fields.Monetary('Dịch vụ và vận chuyển')
    discount = fields.Monetary('Giảm giá')
    paid = fields.Monetary('Đã thu')
    refunded = fields.Monetary('Đã hoàn')
    net = fields.Monetary('Thực thu')
    sale_order_id = fields.Many2one('sale.order', string='Đơn Odoo', ondelete='set null')
    invoiced = fields.Monetary('Hóa đơn sau hoàn')
    match_state = fields.Selection(MATCHES, string='Đối soát hóa đơn', required=True, index=True)
    _source_unique = models.Constraint('UNIQUE(channel_id, source_id)', 'Đơn nguồn đã tồn tại.')
    _external_unique = models.Constraint('UNIQUE(channel_id, external_id)', 'Mã đơn đã được sử dụng.')

    @api.model
    def _compare(self, values, order):
        invoices = order.invoice_ids.filtered(lambda inv: inv.state == 'posted' and inv.move_type == 'out_invoice')
        credits = (invoices.reversal_move_ids | order.invoice_ids).filtered(
            lambda inv: inv.state == 'posted' and inv.move_type == 'out_refund',
        )
        if any(inv.currency_id.name != 'VND' or inv.company_id != order.company_id for inv in invoices | credits):
            values.update(sale_order_id=order.id, invoiced=0)
            return 'mismatch'
        billed = sum(invoices.mapped('amount_total'))
        credited = sum(credits.mapped('amount_total'))
        values.update(sale_order_id=order.id, invoiced=billed - credited)
        paid = values['paid']
        refunded = values['refunded']
        status = values['status']
        expected = values['gross'] + values['services'] - values['discount']
        if status == 'pending' and 0 < paid < expected and not refunded and not invoices and not credits:
            return 'deposit'
        if (expected < 0 or refunded > paid or (paid and paid != expected)
                or (status == 'pending' and paid)
                or (status == 'paid' and (not paid or refunded))
                or (status == 'refunded' and (not paid or paid != refunded))
                or (status == 'partial_refund' and not 0 < refunded < paid)
                or (status == 'cancelled' and values['net'])):
            return 'mismatch'
        if not invoices and not credits:
            return 'missing' if paid else 'pending'
        if billed != paid or credited != refunded:
            return 'mismatch'
        if any(inv.payment_state not in ('paid', 'reversed') for inv in invoices | credits):
            return 'missing'
        return 'matched'

    def _compare_transaction(self, report, duplicate):
        self.ensure_one()
        if duplicate:
            return 'duplicate'
        if not self.paid and not self.refunded and not report:
            return 'na'
        if not self.transaction_id:
            return 'no_ref'
        if not report:
            return 'missing'
        # Shops send the original receipt. Credits affect net and invoice matching only.
        if (report.currency_id != self.currency_id or report.amount != self.paid
                or report.state == 'mismatch'
                or (report.invoice_id and report.invoice_id not in self.sale_order_id.invoice_ids)):
            return 'mismatch'
        current = report._match_state()
        return report.state if current == 'matched' else current

    def _refresh_transactions(self, channel, previous_refs):
        refs = (previous_refs | set(self.mapped('transaction_id'))) - {False}
        domain = [('channel_id', '=', channel.id), ('company_id', '=', channel.company_id.id)]
        related = self.search(domain + [('transaction_id', 'in', list(refs))])
        counts = Counter(related.mapped('transaction_id'))
        reports = self.env['channel.payment.reconcile'].search(domain + [('transaction_ref', 'in', list(refs))])
        by_ref = {report.transaction_ref: report for report in reports}
        for row in self | related:
            state = row._compare_transaction(by_ref.get(row.transaction_id), counts[row.transaction_id] > 1)
            if row.transaction_state != state:
                row.transaction_state = state

    def action_open_reconciliation(self):
        self.ensure_one()
        self.check_access('read')
        action = self.env['ir.actions.actions']._for_xml_id('multi_channel_base.action_channel_payment_reconcile')
        action['domain'] = [
            ('channel_id', '=', self.channel_id.id), ('company_id', '=', self.company_id.id),
            ('transaction_ref', '=', self.transaction_id),
        ]
        action['context'] = {'create': False}
        return action

    @api.model
    def _import_page(self, channel, payload):
        cursor, _count = self._import_interval(channel, payload, channel.report_cursor)
        return cursor

    @api.model
    def _import_interval(self, channel, payload, cursor, interval=None):
        items = payload['items']
        if not isinstance(items, list) or len(items) > PAGE_SIZE or type(payload['has_more']) is not bool:
            raise ValueError
        if not items and payload['has_more']:
            raise ValueError
        rows = []
        for item in items:
            values = _snapshot(item, cursor)
            cursor = values['source_id']
            if not interval or interval[0] <= values['ordered_at'] < interval[1]:
                rows.append(values)
        domain = [('channel_id', '=', channel.id), ('company_id', '=', channel.company_id.id)]
        sources = self.search(domain + [('source_id', 'in', [row['source_id'] for row in rows])])
        previous_refs = set(sources.mapped('transaction_id'))
        existing = {record.source_id: record for record in sources}
        by_ref = self.env['sale.order']._channel_orders_by_ref(channel, [row['external_id'] for row in rows])
        create = []
        for values in rows:
            order = by_ref.get(values['external_id'], self.env['sale.order'])
            values['match_state'] = self._compare(values, order)
            previous = existing.get(values['source_id'])
            if not previous:
                create.append(dict(values, channel_id=channel.id, company_id=channel.company_id.id))
            elif previous.external_id != values['external_id']:
                raise ValueError
            elif any(previous[key] != value for key, value in values.items() if key != 'sale_order_id') or previous.sale_order_id != order:
                previous.write(values)
        if create:
            sources |= self.create(create)
        if sources:
            sources._refresh_transactions(channel, previous_refs)
        return (cursor if payload['has_more'] else 0), len(rows)

    @api.model
    def _top_products(self, channel, domain):
        orders = self._search(domain + [
            ('status', 'in', ('paid', 'partial_refund')), ('net', '>', 0),
            ('sale_order_id', '!=', False),
        ])
        products = self.env['sale.order.line']._read_group([
            ('order_id', 'in', orders.subselect('sale_order_id')),
            ('company_id', '=', channel.company_id.id), ('order_id.channel_id', '=', channel.id),
            ('order_id.state', '!=', 'cancel'), ('product_id', '!=', False),
            ('product_id.company_id', 'in', [False, channel.company_id.id]),
            ('product_uom_qty', '>', 0), ('is_downpayment', '=', False),
        ], ['product_id'], ['order_id:count_distinct'], order='order_id:count_distinct DESC, product_id', limit=5)
        return [{'name': product.display_name, 'count': count} for product, count in products]

    @api.model
    def _trend(self, period, days):
        daily = 0 < days <= 30
        interval = 'ordered_at:day' if daily else 'ordered_at:month'
        groups = self.with_context(tz='Asia/Ho_Chi_Minh')._read_group(
            period, [interval], ['__count', 'paid:sum', 'refunded:sum', 'net:sum'],
            order=f'{interval} DESC', limit=None if days else 12,
        )
        return [{
            'label': date.strftime('%d/%m' if daily else '%m/%Y'),
            'count': count, 'paid': paid, 'refunded': refunded, 'net': net,
        } for date, count, paid, refunded, net in reversed(groups)]

    @api.model
    def dashboard(self, days=0):
        if not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError(self.env._('Chỉ quản lý bán hàng được xem báo cáo.'))
        if type(days) is not int or days not in (0, 1, 7, 30, 90, 365):
            raise ValidationError(self.env._('Khoảng ngày không hợp lệ.'))
        now = fields.Datetime.now()
        channels = self.env['sale.channel'].search([
            ('company_id', 'in', self.env.companies.ids), ('currency_id.name', '=', 'VND'),
        ])
        audit_since = fields.Datetime.to_string(now - timedelta(days=1))
        scope = [('channel_id', 'in', channels.ids), ('company_id', 'in', self.env.companies.ids)]
        period = list(scope)
        previous = {}
        if days:
            start = now - timedelta(days=days)
            if days == 1:
                start = channels._hub_today_start(now)
            period.extend([('ordered_at', '>=', fields.Datetime.to_string(start)),
                           ('ordered_at', '<=', fields.Datetime.to_string(now))])
            prior = [('ordered_at', '>=', start - timedelta(days=days)), ('ordered_at', '<', start)]
            if days == 1:
                prior.append(('ordered_at', '<=', now - timedelta(days=1)))
            previous = dict(self._read_group(
                scope + prior,
                ['channel_id'], ['net:sum'],
            ))
        rows = []
        for channel in channels:
            row = {
                'id': channel.id, 'name': channel.name, 'code': channel.code, 'company_id': channel.company_id.id,
                'company': channel.company_id.name,
                'error': channel.report_error, 'last': fields.Datetime.to_string(channel.report_last_success),
                'in_progress': bool(channel.sudo().report_cursor),
                'stale': not channel.report_last_success or channel.report_last_success < now - timedelta(minutes=20),
                'count': 0, **dict.fromkeys(AMOUNTS, 0),
                **dict.fromkeys(dict(MATCHES), 0),
                'transactions': dict.fromkeys(dict(TRANSACTIONS), 0),
                'cancelled': 0, 'partial_refund': 0, 'previous_net': previous.get(channel, 0),
                'stock': channel.stock_mismatch_count, 'jobs': channel.job_error_count,
                'orders': channel.order_error_count, 'stock_enabled': channel.scope_stock,
            }
            domain = period + [('channel_id', '=', channel.id)]
            row['needs_review'] = self.search_count(domain + [('sale_order_id.state', 'in', ('draft', 'sent'))])
            row['refund_count'] = self.search_count(domain + [('refunded', '>', 0)])
            for state, transaction, status, count, *sums in self._read_group(
                domain, ['match_state', 'transaction_state', 'status'],
                ['__count', *[key + ':sum' for key in AMOUNTS]],
            ):
                row[state] += count
                row['transactions'][transaction] += count
                if status in ('cancelled', 'partial_refund'):
                    row[status] += count
                row['count'] += count
                for field, amount in zip(AMOUNTS, sums):
                    row[field] += amount
            row['methods'] = [{
                'method': method, 'label': METHODS.get(method, method or 'Chưa ghi nhận'),
                'count': count, 'paid': paid, 'refunded': refunded, 'net': net,
            } for method, count, paid, refunded, net in self._read_group(
                domain, ['payment_method'], ['__count', 'paid:sum', 'refunded:sum', 'net:sum'],
                order='net:sum DESC, payment_method',
            )]
            row['products'] = self._top_products(channel, domain)
            audits = self.env['channel.api.audit']
            checks = [('channel_id', '=', channel.id), ('operation', '=', 'stock_check'), ('state', '=', 'ok')]
            last_stock = audits.search(checks, limit=1).create_date
            row['last_stock'] = fields.Datetime.to_string(last_stock)
            total, fresh = channel._hub_coverage(now)
            row['stock_stale'] = channel.scope_stock and (not total or fresh < total)
            row['errors'] = audits.search_count([
                ('channel_id', '=', channel.id), ('state', '=', 'error'), ('create_date', '>=', audit_since),
            ])
            rows.append(row)
        totals = {
            key: sum(row[key] for row in rows)
            for key in (*AMOUNTS, 'count', 'cancelled', 'refund_count', 'partial_refund', 'previous_net')
        }
        return {
            'shops': rows, 'domain': period, 'audit_since': audit_since, 'totals': totals,
            'period_label': 'Hôm nay (giờ Việt Nam)' if days == 1 else (f'{days} ngày qua' if days else 'Toàn bộ lịch sử'),
            'as_of': fields.Datetime.context_timestamp(self, now).strftime('%d/%m/%Y %H:%M %Z'),
            'trend': self._trend(period, days), 'transaction_labels': dict(TRANSACTIONS),
        }

    @api.model
    def _report_sections(self, days):
        data = self.dashboard(days)
        shops = data['shops']
        totals = data['totals']
        receipts = ['Số đơn', 'Đã thu', 'Đã hoàn', 'Thực thu']

        def amounts(row):
            return [row['count'], row['paid'], row['refunded'], row['net']]

        overview = []
        for row in [*shops, totals]:
            values = [row.get('name', 'Tổng cộng'), *amounts(row)]
            if days:
                values.append(row['previous_net'])
            overview.append(values)
        headers = ['Kênh', *receipts]
        if days:
            headers.append('Thực thu kỳ trước')
        sections = [
            ('Tổng hợp', headers, overview),
            ('Chi tiết đơn', ['Kênh', 'Giảm giá', 'Dịch vụ và vận chuyển', 'Đơn hủy', 'Đơn hoàn', 'Hoàn một phần'], [
                [shop['name'], shop['discount'], shop['services'], shop['cancelled'],
                 shop['refund_count'], shop['partial_refund']] for shop in shops
            ]),
            ('Thanh toán', ['Kênh', 'Phương thức', *receipts], [
                [shop['name'], method['label'], *amounts(method)]
                for shop in shops for method in shop['methods']
            ]),
            ('Đối soát giao dịch', ['Kênh', 'Trạng thái', 'Số đơn'], [
                [shop['name'], label, shop['transactions'][key]]
                for shop in shops for key, label in TRANSACTIONS if shop['transactions'][key]
            ]),
            ('Đối soát hóa đơn', ['Kênh', *[label for key, label in MATCHES]], [
                [shop['name'], *[shop[key] for key, label in MATCHES]] for shop in shops
            ]),
            ('Xu hướng', ['Kỳ có đơn', *receipts], [
                [point['label'], *amounts(point)] for point in data['trend']
            ]),
            ('Sản phẩm theo số đơn liên kết', ['Kênh', 'Sản phẩm', 'Số đơn'], [
                [shop['name'], product['name'], product['count']]
                for shop in shops for product in shop['products']
            ]),
        ]
        title = f"Thực thu theo ngày đặt · {data['period_label']} · {data['as_of']} · VND"
        return {'title': title, 'sections': [section for section in sections if section[2]]}

    @api.model
    def export_xlsx(self, days=0):
        if not (self.env.is_admin() or self.env.user.has_group('base.group_allow_export')):
            raise AccessError(self.env._('Bạn cần quyền xuất dữ liệu.'))
        report = self._report_sections(days)
        output = BytesIO()
        options = {'in_memory': True, 'strings_to_formulas': False, 'strings_to_urls': False}
        with xlsxwriter.Workbook(output, options) as workbook:
            header = workbook.add_format({'bold': True, 'bg_color': '#123F3B', 'font_color': '#FFFFFF'})
            number = workbook.add_format({'num_format': '#,##0'})
            for title, columns, rows in report['sections']:
                sheet = workbook.add_worksheet(title)
                sheet.merge_range(0, 0, 0, len(columns) - 1, report['title'], header)
                sheet.write_row(1, 0, columns, header)
                sheet.set_column(0, len(columns) - 1, 22)
                sheet.set_column(0, 1, 36)
                sheet.freeze_panes(2, 1)
                for index, row in enumerate(rows, start=2):
                    sheet.write_row(index, 0, row, number)
        return base64.b64encode(output.getvalue()).decode('ascii')


class ShopRevenueReport(models.AbstractModel):
    _name = 'report.multi_channel_base.shop_revenue_pdf'
    _description = 'Báo cáo doanh thu đa kênh'

    @api.model
    def _get_report_values(self, docids, data=None):
        report = self.env['channel.shop.order']._report_sections((data or {}).get('days', 0))
        report['format_cell'] = lambda value: value if isinstance(value, str) else f'{value:,.0f}'.replace(',', '.')
        return report


class SaleChannel(models.Model):
    _inherit = 'sale.channel'

    report_cursor = fields.Integer(copy=False, readonly=True, groups='base.group_system')
    report_last_success = fields.Datetime(copy=False, readonly=True)
    report_error = fields.Char(copy=False, readonly=True)

    def _sync_report_page(self):
        self.ensure_one()
        if not self._report_url() or not self.active or not self.scope_order_read:
            return False
        if not self.try_lock_for_update(allow_referencing=True):
            return False
        try:
            with self.env.cr.savepoint():
                payload = self._fetch_report(self.report_cursor)
                cursor = self.env['channel.shop.order'].sudo()._import_page(self, payload)
                values = {'report_cursor': cursor, 'report_error': False}
                if not cursor:
                    values['report_last_success'] = fields.Datetime.now()
                self.write(values)
                return True
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, IntegrityError, RecursionError, UserError):
            error = f'Kiểm tra cấu hình và dữ liệu sau mã nguồn {self.report_cursor}'
        self.report_error = error
        return False

    @api.model
    def _cron_shop_reports(self):
        for channel in self.sudo().search([('scope_order_read', '=', True)]):
            if not channel._report_url():
                continue
            for _ in range(5):
                if not channel._sync_report_page() or not channel.report_cursor:
                    break
