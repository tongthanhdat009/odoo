# Part of Odoo. See LICENSE file for full copyright and licensing details.

from unittest.mock import patch

from odoo import SUPERUSER_ID
from odoo.api import Environment
from odoo.modules.registry import Registry
from odoo.tests.common import HttpCase, TransactionCase

from odoo.addons.multi_channel_base.controllers.channel_api import (
    _enqueue_op,
    service_cancel_order,
    service_get_order,
    service_order_push,
)


def _push(env, ch, ext, sku='P2-A', qty=2, price=1000, payment='cod'):
    body = {
        'channel_code': ch.code, 'external_id': ext,
        'items': [{'sku': sku, 'qty': qty, 'price_vnd': price}],
        'customer': {'name': 'P2', 'email': '%s@mail.com' % ext},
        'payment_method': payment,
    }
    resp, status, _info = service_order_push(env, ch.code, ch.api_key, body)
    assert status == 201, resp
    return resp['data']['order']


def _process(job):
    return job._process_one()


class ChannelP2Case(TransactionCase):

    def _make_channel(self, code='p2_wibu', **kw):
        vals = {'code': code, 'name': code.upper()}
        vals.update(kw)
        return self.env['sale.channel'].create(vals)

    def _make_product(self, code, price=1000, policy='order'):
        tax = self.env['account.tax'].search(
            [('amount', '=', 10), ('type_tax_use', '=', 'sale'),
             ('company_id', '=', self.env.company.id)], limit=1)
        if not tax:
            group = self.env['account.tax.group'].search(
                [('company_id', '=', self.env.company.id)], limit=1)
            if not group:
                group = self.env['account.tax.group'].create({
                    'name': 'T VAT', 'company_id': self.env.company.id})
            tax = self.env['account.tax'].create({
                'name': 'VAT 10', 'amount': 10, 'type_tax_use': 'sale',
                'tax_group_id': group.id, 'company_id': self.env.company.id})
        return self.env['product.product'].create({
            'name': 'P2 %s' % code, 'default_code': code,
            'list_price': price, 'sale_ok': True, 'is_storable': True,
            'invoice_policy': policy, 'taxes_id': [(6, 0, tax.ids)],
        })

    def _add_stock(self, product, qty):
        wh = self.env['stock.warehouse'].search(
            [('company_id', '=', self.env.company.id)], limit=1)
        if not wh:
            wh = self.env['stock.warehouse'].create({
                'name': 'WH T', 'code': 'WHT',
                'company_id': self.env.company.id})
        self.env['stock.quant']._update_available_quantity(
            product, wh.lot_stock_id, qty)

    def _bank_journal(self, company):
        journal = self.env['account.journal'].search([
            ('type', '=', 'bank'), ('company_id', '=', company.id)], limit=1)
        if not journal:
            journal = self.env['account.journal'].create({
                'name': 'Bank T', 'code': 'BKT', 'type': 'bank',
                'company_id': company.id})
        if not journal.inbound_payment_method_line_ids:
            method = self.env['account.payment.method'].search(
                [('payment_type', '=', 'inbound')], limit=1)
            self.env['account.payment.method.line'].create({
                'journal_id': journal.id, 'payment_method_id': method.id})
        return journal

    # --- full flow ---

    def test_full_flow_to_paid(self):
        ch = self._make_channel()
        self._make_product('P2-A')
        self._add_stock(self.env['product.product'].search(
            [('default_code', '=', 'P2-A')], limit=1), 10)
        _push(self.env, ch, 'F1')
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'confirm_order', 'F1', {}, 'confirm')
        self.assertEqual(status, 202, resp)
        job = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(_process(job), 'done')
        order = self.env['sale.order'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'F1')], limit=1)
        self.assertEqual(order.state, 'sale')
        self.assertTrue(order.picking_ids)
        picking = order.picking_ids[0]
        picking.move_ids.quantity = 2.0
        picking.button_validate()
        self.assertEqual(order.delivery_status, 'full')
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'create_invoice', 'F1', {'post': True}, 'invoice')
        self.assertEqual(status, 202, resp)
        job2 = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(_process(job2), 'done')
        self.assertEqual(order.invoice_status, 'invoiced')
        invoice = order.invoice_ids.filtered(lambda m: m.move_type == 'out_invoice')[0]
        self.assertEqual(invoice.state, 'posted')
        # 1000 x 2 + 10% tax
        self.assertEqual(invoice.amount_total, 2200)
        journal = self._bank_journal(ch.company_id)
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'register_payment', 'TX-F1',
            {'invoice': invoice.name, 'amount': 2200,
             'journal_id': journal.id, 'transaction_ref': 'TX-F1'}, 'payment')
        self.assertEqual(status, 202, resp)
        job3 = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(_process(job3), 'done')
        self.assertEqual(invoice.payment_state, 'paid')
        # Lifecycle now paid.
        resp, status, _ = service_get_order(self.env, ch.code, ch.api_key, 'F1')
        self.assertEqual(resp['data']['stage'], 'paid')
        self.assertEqual(resp['data']['invoices'][0]['payment_state'], 'paid')
        # No doubling anywhere.
        self.assertEqual(len(order.picking_ids), 1)
        self.assertEqual(len(order.invoice_ids.filtered(
            lambda m: m.move_type == 'out_invoice')), 1)
        self.assertEqual(
            self.env['account.payment'].search_count(
                [('journal_id', '=', journal.id)]), 1)
        # Replay enqueue returns the recorded result, creates nothing new.
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'register_payment', 'TX-F1',
            {'invoice': invoice.name, 'amount': 2200,
             'journal_id': journal.id, 'transaction_ref': 'TX-F1'}, 'payment')
        self.assertEqual(status, 200, resp)
        self.assertTrue(resp['data'].get('duplicate'))
        self.assertEqual(
            self.env['account.payment'].search_count(
                [('journal_id', '=', journal.id)]), 1)

    def test_invoice_policy_delivery_partial(self):
        ch = self._make_channel()
        prod = self._make_product('P2-D', policy='delivery', price=500)
        self._add_stock(prod, 10)
        _push(self.env, ch, 'D1', sku='P2-D', price=500)
        job, _ = self.env['channel.sync.job']._enqueue(
            self.env, ch, 'confirm_order', 'D1', {})
        self.assertEqual(_process(job), 'done')
        order = self.env['sale.order'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'D1')], limit=1)
        picking = order.picking_ids[0]
        picking.move_ids.quantity = 1.0  # deliver 1 of 2
        res = picking.button_validate()
        if isinstance(res, dict):  # backorder wizard: confirm the partial
            wiz = self.env[res['res_model']].with_context(**res['context']).create({})
            wiz.process()
        self.assertEqual(order.delivery_status, 'partial')
        job2, _ = self.env['channel.sync.job']._enqueue(
            self.env, ch, 'create_invoice', 'D1', {'post': True})
        self.assertEqual(_process(job2), 'done')
        invoice = order.invoice_ids.filtered(lambda m: m.move_type == 'out_invoice')[0]
        # 1 unit x 500 + 10% = 550, not 1100.
        self.assertEqual(invoice.amount_total, 550)

    def test_invoice_policy_order_before_delivery(self):
        ch = self._make_channel()
        self._make_product('P2-O', policy='order', price=500)
        _push(self.env, ch, 'O1', sku='P2-O', price=500)
        job, _ = self.env['channel.sync.job']._enqueue(
            self.env, ch, 'confirm_order', 'O1', {})
        self.assertEqual(_process(job), 'done')
        job2, _ = self.env['channel.sync.job']._enqueue(
            self.env, ch, 'create_invoice', 'O1', {'post': False})
        self.assertEqual(_process(job2), 'done')
        order = self.env['sale.order'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'O1')], limit=1)
        invoice = order.invoice_ids.filtered(lambda m: m.move_type == 'out_invoice')[0]
        self.assertEqual(invoice.state, 'draft')  # created, not posted
        self.assertEqual(invoice.amount_total, 1100)

    # --- cancel rules ---

    def test_cancel_rules(self):
        ch = self._make_channel()
        self._make_product('P2-C')
        _push(self.env, ch, 'C1', sku='P2-C')
        resp, status, _ = service_cancel_order(self.env, ch.code, ch.api_key, 'C1')
        self.assertEqual(status, 200, resp)
        self.assertEqual(resp['data']['stage'], 'cancel')
        resp, status, _ = service_cancel_order(self.env, ch.code, ch.api_key, 'C1')
        self.assertEqual(status, 200, resp)  # already cancelled: idempotent
        _push(self.env, ch, 'C2', sku='P2-C')
        job, _ = self.env['channel.sync.job']._enqueue(
            self.env, ch, 'confirm_order', 'C2', {})
        self.assertEqual(_process(job), 'done')
        resp, status, _ = service_cancel_order(self.env, ch.code, ch.api_key, 'C2')
        self.assertEqual(status, 422, resp)
        self.assertIn('stage', resp['error']['message'])

    # --- money correctness ---

    def test_money_and_company_isolation(self):
        ch = self._make_channel()
        prod = self._make_product('P2-M', price=333)
        self._add_stock(prod, 10)
        _push(self.env, ch, 'M1', sku='P2-M', qty=3, price=333)
        order = self.env['sale.order'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'M1')], limit=1)
        # 333 x 3 = 999 + 10% = 1098.9 (rounding by currency).
        self.assertAlmostEqual(order.amount_total, 1098.9, places=1)
        self.assertEqual(order.currency_id, ch.company_id.currency_id)
        # Channel B cannot see or touch channel A orders.
        ch_b = self._make_channel('p2_b')
        resp, status, _ = service_get_order(self.env, ch_b.code, ch_b.api_key, 'M1')
        self.assertEqual(status, 404, resp)
        resp, status, _ = _enqueue_op(
            self.env, ch_b.code, ch_b.api_key, 'confirm_order', 'M1', {}, 'confirm')
        self.assertEqual(status, 202, resp)  # enqueued, but fails scoped
        job = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(_process(job), 'error')
        self.assertIn('not found', job.error.lower())

    # --- retry / dead-letter / requeue ---

    def test_retry_dead_requeue(self):
        ch = self._make_channel()
        self._make_product('P2-R')
        _push(self.env, ch, 'R1', sku='P2-R')
        job, _ = self.env['channel.sync.job']._enqueue(
            self.env, ch, 'confirm_order', 'R1', {})
        job.max_attempts = 2
        with patch.object(type(job), '_run_confirm_order',
                          side_effect=RuntimeError('boom')):
            self.assertEqual(_process(job), 'pending')
            self.assertEqual(job.attempts, 1)
            self.assertTrue(job.next_run)
            self.assertEqual(_process(job), 'dead')
        job.action_requeue()
        self.assertEqual((job.state, job.attempts), ('pending', 0))
        self.assertEqual(_process(job), 'done')  # real handler now runs
        with self.assertRaises(Exception):
            job.action_requeue()  # done jobs cannot requeue

    def test_reap_stale_running(self):
        ch = self._make_channel()
        self._make_product('P2-S')
        _push(self.env, ch, 'S1', sku='P2-S')
        job, _ = self.env['channel.sync.job']._enqueue(
            self.env, ch, 'confirm_order', 'S1', {})
        job.write({'state': 'running',
                   'started_at': '2000-01-01 00:00:00'})
        report = self.env['channel.sync.job']._cron_process_jobs()
        self.assertEqual(report['reaped'], 1)
        self.assertEqual(job.state, 'done', job.error)

    def test_claim_skips_not_due(self):
        ch = self._make_channel()
        Job = self.env['channel.sync.job']
        now_due = [Job.create({
            'channel_id': ch.id, 'operation': 'confirm_order',
            'external_id': 'D%d' % i}) for i in range(3)]
        future = Job.create({
            'channel_id': ch.id, 'operation': 'confirm_order',
            'external_id': 'FUTURE', 'next_run': '2999-01-01 00:00:00'})
        claimed = Job._claim_jobs(limit=10)
        self.assertEqual(set(claimed.ids), {j.id for j in now_due})
        self.assertNotIn(future.id, claimed.ids)

    def test_placeholder_replaced_by_http_class(self):
        self.assertTrue(True)


