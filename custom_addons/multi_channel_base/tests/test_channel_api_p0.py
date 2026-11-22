# Part of Odoo. See LICENSE file for full copyright and licensing details.

import json
import threading

from odoo import SUPERUSER_ID
from odoo.api import Environment
from odoo.exceptions import UserError
from odoo.modules.registry import Registry
from odoo.tests.common import HttpCase, TransactionCase

from odoo.addons.multi_channel_base.controllers.channel_api import (
    service_order_push,
    service_stock,
)


def _payload(ext, items=None, payment='cod', **kw):
    body = {
        'channel_code': kw.pop('channel_code', 't_wibu'),
        'external_id': ext,
        'items': items if items is not None else [{'sku': 'T-FIG', 'qty': 2, 'price_vnd': 850000}],
        'customer': {'name': 'Nguyen Van A', 'phone': '0901000001', 'email': 't_a@mail.com'},
        'payment_method': payment,
    }
    body.update(kw)
    return body


class ChannelP0Case(TransactionCase):

    def _make_channel(self, code='t_wibu', **kw):
        vals = {'code': code, 'name': code.upper()}
        vals.update(kw)
        return self.env['sale.channel'].create(vals)

    def _make_product(self, code='T-FIG', price=850000):
        return self.env['product.product'].create({
            'name': 'Test %s' % code,
            'default_code': code,
            'list_price': price,
        })

    def test_push_ok_creates_draft(self):
        ch = self._make_channel()
        self._make_product()
        resp, status, _info = service_order_push(self.env, ch.code, ch.api_key, _payload('E1'))
        self.assertEqual(status, 201, resp)
        self.assertTrue(resp['success'])
        order = self.env['sale.order'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'E1')], limit=1)
        self.assertTrue(order)
        self.assertEqual(order.state, 'draft')  # P0: never auto-confirmed
        self.assertEqual(order.payment_method, 'cod')
        self.assertEqual(order.channel_status, 'done')
        self.assertEqual(order.company_id, ch.company_id)
        self.assertFalse(order.note and 'payment=' in (order.note or ''))
        log = self.env['channel.order.log'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'E1')], limit=1)
        self.assertEqual(log.state, 'done')
        self.assertTrue(log.payload_hash)

    def test_duplicate_sequential(self):
        ch = self._make_channel()
        self._make_product()
        r1, s1, _ = service_order_push(self.env, ch.code, ch.api_key, _payload('E2'))
        r2, s2, _ = service_order_push(self.env, ch.code, ch.api_key, _payload('E2'))
        self.assertEqual((s1, s2), (201, 200))
        self.assertTrue(r2['data'].get('duplicate'))
        self.assertEqual(r1['data']['order'], r2['data']['order'])
        n = self.env['sale.order'].search_count(
            [('channel_id', '=', ch.id), ('external_id', '=', 'E2')])
        self.assertEqual(n, 1)

    def test_conflict_same_key_different_payload(self):
        ch = self._make_channel()
        self._make_product()
        service_order_push(self.env, ch.code, ch.api_key, _payload('E3'))
        other = _payload('E3')
        other['items'] = [{'sku': 'T-FIG', 'qty': 9, 'price_vnd': 1}]
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, other)
        self.assertEqual(status, 409, resp)
        self.assertEqual(resp['error']['code'], 'conflict')
        n = self.env['sale.order'].search_count(
            [('channel_id', '=', ch.id), ('external_id', '=', 'E3')])
        self.assertEqual(n, 1)

    def test_unknown_sku_no_partial_order(self):
        ch = self._make_channel()
        self._make_product()
        body = _payload('E4', items=[
            {'sku': 'T-FIG', 'qty': 1, 'price_vnd': 10},
            {'sku': 'NOPE', 'qty': 1, 'price_vnd': 10},
        ])
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, body)
        self.assertEqual(status, 422, resp)
        n = self.env['sale.order'].search_count(
            [('channel_id', '=', ch.id), ('external_id', '=', 'E4')])
        self.assertEqual(n, 0)
        log = self.env['channel.order.log'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'E4')], limit=1)
        self.assertEqual(log.state, 'error')
        self.assertFalse(log.sale_order_id)

    def test_invalid_qty_price_payment(self):
        ch = self._make_channel()
        self._make_product()
        bad_bodies = [
            _payload('B1', items=[{'sku': 'T-FIG', 'qty': 0, 'price_vnd': 1}]),
            _payload('B2', items=[{'sku': 'T-FIG', 'qty': -1, 'price_vnd': 1}]),
            _payload('B3', items=[{'sku': 'T-FIG', 'qty': 'x', 'price_vnd': 1}]),
            _payload('B4', items=[{'sku': 'T-FIG', 'qty': 1, 'price_vnd': -5}]),
            _payload('B5', payment='bitcoin'),
            _payload('B6', payment='unknown'),
            _payload('B7', payment=None),
        ]
        for body in bad_bodies:
            with self.subTest(body=body['external_id']):
                resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, body)
                self.assertIn(status, (400, 422), resp)
                self.assertFalse(resp['success'])
        self.assertEqual(
            self.env['sale.order'].search_count([('channel_id', '=', ch.id)]), 0)

    def test_missing_fields_and_bad_types(self):
        ch = self._make_channel()
        self._make_product()
        cases = [
            ({}, 400),
            (_payload('', items=[]), 400),
            (_payload('C1', items=[]), 400),
            (_payload('C2', items='nope'), 400),
            ('not-a-dict', 400),
        ]
        for body, expected in cases:
            with self.subTest(body=str(body)[:40]):
                _resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, body)
                self.assertEqual(status, expected)

    def test_auth_failures(self):
        ch = self._make_channel()
        self._make_product()
        body = _payload('A1')
        for code, key in [(ch.code, 'wrong'), ('nope', ch.api_key), (None, None), (ch.code, None)]:
            resp, status, _ = service_order_push(self.env, code, key, body)
            self.assertEqual(status, 401, (code, resp))
            self.assertFalse(resp['success'])
        # Revoked channel (active=False) must reject even with the right key.
        ch.active = False
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, body)
        self.assertEqual(status, 401, resp)

    def test_cross_channel_independence(self):
        a = self._make_channel('t_a')
        b = self._make_channel('t_b')
        self._make_product()
        ra, sa, _ = service_order_push(
            self.env, a.code, a.api_key, _payload('SAME', channel_code='t_a'))
        rb, sb, _ = service_order_push(
            self.env, b.code, b.api_key, _payload('SAME', channel_code='t_b'))
        self.assertEqual((sa, sb), (201, 201))
        self.assertNotEqual(ra['data']['order'], rb['data']['order'])
        # Key of A cannot push as B.
        resp, status, _ = service_order_push(
            self.env, b.code, a.api_key, _payload('X1', channel_code='t_b'))
        self.assertEqual(status, 401, resp)

    def test_airline_pnr_opaque(self):
        # PNR has no verified format in the repo/contract: stored as-is.
        ch = self._make_channel('t_air')
        prod = self._make_product('SGN-HAN-ECO')
        self.env['channel.product.map'].create({
            'channel_id': ch.id, 'product_id': prod.id, 'external_sku': 'SGN-HAN-ECO'})
        body = _payload('PNRABC1', items=[{'sku': 'SGN-HAN-ECO', 'qty': 3, 'price_vnd': 0}],
                        payment='internal', channel_code='t_air')
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, body)
        self.assertEqual(status, 201, resp)
        order = self.env['sale.order'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'PNRABC1')], limit=1)
        self.assertTrue(order)
        self.assertEqual(order.payment_method, 'internal')

    def test_map_precedence_over_default_code(self):
        ch = self._make_channel()
        self._make_product('T-X')
        prod_b = self._make_product('T-Y', price=10)
        self.env['channel.product.map'].create({
            'channel_id': ch.id, 'product_id': prod_b.id, 'external_sku': 'T-X'})
        body = _payload('M1', items=[{'sku': 'T-X', 'qty': 1, 'price_vnd': 10}])
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, body)
        self.assertEqual(status, 201, resp)
        order = self.env['sale.order'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'M1')], limit=1)
        self.assertEqual(order.order_line.product_id, prod_b)

    def test_stock_ok_and_unknown_sku_404(self):
        ch = self._make_channel()
        self._make_product('T-STK')
        resp, status, _ = service_stock(self.env, ch.code, ch.api_key, 'T-STK')
        self.assertEqual(status, 200, resp)
        self.assertEqual(resp['data'], {'sku': 'T-STK', 'qty': 0.0})
        resp, status, _ = service_stock(self.env, ch.code, 'bad', 'T-STK')
        self.assertEqual(status, 401, resp)
        resp, status, _ = service_stock(self.env, ch.code, ch.api_key, 'NOPE')
        self.assertEqual(status, 404, resp)
        self.assertEqual(resp['error']['code'], 'unknown_sku')
        self.assertFalse(resp['success'])

    def test_rate_limit_and_recovery(self):
        ch = self._make_channel(rate_limit=2, rate_window=3600)
        self._make_product()
        Audit = self.env['channel.api.audit'].sudo()
        for _i in range(2):
            Audit.create({'channel_id': ch.id, 'channel_code': ch.code,
                          'operation': 'order_push', 'ref': 'w', 'state': 'ok'})
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, _payload('R1'))
        self.assertEqual(status, 429, resp)
        self.assertTrue(resp['error']['retryable'])
        ch.rate_limit = 0  # unlimited: recovers immediately
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, _payload('R1'))
        self.assertEqual(status, 201, resp)

    def test_status_transitions(self):
        ch = self._make_channel()
        self._make_product()
        service_order_push(self.env, ch.code, ch.api_key, _payload('T1'))
        order = self.env['sale.order'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'T1')], limit=1)
        with self.assertRaises(UserError):
            order._channel_set_status('pending')  # done is terminal
        order2 = order.copy({'channel_status': 'pending'})
        order2._channel_set_status('error')
        self.assertEqual(order2.channel_status, 'error')
        order2._channel_set_status('pending')
        self.assertEqual(order2.channel_status, 'pending')

    def test_channel_company_rule(self):
        comp_b = self.env['res.company'].create({'name': 'CompB'})
        ch_b = self._make_channel('t_compb')
        ch_b.company_id = comp_b
        user = self.env['res.users'].create({
            'name': 'CompB User', 'login': 'compb_user',
            'company_id': comp_b.id, 'company_ids': [(6, 0, [comp_b.id])],
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        visible = self.env['sale.channel'].with_user(user).search([])
        self.assertIn(ch_b, visible)
        ch_a = self._make_channel('t_compa')  # default: main company
        self.assertNotIn(ch_a, visible)

    def test_push_other_company_product(self):
        """Order push builds the SO in the channel's company, so a product
        exclusive to that company passes the multi-company line constraint."""
        comp_b = self.env['res.company'].create({'name': 'MC-Other'})
        ch_b = self._make_channel('t_otherco', company_id=comp_b.id)
        prod = self._make_product('T-OTHERCO')
        prod.product_tmpl_id.company_id = comp_b  # exclusive to comp_b
        # API worker: non-superuser restricted to the main company, as in prod.
        user = self.env['res.users'].create({
            'name': 'MC API user', 'login': 'mc_api_user',
            'company_id': self.env.company.id,
            'company_ids': [(6, 0, [self.env.company.id])],
            'group_ids': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        env_main = self.env(user=user)
        body = _payload('MC-1', items=[{'sku': 'T-OTHERCO', 'qty': 1, 'price_vnd': 1000}])
        resp, status, _ = service_order_push(env_main, ch_b.code, ch_b.api_key, body)
        self.assertEqual(status, 201, resp)
        order = env_main['sale.order'].sudo().search(
            [('channel_id', '=', ch_b.id), ('external_id', '=', 'MC-1')], limit=1)
        self.assertTrue(order)
        self.assertEqual(order.company_id, comp_b)


class TestConcurrentPush(HttpCase):
    """Two HTTP clients, one (channel, external_id): exactly one order wins.

    Uses real HTTP threads (real cursors), because in test mode
    registry.cursor() is patched to wrap the test cursor and would
    deadlock between threads sharing one connection.
    """

    def setUp(self):
        super().setUp()
        reg = Registry(self.env.cr.dbname)
        with reg.cursor() as cr:
            env = Environment(cr, SUPERUSER_ID, {})
            self._code = 't_conc'
            ch = env['sale.channel'].search([('code', '=', self._code)], limit=1)
            if not ch:
                ch = env['sale.channel'].create({'code': self._code, 'name': 'CONC'})
                prod = env['product.product'].create({
                    'name': 'Conc', 'default_code': 'T-CONC', 'list_price': 100})
                env['channel.product.map'].create({
                    'channel_id': ch.id, 'product_id': prod.id,
                    'external_sku': 'T-CONC'})
            cr.commit()
            self._key = ch.api_key

    def tearDown(self):
        reg = Registry(self.env.cr.dbname)
        with reg.cursor() as cr:
            env = Environment(cr, SUPERUSER_ID, {})
            ch = env['sale.channel'].search([('code', '=', self._code)], limit=1)
            if ch:
                env['sale.order'].search([('channel_id', '=', ch.id)]).unlink()
                env['channel.order.log'].search([('channel_id', '=', ch.id)]).unlink()
                env['channel.api.audit'].search([('channel_id', '=', ch.id)]).unlink()
                env['channel.product.map'].search([('channel_id', '=', ch.id)]).unlink()
                env['product.product'].search([('default_code', '=', 'T-CONC')]).unlink()
                env['res.partner'].search([('email', '=', 'conc@mail.com')]).unlink()
                ch.unlink()
            cr.commit()
        super().tearDown()

    def test_concurrent_duplicate(self):
        import requests
        barrier = threading.Barrier(2)
        results = []
        url = self.base_url() + '/api/channel/order_push'

        def worker():
            try:
                barrier.wait(timeout=60)
                resp = requests.post(
                    url,
                    json={'channel_code': self._code, 'external_id': 'CC1',
                          'items': [{'sku': 'T-CONC', 'qty': 1, 'price_vnd': 100}],
                          'customer': {'name': 'C', 'email': 'conc@mail.com'},
                          'payment_method': 'cod'},
                    headers={'X-Channel-Key': self._key}, timeout=60)
                try:
                    body = resp.json()
                except ValueError:
                    body = {'_raw': resp.text[:200]}
                results.append((resp.status_code, body.get('success')))
            except Exception as exc:  # noqa: BLE001 - collected below
                results.append(('exc', str(exc)[:200]))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        # all_requests: let the test server accept raw client threads.
        with self.allow_requests(all_requests=True):
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=120)
        self.assertEqual(len(results), 2, results)
        self.assertTrue(all(r[0] in (200, 201) for r in results), results)
        self.assertEqual(sorted(r[0] for r in results), [200, 201], results)

        reg = Registry(self.env.cr.dbname)
        with reg.cursor() as cr:
            env = Environment(cr, SUPERUSER_ID, {})
            ch = env['sale.channel'].search([('code', '=', self._code)], limit=1)
            n_orders = env['sale.order'].search_count(
                [('channel_id', '=', ch.id), ('external_id', '=', 'CC1')])
            self.assertEqual(n_orders, 1)

    def test_integrity_race_reads_winner(self):
        """If creation loses a write race, the winner is returned, not doubled."""
        from unittest.mock import patch

        from psycopg2 import IntegrityError as _IE
        ch = self.env['sale.channel'].search([('code', '=', self._code)], limit=1)
        if not ch:
            self.skipTest('HTTP fixture channel missing')
        body = {'channel_code': self._code, 'external_id': 'CCW',
                'items': [{'sku': 'T-CONC', 'qty': 1, 'price_vnd': 100}],
                'customer': {'name': 'W', 'email': 'conc@mail.com'},
                'payment_method': 'cod'}
        resp, status, _ = service_order_push(self.env, self._key and ch.code, ch.api_key, body)
        self.assertEqual(status, 201, resp)
        with patch.object(type(self.env['sale.order']),
                          '_channel_create_order', side_effect=_IE('race')):
            resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, body)
        self.assertEqual(status, 200, resp)
        self.assertTrue(resp['data'].get('duplicate'))
        self.assertEqual(
            self.env['sale.order'].search_count(
                [('channel_id', '=', ch.id), ('external_id', '=', 'CCW')]), 1)

    def test_error_log_reused_on_retry(self):
        """A failed push leaves an error log; the retry reuses the same row."""
        ch = self.env['sale.channel'].search([('code', '=', self._code)], limit=1)
        if not ch:
            self.skipTest('HTTP fixture channel missing')
        bad = {'channel_code': self._code, 'external_id': 'CCR',
               'items': [{'sku': 'NOPE', 'qty': 1, 'price_vnd': 1}],
               'customer': {'name': 'R'}, 'payment_method': 'cod'}
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, bad)
        self.assertEqual(status, 422, resp)
        log1 = self.env['channel.order.log'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'CCR')], limit=1)
        self.assertEqual(log1.state, 'error')
        good = dict(bad, items=[{'sku': 'T-CONC', 'qty': 1, 'price_vnd': 100}])
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, good)
        self.assertEqual(status, 201, resp)
        log2 = self.env['channel.order.log'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'CCR')], limit=1)
        self.assertEqual(log1.id, log2.id)
        self.assertEqual(log2.state, 'done')


