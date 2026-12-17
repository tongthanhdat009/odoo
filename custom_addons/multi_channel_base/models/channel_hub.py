from datetime import date, datetime, time, timedelta, timezone
from urllib.parse import urlsplit

import pytz
import requests
from psycopg2 import IntegrityError

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .shop_report import PAGE_SIZE, _snapshot


SHOP_ZONE = pytz.timezone('Asia/Ho_Chi_Minh')
FRESHNESS = timedelta(minutes=20)
INCIDENT = 'multi_channel_base.activity_hub_incident'
SYNC_FIELDS = {
    'hub_probe_at', 'hub_probe_error', 'hub_from', 'hub_to', 'hub_scan_state',
    'hub_after', 'hub_count', 'hub_scan_error', 'report_last_success', 'report_error', 'report_cursor',
}
POLICY_FIELDS = {'scope_ai', 'auto_invoice', 'agent_approve_over'}


def _midnight(day):
    return SHOP_ZONE.localize(datetime.combine(day, time.min)).astimezone(timezone.utc).replace(tzinfo=None)


class ChannelHub(models.Model):
    _name = 'sale.channel'
    _inherit = ['sale.channel', 'mail.thread', 'mail.activity.mixin']
    _description = 'External Sales Channel'

    hub_probe_at = fields.Datetime(copy=False, readonly=True)
    hub_probe_error = fields.Char(copy=False, readonly=True)
    hub_from = fields.Date(copy=False, readonly=True)
    hub_to = fields.Date(copy=False, readonly=True)
    hub_scan_state = fields.Selection([
        ('running', 'Đang đọc'), ('error', 'Tạm dừng'), ('done', 'Đã xong'),
    ], copy=False, readonly=True)
    hub_after = fields.Integer(copy=False, readonly=True)
    hub_count = fields.Integer(copy=False, readonly=True)
    hub_scan_error = fields.Char(copy=False, readonly=True)

    def _prepare_create_values(self, vals_list):
        prepared = super()._prepare_create_values(vals_list)
        for vals in prepared:
            if not self.env.su and any(vals.get(key) for key in SYNC_FIELDS):
                raise AccessError(self.env._('Trạng thái đồng bộ do hệ thống cập nhật.'))
            if not self.env.is_system() and any(vals.get(key) for key in POLICY_FIELDS):
                raise AccessError(self.env._('Chỉ quản trị viên được bật AI và tự động hóa giao dịch.'))
        return prepared

    def write(self, vals):
        if not self.env.su and SYNC_FIELDS.intersection(vals):
            raise AccessError(self.env._('Trạng thái đồng bộ do hệ thống cập nhật.'))
        if not self.env.is_system():
            if 'company_id' in vals or POLICY_FIELDS.intersection(vals):
                raise AccessError(self.env._('Chỉ quản trị viên được đổi công ty, quyền AI và chính sách duyệt.'))
            if 'code' in vals and any(channel.code == 'airline' or channel._report_url() for channel in self):
                raise AccessError(self.env._('Chỉ quản trị viên được đổi mã kênh đã kết nối.'))
        return super().write(vals)

    def _hub_guard(self, *, write=False):
        if not self.env.user.has_group('sales_team.group_sale_manager'):
            raise AccessError(self.env._('Chỉ quản lý bán hàng được vận hành kênh.'))
        if write:
            self.ensure_one()
            self.check_access('write')
            if not self.active or not self.scope_order_read or not self._report_url():
                raise UserError(self.env._('Hãy bật kênh, quyền đọc đơn và cấu hình URL báo cáo.'))
            if not self.try_lock_for_update():
                raise UserError(self.env._('Kênh đang đồng bộ. Hãy thử lại sau.'))

    def _report_url(self):
        return self.env['ir.config_parameter'].sudo().get_param('channel.report_url.' + self.code)

    def _fetch_report(self, after, limit=PAGE_SIZE):
        self.ensure_one()
        url = self._report_url()
        try:
            target = urlsplit(url or '')
            local = target.scheme == 'http' and target.hostname == '127.0.0.1'
            if (not self.active or not self.scope_order_read or self.currency_id.name != 'VND'
                    or not self.api_key or target.username is not None or not target.hostname
                    or (target.scheme != 'https' and not local)):
                raise UserError(self.env._('Kiểm tra quyền, tiền tệ, khóa và URL báo cáo.'))
            response = requests.get(
                url, params={'after': after, 'limit': limit},
                headers={'X-Channel-Key': self.api_key, 'Accept': 'application/json'},
                timeout=(3, 12), allow_redirects=False,
            )
            if response.status_code != 200:
                raise UserError(f'HTTP {response.status_code}')
            return response.json()
        except requests.RequestException:
            raise UserError(self.env._('Không kết nối được hoặc phản hồi sai định dạng.')) from None

    def action_hub_probe(self):
        self._hub_guard(write=True)
        error = False
        try:
            payload = self.sudo()._fetch_report(0, limit=1)
            items = payload['items']
            if (not isinstance(items, list) or len(items) > 1 or type(payload['has_more']) is not bool
                    or (not items and payload['has_more'])):
                raise ValueError
            if items:
                _snapshot(items[0], 0)
        except UserError as exc:
            error = str(exc)
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError, RecursionError):
            error = self.env._('Shop trả dữ liệu khác hợp đồng đồng bộ.')
        self.sudo().write({'hub_probe_at': fields.Datetime.now(), 'hub_probe_error': error})
        return {'ok': not error, 'message': error or self.env._('Đã xác thực và đọc được báo cáo của shop.')}

    def action_hub_backfill(self, start, end):
        self._hub_guard(write=True)
        try:
            first, last = date.fromisoformat(start), date.fromisoformat(end)
            if last < first or last > datetime.now(SHOP_ZONE).date() or first.year < 1900:
                raise ValueError
        except (ValueError, TypeError):
            raise UserError(self.env._('Chọn ngày bắt đầu và kết thúc hợp lệ đến hôm nay.')) from None
        if self.hub_scan_state == 'running':
            raise UserError(self.env._('Kênh đang đồng bộ bù.'))
        self.sudo().write({
            'hub_from': first, 'hub_to': last, 'hub_after': 0, 'hub_count': 0,
            'hub_scan_state': 'running', 'hub_scan_error': False,
        })
        self.env.ref('multi_channel_base.ir_cron_channel_hub').sudo()._trigger()
        return True

    def action_resume_hub_backfill(self):
        self._hub_guard(write=True)
        if self.hub_scan_state == 'error':
            self.sudo().write({'hub_scan_state': 'running', 'hub_scan_error': False})
            self.env.ref('multi_channel_base.ir_cron_channel_hub').sudo()._trigger()
        return True

    def _hub_backfill_page(self):
        self.ensure_one()
        if self.hub_scan_state != 'running' or not self.try_lock_for_update(allow_referencing=True):
            return
        try:
            with self.env.cr.savepoint():
                payload = self._fetch_report(self.hub_after)
                interval = (_midnight(self.hub_from), _midnight(self.hub_to + timedelta(days=1)))
                cursor, count = self.env['channel.shop.order']._import_interval(
                    self, payload, self.hub_after, interval,
                )
                self.write({
                    'hub_after': cursor, 'hub_count': self.hub_count + count,
                    'hub_scan_state': 'running' if cursor else 'done',
                })
            return
        except UserError:
            error = self.env._('Kiểm tra kết nối và cấu hình báo cáo.')
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError, IntegrityError, RecursionError):
            error = self.env._('Kiểm tra trang dữ liệu sau mã %s.', self.hub_after)
        self.write({'hub_scan_state': 'error', 'hub_scan_error': error})

    def _hub_coverage(self, now):
        if not self.scope_stock:
            return 0, 0
        maps = self.env['channel.product.map']
        domain = [('channel_id', '=', self.id)]
        return maps.search_count(domain), maps.search_count(domain + [('last_shop_check', '>=', now - FRESHNESS)])

    def _hub_health(self, now):
        self.ensure_one()
        total, fresh = self._hub_coverage(now)
        last = self.report_last_success
        probe_error = self.hub_probe_error if not last or (self.hub_probe_at and self.hub_probe_at >= last) else False
        message = probe_error or self.report_error or self.hub_scan_error
        if not self.active:
            state, message = 'disabled', 'Kênh đã tắt'
        elif not self.scope_order_read or not self._report_url():
            state, message = 'unconfigured', 'Thiếu URL báo cáo hoặc quyền đọc đơn'
        elif message:
            state = 'error'
        elif self.job_error_count or self.order_error_count or self.stock_mismatch_count:
            state, message = 'warning', 'Cần xử lý lỗi đồng bộ'
        elif not last and self.create_date and self.create_date < now - FRESHNESS:
            state, message = 'warning', 'Chưa nhận được báo cáo sau 20 phút'
        elif not last:
            state, message = 'waiting', 'Chưa hoàn thành lần đồng bộ đầu tiên'
        elif last < now - FRESHNESS:
            state, message = 'warning', 'Báo cáo đã quá 20 phút'
        elif self.scope_stock and (not total or fresh < total):
            state, message = 'warning', 'Chưa kiểm tra đủ SKU trong 20 phút qua'
        else:
            state, message = 'ok', 'Báo cáo đã cập nhật'
        return {'state': state, 'message': message, 'fresh_skus': fresh, 'skus': total}

    @api.model
    def _hub_today_start(self, now):
        return _midnight(now.replace(tzinfo=timezone.utc).astimezone(SHOP_ZONE).date())

    @api.model
    def hub_overview(self):
        self._hub_guard()
        now = fields.Datetime.now()
        today = now.replace(tzinfo=timezone.utc).astimezone(SHOP_ZONE).date()
        since = self._hub_today_start(now)
        until = since + timedelta(days=1)
        channels = self.with_context(active_test=False).search([('company_id', 'in', self.env.companies.ids)])
        rows = []
        for channel in channels:
            domain = [('channel_id', '=', channel.id)]
            orders = self.env['channel.shop.order'].search_count(
                domain + [('ordered_at', '>=', since), ('ordered_at', '<', until)],
            )
            pushes = dict(self.env['channel.order.log']._read_group(
                domain + [('create_date', '>=', since), ('create_date', '<', until)], ['state'], ['__count'],
            ))
            audit = self.env['channel.api.audit'].search(domain, order='create_date desc, id desc', limit=1)
            rows.append({
                'id': channel.id, 'code': channel.code, 'name': channel.name, 'company_id': channel.company_id.id,
                'company': channel.company_id.name, 'stock': channel.scope_stock,
                'last': fields.Datetime.to_string(channel.report_last_success),
                'api_at': fields.Datetime.to_string(audit.create_date),
                'probe_at': fields.Datetime.to_string(channel.hub_probe_at),
                'scan': channel.hub_scan_state, 'from': fields.Date.to_string(channel.hub_from),
                'to': fields.Date.to_string(channel.hub_to), 'scanned': channel.hub_count,
                'orders': orders, 'pushed': pushes.get('done', 0), 'failed': pushes.get('error', 0),
                'errors': channel.order_error_count, 'jobs': channel.job_error_count,
                'mismatches': channel.stock_mismatch_count, 'reconcile': channel.reconcile_count,
                'pending': self.env['sale.order'].search_count(domain + [('state', 'in', ['draft', 'sent'])]),
                **channel._hub_health(now),
            })
        return {'channels': rows, 'today': today.isoformat(), 'now': fields.Datetime.to_string(now)}

    def _update_hub_activity(self):
        admin = self.env.ref('base.user_admin')
        for channel in self:
            if not channel.try_lock_for_update(allow_referencing=True):
                continue
            health = channel._hub_health(fields.Datetime.now())
            tasks = channel.activity_search([INCIDENT], user_id=admin.id)
            if (not admin.active or channel.company_id not in admin.company_ids
                    or health['state'] not in ('error', 'warning', 'unconfigured')):
                tasks.unlink()
                continue
            summary = f"{channel.name} · {health['message']}"
            if not tasks:
                channel.with_context(mail_activity_quick_update=True).activity_schedule(
                    INCIDENT, summary=summary, user_id=admin.id,
                )
            elif tasks[0].summary != summary:
                tasks.write({'summary': summary})

    @api.model
    def _cron_channel_hub(self):
        channels = self.sudo().with_context(active_test=False).search([])
        for channel in channels.filtered(lambda ch: ch.active and ch.hub_scan_state == 'running'):
            channel._hub_backfill_page()
        channels._update_hub_activity()
