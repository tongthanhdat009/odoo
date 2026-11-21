# Part of Odoo. See LICENSE file for full copyright and licensing details.

import json

from odoo.tests.common import TransactionCase

from odoo.addons.multi_channel_base.controllers.channel_api import (
    service_get_order,
    service_order_push,
)


def _push(env, ch, ext, sku='AI-A', qty=2, price=1000, payment='cod'):
    body = {
        'channel_code': ch.code, 'external_id': ext,
        'items': [{'sku': sku, 'qty': qty, 'price_vnd': price}],
        'customer': {'name': 'AI', 'email': '%s@mail.com' % ext},
        'payment_method': payment,
    }
    resp, status, _info = service_order_push(env, ch.code, ch.api_key, body)
    assert status == 201, resp
    return resp['data']['order']


class TestAutoInvoice(TransactionCase):

    def _make_channel(self, code='ai_wibu', **kw):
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
            'name': 'AI %s' % code, 'default_code': code,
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

    def _job(self, ch, operation, ref):
        return self.env['channel.sync.job'].search([
            ('channel_id', '=', ch.id), ('operation', '=', operation),
            ('external_id', '=', ref)], limit=1)

    def _order(self, ch, ext):
        return self.env['sale.order'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', ext)], limit=1)

    def test_push_with_auto_invoice_creates_confirm_job(self):
        ch = self._make_channel(auto_invoice=True)
        self._make_product('AI-A')
        _push(self.env, ch, 'AI1')
        job = self._job(ch, 'confirm_order', 'AI1')
        self.assertTrue(job)
        self.assertEqual(job.state, 'pending')
        self.assertEqual(self._order(ch, 'AI1').state, 'draft')

    def test_auto_chain_ends_posted_plus_paid(self):
        ch = self._make_channel(auto_invoice=True)
        self._make_product('AI-B')
        self._add_stock(self.env['product.product'].search(
            [('default_code', '=', 'AI-B')], limit=1), 10)
        self._bank_journal(ch.company_id)
        _push(self.env, ch, 'AI2', sku='AI-B')
        confirm = self._job(ch, 'confirm_order', 'AI2')
        self.assertTrue(confirm)
        self.assertEqual(confirm._process_one(), 'done')
        order = self._order(ch, 'AI2')
        self.assertEqual(order.state, 'sale')
        invoice_job = self._job(ch, 'create_invoice', 'AI2')
        self.assertTrue(invoice_job)
        self.assertTrue(json.loads(invoice_job.payload or '{}').get('post'))
        self.assertEqual(invoice_job._process_one(), 'done')
        order.invalidate_recordset()
        invoice = order.invoice_ids.filtered(
            lambda m: m.move_type == 'out_invoice')[0]
        self.assertEqual(invoice.state, 'posted')
        pay_job = self.env['channel.sync.job'].search([
            ('channel_id', '=', ch.id),
            ('operation', '=', 'register_payment')], limit=1)
        self.assertTrue(pay_job)
        payload = json.loads(pay_job.payload or '{}')
        self.assertEqual(payload['invoice'], invoice.name)
        self.assertEqual(payload['amount'], invoice.amount_total)
        self.assertNotIn('journal_id', payload)
        self.assertEqual(pay_job._process_one(), 'done')
        invoice.invalidate_recordset()
        self.assertEqual(invoice.payment_state, 'paid')
        resp, status, _ = service_get_order(
            self.env, ch.code, ch.api_key, 'AI2')
        self.assertEqual(status, 200, resp)
        self.assertEqual(resp['data']['stage'], 'paid')

    def test_replay_stays_idempotent(self):
        ch = self._make_channel(auto_invoice=True)
        self._make_product('AI-C')
        self._add_stock(self.env['product.product'].search(
            [('default_code', '=', 'AI-C')], limit=1), 10)
        self._bank_journal(ch.company_id)
        _push(self.env, ch, 'AI3', sku='AI-C')
        self._job(ch, 'confirm_order', 'AI3')._process_one()
        self._job(ch, 'create_invoice', 'AI3')._process_one()
        pay_job = self.env['channel.sync.job'].search([
            ('channel_id', '=', ch.id),
            ('operation', '=', 'register_payment')], limit=1)
        pay_job._process_one()
        n_inv = self.env['account.move'].search_count(
            [('company_id', '=', ch.company_id.id),
             ('move_type', '=', 'out_invoice')])
        n_pay = self.env['account.payment'].search_count(
            [('company_id', '=', ch.company_id.id)])
        # Same payload replays as duplicate; cron finds nothing pending.
        body = {'channel_code': ch.code, 'external_id': 'AI3',
                'items': [{'sku': 'AI-C', 'qty': 2, 'price_vnd': 1000}],
                'customer': {'name': 'AI', 'email': 'AI3@mail.com'},
                'payment_method': 'cod'}
        resp, status, _ = service_order_push(
            self.env, ch.code, ch.api_key, body)
        self.assertEqual(status, 200, resp)
        self.assertTrue(resp['data'].get('duplicate'))
        report = self.env['channel.sync.job']._cron_process_jobs()
        self.assertEqual(report['processed'], 0)
        self.assertEqual(self.env['account.move'].search_count(
            [('company_id', '=', ch.company_id.id),
             ('move_type', '=', 'out_invoice')]), n_inv)
        self.assertEqual(self.env['account.payment'].search_count(
            [('company_id', '=', ch.company_id.id)]), n_pay)

    def test_over_threshold_without_approval_leaves_draft(self):
        ch = self._make_channel(auto_invoice=True, agent_approve_over=1000.0)
        self._make_product('AI-D')
        _push(self.env, ch, 'AI4', sku='AI-D', qty=5)
        order = self._order(ch, 'AI4')
        self.assertTrue(order.amount_total > 1000)
        self.assertEqual(order.state, 'draft')
        self.assertFalse(self._job(ch, 'confirm_order', 'AI4'))
        sug = self.env['channel.ai.suggestion'].search([
            ('channel_id', '=', ch.id), ('kind', '=', 'approval'),
            ('target_model', '=', 'sale.order'),
            ('target_res_id', '=', order.id)], limit=1)
        self.assertTrue(sug)
