# Part of Odoo. See LICENSE file for full copyright and licensing details.

import json

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests.common import HttpCase, new_test_user, tagged

from odoo.addons.multi_channel_base.controllers.channel_api import service_product, service_stock

from .test_shop_report import snapshot


@tagged('post_install', '-at_install')
class TestChannelOps(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        vnd = cls.env.ref('base.VND')
        vnd.active = True
        cls.channels = {}
        cls.products = {}
        cls.main = cls.env.company
        for code, name, sku in [
            ('wibu', 'WibuStore', 'FIG-001'),
            ('onlinemarket', 'OnlineMarket', 'P-42'),
            ('airline', 'Airline', 'FLIGHT-7-2'),
        ]:
            company = cls.env['res.company'].create({'name': 'P6 ' + name, 'currency_id': vnd.id})
            cls.env['account.chart.template'].try_loading('generic_coa', company)
            company.currency_id = vnd
            existing = cls.env['sale.channel'].with_context(active_test=False).search([('code', '=', code)])
            if existing:
                existing.code = 'p6_original_%s' % existing.id
                existing.flush_recordset(['code'])
            channel = cls.env['sale.channel'].create({
                'code': code, 'name': name, 'company_id': company.id, 'scope_stock': code != 'airline',
            })
            product = cls.env['product.product'].with_company(company).create({
                'name': name + ' item', 'default_code': 'P6-' + code, 'company_id': company.id,
                'type': 'service' if code == 'airline' else 'consu',
                'is_storable': code != 'airline', 'invoice_policy': 'order',
                'taxes_id': [Command.clear()],
            })
            cls.env['channel.product.map'].create({
                'channel_id': channel.id, 'product_id': product.id, 'external_sku': sku,
            })
            if channel.scope_stock:
                warehouse = cls.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
                cls.env['stock.quant'].with_company(company)._update_available_quantity(
                    product, warehouse.lot_stock_id, 10)
            cls.channels[code] = channel
            cls.products[code] = product

        cls.shared = cls.env['product.product'].create({
            'name': 'P6 Shared', 'default_code': 'P6-SHARED', 'is_storable': True,
        })
        companies = [cls.main] + [ch.company_id for ch in cls.channels.values()]
        for company, qty in zip(companies, [101, 12, 7, 53]):
            warehouse = cls.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
            cls.env['stock.quant'].with_company(company)._update_available_quantity(
                cls.shared, warehouse.lot_stock_id, qty)
        cls.env.flush_all()

    def _request(self, code, path, body=None, *, status=200):
        headers = {'X-Channel-Key': self.channels[code].api_key}
        data = None
        if body is None:
            path += '?channel_code=' + code
        else:
            headers['Content-Type'] = 'application/json'
            data = json.dumps({'channel_code': code, **body})
        response = self.url_open(path, headers=headers, data=data)
        self.assertEqual(response.status_code, status, response.content[:500])
        self.env.invalidate_all()
        return response.json()

    def _run_job(self, code, path, body):
        response = self._request(code, '/api/v1/channel/' + path, body, status=202)
        job = self.env['channel.sync.job'].browse(response['data']['job'])
        self.assertEqual(job._process_one(), 'done', job.error)

    def _issues(self, channel, metric):
        action = channel.with_context(metric=metric).action_open_issues()
        rows = channel.env[action['res_model']].search(action['domain'])
        self.assertEqual(channel[metric], len(rows))
        return rows

    def test_shop_orders_and_replay(self):
        for code, ref, sku, qty, price, method in [
            ('wibu', 'WB-1001', 'FIG-001', 2, 850000, 'cod'),
            ('onlinemarket', 'OM-204', 'P-42', 3, 125000, 'bank'),
            ('airline', 'ABC123', 'FLIGHT-7-2', 1, 1500000, 'internal'),
        ]:
            with self.subTest(code=code):
                channel = self.channels[code]
                body = {
                    'external_id': ref,
                    'items': [{'sku': sku, 'qty': qty, 'price_vnd': price}],
                    'customer': {'name': 'Customer ' + code, 'email': 'p6@example.test', 'phone': '0901234567'},
                    'payment_method': method,
                }
                self._request(code, '/api/channel/order_push', body, status=201)
                replay = self._request(code, '/api/channel/order_push', body)
                self.assertTrue(replay['data']['duplicate'])
                order = self.env['sale.order'].search([('channel_id', '=', channel.id), ('external_id', '=', ref)])
                self.assertEqual(len(order), 1)
                self.assertEqual(order.company_id, channel.company_id)
                self.assertEqual(order.partner_id.name, 'Customer ' + code)
                self.assertEqual(order.order_line.product_id, self.products[code])
                self.assertEqual(order.amount_untaxed, qty * price)
                self.assertEqual(order.currency_id.name, 'VND')
                self.assertEqual(order.payment_method, method)
                self.assertEqual(order.state, 'draft')
                self.assertFalse(order.invoice_ids)
                self._request('airline' if code != 'airline' else 'wibu',
                              '/api/v1/channel/order/' + ref, status=404)
                if code == 'airline':
                    self.assertEqual(channel.agent_approve_over, 0)
                    url = '/api/v1/channel/order/' + ref + '/confirm'
                    error = self._request(code, url, {}, status=403)['error']
                    self.assertEqual(error['code'], 'approval_required')
                    self.assertEqual(self._request(code, url, {}, status=403)['error']['suggestion'],
                                     error['suggestion'])
                    self.assertFalse(channel.sync_job_ids)
                    approval = self.env['channel.ai.suggestion'].browse(error['suggestion'])
                    self.assertEqual(approval.target_res_id, order.id)
                    approval.action_approve()
                self._run_job(code, 'order/' + ref + '/confirm', {})
                self.assertEqual(order.state, 'sale')
                self.assertEqual(bool(order.picking_ids), code != 'airline')
                if order.picking_ids:
                    self.assertEqual(order.picking_ids.company_id, channel.company_id)
                    available = self._request(code, '/api/channel/stock/' + sku)
                    self.assertEqual(available['data']['qty'], 10 - qty)
                    order.picking_ids.with_company(channel.company_id).button_validate()
                    self.assertEqual(order.picking_ids.state, 'done')
                self._run_job(code, 'order/' + ref + '/invoice', {'post': True})
                invoice = order.invoice_ids
                self.assertEqual(invoice.company_id, channel.company_id)
                self.assertEqual(invoice.state, 'posted')
                payment = {'invoice': invoice.name, 'amount': invoice.amount_total, 'transaction_ref': 'TX-P6'}
                if code == 'wibu':
                    self._request(code, '/api/v1/channel/reconcile', {
                        'amount': invoice.amount_total, 'transaction_ref': 'TX-P6',
                    })
                self._run_job(code, 'payments', payment)
                result = self._request(code, '/api/v1/channel/order/' + ref)
                self.assertEqual(result['data']['stage'], 'paid')
                self.assertEqual(self._issues(channel, 'reconcile_count').state, 'matched')
                self.assertEqual(self._issues(channel, 'reconcile_count').invoice_id, invoice)

    def test_four_company_stock_and_catalog(self):
        companies = [self.main.id] + [ch.company_id.id for ch in self.channels.values()]
        foreign = self.env['stock.warehouse'].search([('company_id', '=', self.main.id)], limit=1)
        env = self.env(context=dict(self.env.context, allowed_company_ids=companies, warehouse_id=foreign.id))
        for code, expected in [('wibu', 12), ('onlinemarket', 7)]:
            with self.subTest(code=code):
                channel = self.channels[code]
                stock, status, _ = service_stock(env, code, channel.api_key, 'P6-SHARED')
                self.assertEqual(status, 200, stock)
                self.assertEqual(stock['data']['qty'], expected)
                product, status, _ = service_product(env, code, channel.api_key, 'P6-SHARED')
                self.assertEqual(status, 200, product)
                self.assertEqual(product['data']['qty'], expected)
                self.assertEqual(self._request(code, '/api/channel/stock/P6-SHARED')['data']['qty'], expected)
                self.assertEqual(self._request(code, '/api/v1/channel/product/P6-SHARED')['data']['qty'], expected)
        self._request('airline', '/api/channel/stock/P6-SHARED', status=403)
        self.assertIsNone(self._request('airline', '/api/v1/channel/product/P6-SHARED')['data']['qty'])
        self._request('wibu', '/api/channel/stock/P6-onlinemarket', status=404)
        self._request('wibu', '/api/v1/channel/product/P6-onlinemarket', status=404)

    def test_airline_draft_with_unmapped_flight_and_service(self):
        channel = self.channels['airline']
        channel.write({'auto_invoice': True, 'shop_prices_included': True,
                       'airline_service_id': self.products['airline'].id})
        self._request('airline', '/api/v1/channel/order_push', {
            'external_id': 'PNR-QA', 'payment_method': 'internal',
            'items': [{'sku': 'FLIGHT-45-2', 'qty': 1, 'price_vnd': 830000},
                      {'sku': 'SVC-52', 'qty': 2, 'price_vnd': 130000}],
        }, status=201)
        order = channel.order_log_ids.sale_order_id
        self.assertEqual(order.amount_total, 1090000)
        self.assertEqual(order.state, 'draft')
        with self.assertRaises(UserError):
            order.action_confirm()
        self.assertIn('SVC-52', order.order_line[1].name)
        self.assertFalse(channel.sync_job_ids)
        job = self.env['channel.sync.job'].create({
            'channel_id': channel.id, 'operation': 'confirm_order', 'external_id': 'PNR-QA',
        })
        self.assertEqual(job._process_one(), 'error')
        self.assertEqual(order.state, 'draft')
        self.assertEqual(channel.sync_job_ids, job)
        response = self._request('airline', '/api/channel/order/PNR-QA/confirm', {}, status=403)
        self.env['channel.ai.suggestion'].browse(response['error']['suggestion']).action_approve()
        job.action_requeue()
        self.assertEqual(job._process_one(), 'done', job.error)
        self.assertEqual(order.state, 'sale')
        self.assertEqual(channel.sync_job_ids, job)

    def test_airline_orm_and_existing_draft(self):
        channel = self.channels['airline']
        orders = self.env['sale.order'].with_company(channel.company_id)
        buyer = self.env['res.partner'].create({'name': 'Airline QA', 'company_id': channel.company_id.id})
        values = {
            'partner_id': buyer.id, 'company_id': channel.company_id.id,
            'channel_id': channel.id, 'external_id': 'LEGACY-AIR',
            'order_line': [Command.create({'product_id': self.products['airline'].id, 'price_unit': 300000})],
        }
        with self.assertRaisesRegex(UserError, 'Airline'):
            orders.create(dict(values, state='sale'))
        order = orders.create(values)
        for change in [{'state': 'sale'}, {'state': 'sale', 'is_airline_order': False},
                       {'channel_id': False}, {'channel_id': self.channels['wibu'].id},
                       {'external_id': False}]:
            with self.assertRaises(UserError):
                order.write(change)
        self.assertEqual(order.state, 'draft')
        order.action_request_channel_approval()
        order.action_request_channel_approval()
        approval = self.env['channel.ai.suggestion'].search([
            ('channel_id', '=', channel.id), ('target_res_id', '=', order.id), ('kind', '=', 'approval'),
        ])
        self.assertEqual(len(approval), 1)
        approval.action_approve()
        order.action_confirm()
        self.assertEqual(order.state, 'sale')
        self.assertFalse(order.invoice_ids)

    def test_airline_personal_defaults_cannot_approve(self):
        channel = self.channels['airline']
        company = channel.company_id
        seller = new_test_user(self.env, login='airline_submitter', groups='sales_team.group_sale_salesman',
                               company_id=company.id, company_ids=[Command.set(company.ids)])
        defaults = self.env['ir.default'].with_user(seller)
        defaults.set('channel.ai.suggestion', 'state', 'approved', user_id=True)
        defaults.set('channel.ai.suggestion', 'approved_by', seller.id, user_id=True)
        buyer = self.env['res.partner'].create({'name': 'Airline QA', 'company_id': company.id})
        order = self.env['sale.order'].with_company(company).create({
            'company_id': company.id, 'channel_id': channel.id, 'external_id': 'AIR-DEFAULT',
            'user_id': seller.id, 'partner_id': buyer.id,
            'order_line': [Command.create({'product_id': self.products['airline'].id, 'price_unit': 300000})],
        })
        order.with_user(seller).action_request_channel_approval()
        approval = self.env['channel.ai.suggestion'].search([
            ('channel_id', '=', channel.id), ('target_res_id', '=', order.id), ('kind', '=', 'approval'),
        ])
        self.assertEqual(approval.state, 'draft')
        self.assertFalse(approval.approved_by)
        with self.assertRaisesRegex(UserError, 'Airline'):
            order.action_confirm()

    def test_airline_confirm_replay_without_snapshot(self):
        channel = self.channels['airline']
        channel.auto_invoice = True
        self._request(channel.code, '/api/v1/channel/order_push', {
            'external_id': 'AIR-OLD', 'payment_method': 'internal',
            'items': [{'sku': 'FLIGHT-7-2', 'qty': 1, 'price_vnd': 300000}],
        }, status=201)
        order = channel.order_log_ids.sale_order_id.with_company(channel.company_id)
        suggestions = self.env['channel.ai.suggestion']
        domain = [('channel_id', '=', channel.id), ('target_res_id', '=', order.id), ('kind', '=', 'approval')]
        approval = suggestions.search(domain)
        approval.action_approve()
        order.action_confirm()
        approval.approval_snapshot = False
        path = '/api/v1/channel/order/AIR-OLD/confirm'
        self.assertTrue(self._request(channel.code, path, {})['data']['duplicate'])
        self.assertFalse(channel.sync_job_ids)
        job = self.env['channel.sync.job'].create({
            'channel_id': channel.id, 'operation': 'confirm_order', 'external_id': order.external_id,
        })
        self.assertEqual(job._process_one(), 'done', job.error)
        self.assertTrue(json.loads(job.result)['duplicate'])
        replay = self._request(channel.code, path, {})['data']
        self.assertTrue(replay['duplicate'])
        self.assertEqual(replay['job'], job.id)
        self.assertEqual(suggestions.search(domain), approval)
        self.assertEqual(channel.sync_job_ids, job)
        self.assertFalse(order.invoice_ids)

    def test_airline_ai_draft_has_approval_but_no_financial_job(self):
        channel = self.channels['airline']
        channel.write({'scope_ai': True, 'auto_invoice': True})
        self._request(channel.code, '/api/v1/channel/order_push_draft', {
            'external_id': 'AI-AIR', 'payment_method': 'internal',
            'items': [{'sku': 'FLIGHT-7-2', 'qty': 1, 'price_vnd': 300000}],
        }, status=201)
        order = channel.order_log_ids.sale_order_id
        self.assertEqual(order.state, 'draft')
        self.assertFalse(channel.sync_job_ids)
        approval = self.env['channel.ai.suggestion'].search([
            ('channel_id', '=', channel.id), ('target_res_id', '=', order.id), ('kind', '=', 'approval'),
        ])
        self.assertEqual(len(approval), 1)
        approval.action_approve()
        order.order_line.price_unit = 450000
        with self.assertRaises(UserError):
            order.write({'state': 'sale'})

    def test_ai_push_stays_draft_on_auto_invoice_channel(self):
        channel = self.channels['wibu']
        channel.write({'auto_invoice': True, 'scope_ai': True})
        body = {'external_id': 'WB-AI', 'items': [{'sku': 'FIG-001', 'qty': 1, 'price_vnd': 100000}],
                'payment_method': 'cod', 'draft_only': False, 'confirm': True, 'post': True}
        path = '/api/v1/channel/order_push_draft'
        self._request(channel.code, path, body, status=201)
        self.assertTrue(self._request(channel.code, path, body)['data']['duplicate'])
        self._request(channel.code, '/api/channel/order_push', body, status=409)
        order = channel.order_log_ids.sale_order_id
        self.assertEqual(order.state, 'draft')
        self.assertFalse(order.invoice_ids)
        self.assertFalse(channel.sync_job_ids)
        for scope in ('scope_ai', 'scope_order_write'):
            channel[scope] = False
            self._request(channel.code, path, body, status=403)
            channel[scope] = True

    def test_channel_order_copy_and_legacy_duplicates(self):
        channel = self.channels['wibu']
        self._request(channel.code, '/api/v1/channel/order_push', {
            'external_id': 'WB-COPY', 'payment_method': 'cod',
            'items': [{'sku': 'FIG-001', 'qty': 1, 'price_vnd': 100000}],
        }, status=201)
        order = channel.order_log_ids.sale_order_id.with_company(channel.company_id)
        copy = order.copy()
        self.assertFalse(copy.channel_id)
        self.assertFalse(copy.external_id)
        self.assertEqual(copy.channel_status, 'pending')
        legacy = order.copy({'channel_id': channel.id, 'external_id': order.external_id})
        result = self._request(channel.code, '/api/v1/channel/order/WB-COPY')
        self.assertEqual(result['data']['order'], order.name)
        reports = self.env['channel.shop.order']
        reports._import_page(channel, {'items': [snapshot(external_id='WB-COPY')], 'has_more': False})
        self.assertEqual(reports.search([('channel_id', '=', channel.id)]).sale_order_id, order)
        self._run_job(channel.code, 'order/WB-COPY/confirm', {})
        self.assertEqual(order.state, 'sale')
        self.assertEqual(legacy.state, 'draft')
        channel.order_log_ids.unlink()
        self._request(channel.code, '/api/v1/channel/order/WB-COPY', status=404)

    def test_return_rejects_form_and_query_lines(self):
        channel = self.channels['wibu']
        url = '/api/v1/channel/order/WB-INPUT/return'
        headers = {'X-Channel-Key': channel.api_key}
        params = {'channel_code': channel.code, 'lines': '[{"product_id": 1, "qty": 1}]'}
        for options in ({'data': params}, {'params': params}, {'params': params, 'json': {'channel_code': channel.code}},
                        {'params': {'channel_code': channel.code}, 'data': '{"lines":'}):
            response = self.url_open(url, method='POST', headers=headers, **options)
            self.assertEqual(response.status_code, 400, response.content[:500])
        self.assertFalse(channel.sync_job_ids)
        response = self.url_open(url, method='POST', params={'channel_code': channel.code}, headers=headers)
        self.assertEqual(response.status_code, 202)
        self.env.invalidate_all()
        self.assertEqual(channel.sync_job_ids._payload_dict(), {})

    def test_partial_return_and_retries(self):
        channel = self.channels['wibu']
        self._request(channel.code, '/api/v1/channel/order_push', {
            'external_id': 'WB-RET', 'payment_method': 'cod',
            'items': [{'sku': 'FIG-001', 'qty': 3, 'price_vnd': 100000},
                      {'sku': 'P6-SHARED', 'qty': 2, 'price_vnd': 50000}],
        }, status=201)
        self._run_job(channel.code, 'order/WB-RET/confirm', {})
        delivery = channel.order_log_ids.sale_order_id.picking_ids.with_company(channel.company_id)
        delivery.button_validate()
        self.assertEqual(delivery.state, 'done')
        url = '/api/v1/channel/order/WB-RET/return'
        product = self.products['wibu']
        line = {'product_id': product.id, 'qty': 1}
        for lines in ([], None, [None], [line, line], [dict(line, qty=False)], [dict(line, qty='NaN')],
                      [dict(line, qty=4)], [dict(line, product_id=self.products['airline'].id)]):
            self._request(channel.code, url, {'lines': lines}, status=422)
        self.assertFalse(channel.sync_job_ids.filtered(lambda job: job.operation == 'process_return'))
        body = {'lines': [line]}
        accepted = self._request(channel.code, url, body, status=202)
        job = self.env['channel.sync.job'].browse(accepted['data']['job'])
        self._request(channel.code, url, {}, status=409)
        self.assertEqual(job._process_one(), 'done', job.error)
        replay = self._request(channel.code, url, body)
        self.assertTrue(replay['data']['duplicate'])
        self.assertEqual(replay['data']['job'], job.id)
        self._request(channel.code, url, {'lines': [dict(line, qty=2)]}, status=409)
        self.assertEqual(len(delivery.return_ids), 1)
        self.assertEqual(delivery.return_ids.move_ids.product_id, product)
        self.assertEqual(delivery.return_ids.move_ids.product_uom_qty, 1)

    def test_return_rejects_unknown_excess_and_damaged_payloads(self):
        channel = self.channels['wibu']
        product = self.products['wibu']
        self._request(channel.code, '/api/v1/channel/order_push', {
            'external_id': 'WB-BAD', 'payment_method': 'cod',
            'items': [{'sku': 'FIG-001', 'qty': 2, 'price_vnd': 100000}],
        }, status=201)
        self._run_job(channel.code, 'order/WB-BAD/confirm', {})
        delivery = channel.order_log_ids.sale_order_id.picking_ids.with_company(channel.company_id)
        delivery.button_validate()
        job = self.env['channel.sync.job'].create({
            'channel_id': channel.id, 'operation': 'process_return', 'external_id': 'WB-BAD',
        })
        for payload in (
            json.dumps({'lines': [{'product_id': product.id, 'qty': 3}]}),
            json.dumps({'lines': [{'product_id': product.id, 'qty': 1}, {'product_id': self.shared.id, 'qty': 1}]}),
            '{"lines": [',
        ):
            job.payload = payload
            self.assertEqual(job._process_one(), 'error', payload)
            self.assertFalse(delivery.return_ids)
            job.action_requeue()
        job.payload = '{}'
        self.assertEqual(job._process_one(), 'done', job.error)
        self.assertEqual(delivery.return_ids.move_ids.product_uom_qty, 2)

    def test_inclusive_vnd_preserves_tax_and_collected_total(self):
        channel = self.channels['wibu']
        channel.shop_prices_included = True
        company = channel.company_id
        tax = self.env['account.tax'].with_company(company).create({
            'name': 'Shop VAT', 'amount': 15, 'company_id': company.id, 'type_tax_use': 'sale',
        })
        self.products['wibu'].taxes_id = tax
        self._request('wibu', '/api/v1/channel/order_push', {
            'external_id': 'WB-TAX', 'payment_method': 'cod',
            'items': [{'sku': 'FIG-001', 'qty': 2, 'price_vnd': 115000}],
        }, status=201)
        order = channel.order_log_ids.sale_order_id
        self.assertEqual(order.amount_total, 230000)
        self.assertEqual(order.amount_tax, 30000)

    def test_stock_mismatch_recheck_and_resolution(self):
        channel = self.channels['wibu']
        url = '/api/v1/channel/stock_check'
        report = {'sku': 'P6-SHARED', 'shop_qty': 8}
        self._request('airline', url, report, status=403)
        self._request('wibu', url, dict(report, sku='P6-UNKNOWN'), status=404)
        for invalid in [None, False, 'five', -1]:
            self._request('wibu', url, dict(report, shop_qty=invalid), status=400)
        self.assertFalse(self._issues(channel, 'stock_mismatch_count'))
        for _ in range(2):
            self.assertEqual(self._request('wibu', url, report)['data'],
                             dict(report, qty=12, mismatch=True, apply_allowed=False))
        alert = self._issues(channel, 'stock_mismatch_count')
        self.assertEqual(len(alert), 1)
        self.assertEqual((alert.shop_qty, alert.odoo_qty), (8, 12))
        self.assertEqual(self._request('wibu', '/api/channel/stock/P6-SHARED')['data']['qty'], 12)
        self.assertFalse(self._issues(self.channels['onlinemarket'], 'stock_mismatch_count'))
        wizard = self.env['channel.stock.check'].create({
            'channel_id': channel.id, 'sku': 'P6-SHARED', 'shop_qty': 12})
        foreign = self.env['stock.warehouse'].search([('company_id', '=', self.main.id)], limit=1)
        wizard.with_context(location=foreign.lot_stock_id.id).action_compare()
        self.assertEqual(alert.state, 'resolved')
        self.assertFalse(self._issues(channel, 'stock_mismatch_count'))
        self._request('wibu', url, dict(report, shop_qty=0))
        self.assertEqual(alert.state, 'new')
        self.assertEqual(self._issues(channel, 'stock_mismatch_count'), alert)

    def test_stock_apply_requires_shop_baseline_and_no_local_change(self):
        def check(qty):
            return self._request('wibu', '/api/v1/channel/stock_check', {
                'sku': 'FIG-001', 'shop_qty': qty,
            })['data']['apply_allowed']

        self.assertFalse(check(3))
        channel = self.channels['wibu']
        self.env['channel.stock.check'].create({
            'channel_id': channel.id, 'sku': 'FIG-001', 'shop_qty': 10,
        }).action_compare()
        self.assertFalse(check(3))
        self.assertTrue(check(10))
        self.assertFalse(check(9))
        company = channel.company_id
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
        self.env['stock.quant'].with_company(company)._update_available_quantity(
            self.products['wibu'], warehouse.lot_stock_id, 5)
        self.assertTrue(check(10))
        self.assertTrue(check(15))
        self.assertFalse(check(10))

    def test_failed_order_retry_and_company_rules(self):
        channel = self.channels['wibu']
        body = {'external_id': 'WB-ERR', 'items': [{'sku': 'FIG-MISSING', 'qty': 1, 'price_vnd': 450000}],
                'payment_method': 'cod'}
        self._request('wibu', '/api/channel/order_push', body, status=422)
        self._request('onlinemarket', '/api/channel/order_push', body, status=422)
        response = self._request('wibu', '/api/v1/channel/payments',
                                 {'invoice': 'P6-NO-INVOICE', 'amount': 450000, 'transaction_ref': 'TX-WB-ERR'},
                                 status=202)
        job = self.env['channel.sync.job'].browse(response['data']['job'])
        self.assertEqual(job._process_one(), 'error')
        self.assertEqual(self._issues(channel, 'job_error_count'), job)
        self._request('wibu', '/api/v1/channel/reconcile', {'transaction_ref': 'TX-WB-ERR', 'amount': 450000})
        alerts = self.env['channel.sync.alert']
        alerts._cron_missing_map_alerts()
        for company in [self.main] + [ch.company_id for ch in self.channels.values()]:
            user = new_test_user(self.env, login='p6_%s' % company.id,
                                 company_id=company.id, company_ids=[Command.set(company.ids)])
            for model in ['sale.channel', 'channel.product.map', 'channel.order.log',
                          'channel.sync.job', 'channel.sync.alert', 'channel.api.audit', 'channel.payment.reconcile']:
                records = self.env[model].with_user(user).search([])
                visible = records if model == 'sale.channel' else records.channel_id
                self.assertFalse(visible.company_id - company)
                if company == channel.company_id:
                    self.assertIn(channel, visible)
        job.action_requeue()
        self.assertFalse(self._issues(channel, 'job_error_count'))
        self.assertEqual(self._issues(channel, 'order_error_count').external_id, 'WB-ERR')
        self.env['channel.product.map'].create({
            'channel_id': channel.id, 'product_id': self.shared.id, 'external_sku': 'FIG-MISSING'})
        self._request('wibu', '/api/channel/order_push', body, status=201)
        alerts._cron_missing_map_alerts()
        self.assertFalse(self._issues(channel, 'order_error_count'))
        self.assertEqual(channel.sync_alert_ids.state, 'resolved')
        self.assertEqual(self.channels['onlinemarket'].order_error_count, 1)
        self.assertEqual(self.channels['onlinemarket'].sync_alert_ids.state, 'new')

    def test_payment_rejects_foreign_journal_and_conflicting_report(self):
        channel = self.channels['onlinemarket']
        company = channel.company_id
        usd = self.env.ref('base.USD')
        bank = self.env['account.journal'].with_company(company).create({
            'type': 'bank', 'name': 'Test foreign bank', 'code': 'USDB', 'currency_id': usd.id,
        })
        self._request(channel.code, '/api/channel/order_push', {
            'external_id': 'OM-USD', 'items': [{'sku': 'P-42', 'qty': 1, 'price_vnd': 100}],
            'payment_method': 'bank',
        }, status=201)
        self._run_job(channel.code, 'order/OM-USD/confirm', {})
        self._run_job(channel.code, 'order/OM-USD/invoice', {'post': True})
        invoice = channel.order_log_ids.sale_order_id.invoice_ids
        for ref in ('USD-REPORT', 'USD-BANK'):
            data = {'amount': invoice.amount_total, 'transaction_ref': ref}
            self._request(channel.code, '/api/v1/channel/reconcile', data)
            report = self.env['channel.payment.reconcile'].search([
                ('channel_id', '=', channel.id), ('transaction_ref', '=', ref),
            ])
            if ref == 'USD-REPORT':
                report.currency_id = usd
            else:
                data['journal_id'] = bank.id
            original_currency = report.currency_id
            data['invoice'] = invoice.name
            response = self._request(channel.code, '/api/v1/channel/payments', data, status=202)
            job = self.env['channel.sync.job'].browse(response['data']['job'])
            self.assertEqual(job._process_one(), 'error', job.error)
            self.assertIn('original reconciliation' if ref == 'USD-REPORT' else 'currencies', job.error)
            self.assertEqual(report.currency_id, original_currency)
            self.assertFalse(report.invoice_id)
            self.assertEqual(invoice.amount_residual, invoice.amount_total)

    def test_foreign_invoice_same_amount(self):
        channel = self.channels['onlinemarket']
        invoice = self.env['account.move'].with_company(channel.company_id).create({
            'move_type': 'out_invoice', 'currency_id': self.env.ref('base.USD').id,
            'partner_id': self.env['res.partner'].create({'name': 'USD test', 'company_id': channel.company_id.id}).id,
            'invoice_date': '2026-01-06',
            'invoice_line_ids': [Command.create({
                'product_id': self.products[channel.code].id, 'quantity': 1, 'price_unit': 100,
                'tax_ids': [Command.clear()],
            })],
        })
        invoice.action_post()
        report = {'transaction_ref': 'TX-USD', 'amount': invoice.amount_total, 'invoice': invoice.name}
        response = self._request(channel.code, '/api/v1/channel/reconcile', report)
        self.assertEqual(response['data']['state'], 'mismatch')
        reconciliation = self._issues(channel, 'reconcile_count')
        self.assertEqual(reconciliation.currency_id, self.env.ref('base.VND'))
        reconciliation.action_confirm()
        self.assertEqual(reconciliation.state, 'mismatch')

    def test_reconcile_mismatch_confirm_and_replay(self):
        channel = self.channels['onlinemarket']
        url = '/api/v1/channel/reconcile'
        report = {'transaction_ref': 'TX-OM-33', 'amount': 125000}
        self.assertEqual(self._request(channel.code, url, report)['data']['state'], 'pending')
        reconciliation = self._issues(channel, 'reconcile_count')
        with self.assertRaises(UserError):
            reconciliation.action_confirm()
        body = {'external_id': 'OM-33', 'items': [{'sku': 'P-42', 'qty': 1, 'price_vnd': 125000}],
                'payment_method': 'bank'}
        self._request(channel.code, '/api/channel/order_push', body, status=201)
        self._run_job(channel.code, 'order/OM-33/confirm', {})
        self._run_job(channel.code, 'order/OM-33/invoice', {'post': True})
        invoice = channel.order_log_ids.sale_order_id.invoice_ids
        report['invoice'] = invoice.name
        wrong = dict(report, amount=124999)
        self.assertEqual(self._request(channel.code, url, wrong)['data']['state'], 'mismatch')
        reconciliation.action_confirm()
        self.assertEqual(reconciliation.state, 'mismatch')
        with self.assertRaises(ValidationError):
            reconciliation.channel_id = self.channels['wibu']
        self.assertEqual(self._request(channel.code, url, report)['data']['state'], 'matched')
        reconciliation.currency_id = False
        reconciliation.action_confirm()
        self.assertEqual(reconciliation.state, 'mismatch')
        reconciliation.currency_id = channel.currency_id
        replay = {'transaction_ref': report['transaction_ref'], 'amount': report['amount']}
        self.assertEqual(self._request(channel.code, url, replay)['data']['state'], 'matched')
        reconciliation.action_confirm()
        self.assertEqual(self._request(channel.code, url, replay)['data']['state'], 'confirmed')
        self.assertEqual(reconciliation.invoice_id, invoice)
        self._request(channel.code, url, dict(report, invoice='Other invoice'), status=409)
        self.assertEqual(self._request(channel.code, url, report)['data']['state'], 'confirmed')
        self._request(channel.code, url, wrong, status=409)
        self.assertEqual(reconciliation.amount, 125000)
        self.assertFalse(self._issues(channel, 'reconcile_count'))
