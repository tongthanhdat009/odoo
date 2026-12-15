from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import requests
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
    transaction_id = fields.Char('Mã giao dịch')
    payment_method = fields.Char('Thanh toán')
    gross = fields.Monetary('Tiền hàng / vé')
    services = fields.Monetary('Dịch vụ và vận chuyển')
    discount = fields.Monetary('Giảm giá')
    paid = fields.Monetary('Đã thu')
    refunded = fields.Monetary('Đã hoàn')
    net = fields.Monetary('Thực thu')
    sale_order_id = fields.Many2one('sale.order', string='Đơn Odoo', ondelete='set null')
    invoiced = fields.Monetary('Hóa đơn sau hoàn')
    match_state = fields.Selection(MATCHES, string='Đối soát', required=True, index=True)
    _source_unique = models.Constraint('UNIQUE(channel_id, source_id)', 'Đơn nguồn đã tồn tại.')
    _external_unique = models.Constraint('UNIQUE(channel_id, external_id)', 'Mã đơn đã được sử dụng.')

    @api.model
    def _compare(self, values, order):
        invoices = order.invoice_ids.filtered(lambda inv: inv.state == 'posted' and inv.move_type == 'out_invoice')
        credits = (invoices.reversal_move_ids | order.invoice_ids).filtered(
            lambda inv: inv.state == 'posted' and inv.move_type == 'out_refund',
        )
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
        if (billed != paid or credited != refunded
                or any(inv.currency_id.name != 'VND' or inv.company_id != order.company_id
                       for inv in invoices | credits)):
            return 'mismatch'
        if any(inv.payment_state not in ('paid', 'reversed') for inv in invoices | credits):
            return 'missing'
        return 'matched'

    @api.model
    def _import_page(self, channel, payload):
        items = payload['items']
        if not isinstance(items, list) or len(items) > PAGE_SIZE or type(payload['has_more']) is not bool:
            raise ValueError
        if not items and payload['has_more']:
            raise ValueError
        cursor = channel.report_cursor
        rows = []
        for item in items:
            values = _snapshot(item, cursor)
            cursor = values['source_id']
            rows.append(values)
        domain = [('channel_id', '=', channel.id), ('company_id', '=', channel.company_id.id)]
        sources = self.search(domain + [('source_id', 'in', [row['source_id'] for row in rows])])
        existing = {record.source_id: record for record in sources}
        orders = self.env['sale.order'].search(domain + [('external_id', 'in', [row['external_id'] for row in rows])])
        by_ref = {order.external_id: order for order in orders}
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
            self.create(create)
        return cursor if payload['has_more'] else 0

    @api.model
    def dashboard(self, days=0):
        if not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError(self.env._('Chỉ quản lý bán hàng được xem báo cáo.'))
        if type(days) is not int or days not in (0, 7, 30, 90, 365):
            raise ValidationError(self.env._('Khoảng ngày không hợp lệ.'))
        now = fields.Datetime.now()
        channels = self.env['sale.channel'].search([('currency_id.name', '=', 'VND')])
        audit_since = fields.Datetime.to_string(now - timedelta(days=1))
        period = [('channel_id', 'in', channels.ids)]
        if days:
            period.append(('ordered_at', '>=', fields.Datetime.to_string(now - timedelta(days=days))))
        rows = []
        for channel in channels:
            row = {
                'id': channel.id, 'name': channel.name, 'code': channel.code, 'company_id': channel.company_id.id,
                'error': channel.report_error, 'last': fields.Datetime.to_string(channel.report_last_success),
                'in_progress': bool(channel.sudo().report_cursor),
                'stale': not channel.report_last_success or channel.report_last_success < now - timedelta(minutes=20),
                'needs_review': 0,
                'count': 0, 'paid': 0, 'refunded': 0, 'net': 0, 'discount': 0, 'services': 0,
                'missing': 0, 'mismatch': 0, 'matched': 0, 'pending': 0, 'deposit': 0,
                'stock': channel.stock_mismatch_count, 'jobs': channel.job_error_count,
                'orders': channel.order_error_count, 'stock_enabled': channel.scope_stock,
            }
            domain = period + [('channel_id', '=', channel.id)]
            row['needs_review'] = self.search_count(domain + [('sale_order_id.state', 'in', ('draft', 'sent'))])
            amounts = ('paid', 'refunded', 'net', 'discount', 'services')
            for state, count, *sums in self._read_group(
                domain, ['match_state'], ['__count', *[key + ':sum' for key in amounts]],
            ):
                row[state] = count
                row['count'] += count
                for field, amount in zip(amounts, sums):
                    row[field] += amount
            audits = self.env['channel.api.audit']
            checks = [('channel_id', '=', channel.id), ('operation', '=', 'stock_check'), ('state', '=', 'ok')]
            last_stock = audits.search(checks, limit=1).create_date
            row['last_stock'] = fields.Datetime.to_string(last_stock)
            row['stock_stale'] = channel.scope_stock and (not last_stock or last_stock < now - timedelta(minutes=20))
            row['errors'] = audits.search_count([
                ('channel_id', '=', channel.id), ('state', '=', 'error'), ('create_date', '>=', audit_since),
            ])
            rows.append(row)
        return {'shops': rows, 'domain': period, 'audit_since': audit_since}


class SaleChannel(models.Model):
    _inherit = 'sale.channel'

    report_cursor = fields.Integer(copy=False, readonly=True, groups='base.group_system')
    report_last_success = fields.Datetime(copy=False, readonly=True)
    report_error = fields.Char(copy=False, readonly=True)

    def _sync_report_page(self):
        self.ensure_one()
        url = self.env['ir.config_parameter'].sudo().get_param('channel.report_url.' + self.code)
        if not url or not self.active or not self.scope_order_read:
            return False
        if not self.try_lock_for_update(allow_referencing=True):
            return False
        error = False
        try:
            with self.env.cr.savepoint():
                target = urlsplit(url)
                if (self.currency_id.name != 'VND' or not self.api_key or target.username or not target.hostname
                        or not (target.scheme == 'https' or (target.hostname == '127.0.0.1' and target.scheme == 'http'))):
                    raise ValidationError(self.env._('Kiểm tra tiền tệ, khóa và URL báo cáo.'))
                response = requests.get(
                    url, params={'after': self.report_cursor, 'limit': PAGE_SIZE},
                    headers={'X-Channel-Key': self.api_key, 'Accept': 'application/json'},
                    timeout=(3, 12), allow_redirects=False,
                )
                if response.status_code != 200:
                    error = f'HTTP {response.status_code}'
                else:
                    cursor = self.env['channel.shop.order'].sudo()._import_page(self, response.json())
                    values = {'report_cursor': cursor, 'report_error': False}
                    if not cursor:
                        values['report_last_success'] = fields.Datetime.now()
                    self.write(values)
                    return True
        except requests.RequestException:
            error = 'Không kết nối được với shop'
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, IntegrityError, UserError):
            error = f'Kiểm tra cấu hình và dữ liệu sau mã nguồn {self.report_cursor}'
        self.report_error = error
        return False

    @api.model
    def _cron_shop_reports(self):
        for channel in self.sudo().search([('scope_order_read', '=', True)]):
            if not self.env['ir.config_parameter'].sudo().get_param('channel.report_url.' + channel.code):
                continue
            for _ in range(5):
                if not channel._sync_report_page() or not channel.report_cursor:
                    break