class TestConcurrentEnqueueHttp(HttpCase):
    def setUp(self):
        super().setUp()
        with Registry(self.env.cr.dbname).cursor() as cr:
            env = Environment(cr, SUPERUSER_ID, {})
            self._code = 'p2_conch'
            ch = env['sale.channel'].search([('code', '=', self._code)], limit=1)
            if not ch:
                ch = env['sale.channel'].create({'code': self._code, 'name': 'CONCH'})
                prod = env['product.product'].create({
                    'name': 'ConcH', 'default_code': 'P2-CONCH', 'list_price': 100})
                env['channel.product.map'].create({
                    'channel_id': ch.id, 'product_id': prod.id,
                    'external_sku': 'P2-CONCH'})
                partner = env['res.partner'].create({'name': 'ConcH'})
                env['sale.order'].create({
                    'partner_id': partner.id, 'company_id': ch.company_id.id,
                    'channel_id': ch.id, 'external_id': 'CC9',
                    'order_line': [(0, 0, {'product_id': prod.id,
                                            'product_uom_qty': 1, 'price_unit': 100})],
                })
            cr.commit()
            self._key = ch.api_key

    def tearDown(self):
        with Registry(self.env.cr.dbname).cursor() as cr:
            env = Environment(cr, SUPERUSER_ID, {})
            ch = env['sale.channel'].search([('code', '=', self._code)], limit=1)
            if ch:
                env['sale.order'].search([('channel_id', '=', ch.id)]).unlink()
                env['channel.order.log'].search([('channel_id', '=', ch.id)]).unlink()
                env['channel.api.audit'].search([('channel_id', '=', ch.id)]).unlink()
                env['channel.product.map'].search([('channel_id', '=', ch.id)]).unlink()
                env['channel.sync.job'].search([('channel_id', '=', ch.id)]).unlink()
                env['product.product'].search([('default_code', '=', 'P2-CONCH')]).unlink()
                ch.unlink()
            cr.commit()
        super().tearDown()

    def test_concurrent_enqueue_single_job(self):
        import threading

        import requests
        barrier = threading.Barrier(2)
        results = []
        url = self.base_url() + '/api/channel/order/CC9/confirm'

        def worker():
            try:
                barrier.wait(timeout=60)
                resp = requests.post(
                    url, json={'channel_code': self._code},
                    headers={'X-Channel-Key': self._key}, timeout=60)
                results.append((resp.status_code, resp.json()))
            except Exception as exc:  # noqa: BLE001
                results.append(('exc', str(exc)[:200]))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        with self.allow_requests(all_requests=True):
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=120)
        self.assertEqual(len(results), 2, results)
        self.assertTrue(all(r[0] == 202 for r in results), results)
        job_ids = [r[1]['data']['job'] for r in results]
        self.assertEqual(job_ids[0], job_ids[1])
        with Registry(self.env.cr.dbname).cursor() as cr:
            env = Environment(cr, SUPERUSER_ID, {})
            ch = env['sale.channel'].search([('code', '=', self._code)], limit=1)
            n = env['channel.sync.job'].search_count(
                [('channel_id', '=', ch.id), ('operation', '=', 'confirm_order'),
                 ('external_id', '=', 'CC9')])
            self.assertEqual(n, 1)