class TestChannelHttp(HttpCase):
    """HTTP plumbing: status codes, headers, audit rows. Fixtures committed
    so the server thread can see them; cleaned up afterwards."""

    def setUp(self):
        super().setUp()
        reg = Registry(self.env.cr.dbname)
        with reg.cursor() as cr:
            env = Environment(cr, SUPERUSER_ID, {})
            self._code = 't_http'
            ch = env['sale.channel'].search([('code', '=', self._code)], limit=1)
            if not ch:
                ch = env['sale.channel'].create({'code': self._code, 'name': 'HTTP'})
                prod = env['product.product'].create({
                    'name': 'Http', 'default_code': 'T-HTTP', 'list_price': 50})
                env['channel.product.map'].create({
                    'channel_id': ch.id, 'product_id': prod.id, 'external_sku': 'T-HTTP'})
            cr.commit()
            self._key = ch.api_key

    def tearDown(self):
        reg = Registry(self.env.cr.dbname)
        with reg.cursor() as cr:
            env = Environment(cr, SUPERUSER_ID, {})
            ch = env['sale.channel'].search([('code', '=', self._code)], limit=1)
            if ch:
                env['sale.order'].search([('channel_id', '=', ch.id)]).unlink()
                env['channel.order.log'].search([('channel_id', '=', ch.id)]).unlink()
                env['channel.api.audit'].search([('channel_id', '=', ch.id)]).unlink()
                env['channel.product.map'].search([('channel_id', '=', ch.id)]).unlink()
                env['product.product'].search([('default_code', '=', 'T-HTTP')]).unlink()
                env['res.partner'].search([('email', '=', 'http@mail.com')]).unlink()
                ch.unlink()
            cr.commit()
        super().tearDown()

    def _post(self, body, key=None):
        return self.url_open(
            '/api/channel/order_push', data=json.dumps(body),
            headers={'Content-Type': 'application/json',
                     'X-Channel-Key': key if key is not None else self._key})

    def test_http_push_and_audit(self):
        body = {'channel_code': self._code, 'external_id': 'H1',
                'items': [{'sku': 'T-HTTP', 'qty': 1, 'price_vnd': 50}],
                'customer': {'name': 'H', 'email': 'http@mail.com'},
                'payment_method': 'bank'}
        resp = self._post(body)
        self.assertEqual(resp.status_code, 201, resp.content[:500])
        data = json.loads(resp.content.decode())
        self.assertTrue(data['success'])
        self.assertIn('request_id', data)
        self.assertTrue(resp.headers.get('X-Request-Id'))
        # Audit row is committed by the server thread; read it fresh.
        reg = Registry(self.env.cr.dbname)
        with reg.cursor() as cr:
            env = Environment(cr, SUPERUSER_ID, {})
            row = env['channel.api.audit'].search(
                [('correlation_id', '=', data['request_id'])], limit=1)
            self.assertTrue(row)
            self.assertEqual(row.operation, 'order_push')

    def test_http_auth_and_validation_status(self):
        body = {'channel_code': self._code, 'external_id': 'H2',
                'items': [{'sku': 'T-HTTP', 'qty': 1, 'price_vnd': 50}],
                'customer': {}, 'payment_method': 'cod'}
        resp = self._post(body, key='wrong')
        self.assertEqual(resp.status_code, 401)
        bad = dict(body, payment_method='bitcoin')
        resp = self._post(bad)
        self.assertEqual(resp.status_code, 422)
        resp = self.url_open('/api/channel/stock/T-HTTP?channel_code=%s' % self._code,
                             headers={'X-Channel-Key': 'wrong'})
        self.assertEqual(resp.status_code, 401)
