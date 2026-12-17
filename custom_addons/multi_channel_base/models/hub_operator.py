from urllib.parse import urlsplit

import requests

from odoo import api, models
from odoo.exceptions import ValidationError

from .channel_discuss_bot import GATEWAY_DEFAULT, GATEWAY_PARAM


def _metrics(shops, topic, days):
    stock = [shop for shop in shops if shop['stock_enabled']]
    return {
        'topic': topic,
        'days': days,
        'shops': len(shops),
        'stale': sum(bool(shop['stale'] or shop['error'] or shop['in_progress']) for shop in shops),
        'orders': sum(shop['count'] for shop in shops),
        'net': int(sum(shop['net'] for shop in shops)),
        'previous_net': int(sum(shop['previous_net'] for shop in shops)),
        'refunded': int(sum(shop['refunded'] for shop in shops)),
        'discrepancies': sum(shop['missing'] + shop['mismatch'] for shop in shops),
        'failed_jobs': sum(shop['jobs'] for shop in shops),
        'failed_pushes': sum(shop['orders'] for shop in shops),
        'api_errors_24h': sum(shop['errors'] for shop in shops),
        'stock_mismatches': sum(shop['stock'] for shop in stock),
        'stock_shops': len(stock),
        'stock_stale': sum(shop['stock_stale'] for shop in stock),
    }


def _money(value):
    return f'{value:,} ₫'.replace(',', '.')


def _summary(data):
    if data['topic'] == 'stock' and not data['stock_shops']:
        return 'Chưa có kênh đang chọn nào bật đồng bộ tồn kho.'
    if not data['shops']:
        return 'Chưa có kênh dùng VND trong các công ty đang chọn.'
    if data['topic'] == 'sales':
        delta = data['net'] - data['previous_net']
        comparison = 'bằng kỳ trước'
        if delta:
            direction = 'tăng' if delta > 0 else 'giảm'
            period = 'cùng giờ hôm qua' if data['days'] == 1 else f'{data["days"]} ngày liền trước'
            comparison = f'{direction} {_money(abs(delta))} so với {period}'
        return (f'Thực thu {_money(data["net"])} trên {data["orders"]} đơn, {comparison}. '
                f'Tổng tiền hoàn là {_money(data["refunded"])}.')
    if data['topic'] == 'issues':
        return (f'{data["discrepancies"]} đơn thiếu hoặc lệch chứng từ trong kỳ. '
                f'Hiện có {data["failed_jobs"]} tác vụ lỗi và {data["failed_pushes"]} lỗi đẩy đơn. '
                f'API ghi nhận {data["api_errors_24h"]} lỗi trong 24 giờ qua.')
    return (f'{data["stock_mismatches"]} mã lệch tồn chưa xử lý trên {data["stock_shops"]} kênh có kho. '
            f'{data["stock_stale"]} kênh chưa đối chiếu thành công trong 20 phút qua.')


class ShopOrder(models.Model):
    _inherit = 'channel.shop.order'

    @api.model
    def hub_insights(self, topic='sales', days=30, with_ai=False, channel_code=''):
        if (topic not in ('sales', 'issues', 'stock') or days not in (1, 7, 30, 90)
                or type(with_ai) is not bool or not isinstance(channel_code, str)):
            raise ValidationError(self.env._('Chủ đề hoặc khoảng thời gian không hợp lệ.'))
        report = self.dashboard(days)
        shops = [shop for shop in report['shops'] if not channel_code or shop['code'] == channel_code]
        if topic == 'stock':
            shops = [shop for shop in shops if shop['stock_enabled']]
        data = _metrics(shops, topic, days)
        fields = ('id', 'name', 'count', 'net', 'previous_net', 'refunded', 'missing', 'mismatch',
                  'jobs', 'orders', 'errors', 'stock', 'stock_stale')
        result = {
            'summary': _summary(data), 'stale': data['stale'],
            'channels': [{'name': row['name'], 'code': row['code']} for row in report['shops']],
            'rows': [{key: shop[key] for key in fields} for shop in shops],
            'domain': report['domain'], 'audit_since': report['audit_since'],
            'advice': False, 'ai_shops': [],
        }
        if with_ai:
            enabled = self.env['sale.channel'].search([
                ('id', 'in', [shop['id'] for shop in shops]), ('scope_ai', '=', True),
            ])
            selected = [shop for shop in shops if shop['id'] in enabled.ids]
            if selected:
                result['advice'] = self._hub_advice(_metrics(selected, topic, days))
                result['ai_shops'] = [shop['name'] for shop in selected]
        return result

    @api.model
    def _hub_advice(self, payload):
        params = self.env['ir.config_parameter'].sudo()
        key = params.get_param('channel_ai.gateway_key')
        if not key:
            return False
        endpoint = (params.get_param(GATEWAY_PARAM) or GATEWAY_DEFAULT).rstrip('/')
        try:
            url = urlsplit(endpoint)
            local = url.scheme == 'http' and url.hostname in ('localhost', '127.0.0.1', '::1')
            if not url.hostname or url.username or url.query or url.fragment or (not local and url.scheme != 'https'):
                return False
            response = requests.post(
                endpoint + '/hub/insights', json=payload, headers={'X-Gateway-Key': key},
                timeout=(3, 15), allow_redirects=False,
            )
            if response.status_code != 200:
                return False
            body = response.json()
            if isinstance(body, dict) and set(body) == {'advice'}:
                text = body['advice']
                if isinstance(text, str) and text.strip() and len(text) <= 800:
                    return text.strip()
        except (requests.RequestException, ValueError, RecursionError):
            return False
        return False
