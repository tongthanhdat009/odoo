"""Thin wrapper over the Odoo channel API. One method per agent tool."""
import httpx


class OdooAPIError(Exception):
    def __init__(self, status, code, message=''):
        super().__init__('%s %s: %s' % (status, code, message[:200]))
        self.status = status
        self.code = code


class OdooChannelClient:
    def __init__(self, base_url, api_key, channel_code, timeout=20.0, transport=None):
        self.base = base_url.rstrip('/')
        self.key = api_key
        self.channel_code = channel_code
        self.timeout = timeout
        self._http = httpx.Client(timeout=timeout, transport=transport) if transport else None

    def _headers(self):
        return {'X-Channel-Key': self.key}

    def _do(self, method, path, **kw):
        fn = (self._http.request if self._http else httpx.request)
        resp = fn(method, self.base + path, headers=self._headers(), **kw)
        try:
            data = resp.json()
        except ValueError:
            raise OdooAPIError(resp.status_code, 'bad_gateway', resp.text[:200])
        if not data.get('success'):
            err = data.get('error') or {}
            code = err.get('code', 'unknown') if isinstance(err, dict) else err
            msg = err.get('message', '') if isinstance(err, dict) else ''
            raise OdooAPIError(resp.status_code, code, msg)
        return data.get('data', {})

    def catalog_search(self, q, limit=10):
        return self._do('GET', '/api/v1/channel/ai_search',
                       params={'channel_code': self.channel_code, 'q': q, 'limit': limit})

    def stock_get(self, sku):
        return self._do('GET', '/api/v1/channel/stock/%s' % sku,
                       params={'channel_code': self.channel_code})

    def order_get(self, external_id):
        return self._do('GET', '/api/v1/channel/order/%s' % external_id,
                       params={'channel_code': self.channel_code})

    def order_push_draft(self, body):
        payload = dict(body, channel_code=self.channel_code)
        return self._do('POST', '/api/v1/channel/order_push_draft', json=payload)

    def invoice_status(self, external_id):
        data = self.order_get(external_id)
        return {'invoices': data.get('invoices', []),
                'invoice_status': data.get('invoice_status')}
