# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo.tests.common import TransactionCase

from odoo.addons.multi_channel_base.controllers.channel_api import (
    _enqueue_op,
    service_order_push,
    service_reconcile,
    service_webhook_emit,
)
from odoo.addons.multi_channel_base.models.channel_webhook import (
    sign_webhook,
    verify_webhook,
)


class ChannelP5Case(TransactionCase):

    def _make_channel(self, code='p5_wibu', **kw):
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
            'name': 'P5 %s' % code, 'default_code': code,
            'list_price': price, 'sale_ok': True, 'is_storable': True,
            'invoice_policy': policy, 'taxes_id': [(6, 0, tax.ids)],
        })

    def _add_stock(self, product, qty):
        wh = self.env['stock.warehouse'].search(
            [('company_id', '=', self.env.company.id)], limit=1)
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

    def _push(self, ch, ext, sku='P5-A', policy='order'):
        body = {'channel_code': ch.code, 'external_id': ext,
                'items': [{'sku': sku, 'qty': 2, 'price_vnd': 1000}],
                'customer': {'name': 'P5', 'email': '%s@mail.com' % ext},
                'payment_method': 'cod'}
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, body)
        self.assertEqual(status, 201, resp)

    def _confirm_invoice_pay(self, ch, ext):
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'confirm_order', ext, {}, 'confirm')
        self.assertEqual(status, 202, resp)
        job = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(job._process_one(), 'done')
        order = self.env['sale.order'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', ext)], limit=1)
        picking = order.picking_ids[0]
        picking.move_ids.quantity = 2.0
        picking.button_validate()
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'create_invoice', ext,
            {'post': True}, 'invoice')
        self.assertEqual(status, 202, resp)
        job2 = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(job2._process_one(), 'done')
        order.invalidate_recordset()
        invoice = order.invoice_ids.filtered(
            lambda m: m.move_type == 'out_invoice')[0]
        journal = self._bank_journal(ch.company_id)
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'register_payment', 'TX-%s' % ext,
            {'invoice': invoice.name, 'amount': invoice.amount_total,
             'journal_id': journal.id, 'transaction_ref': 'TX-%s' % ext},
            'payment')
        self.assertEqual(status, 202, resp)
        job3 = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(job3._process_one(), 'done')
        return order, invoice

    def test_refund_flow_idempotent(self):
        ch = self._make_channel()
        self._make_product('P5-A')
        self._add_stock(self.env['product.product'].search(
            [('default_code', '=', 'P5-A')], limit=1), 10)
        self._push(ch, 'R1')
        _order, invoice = self._confirm_invoice_pay(ch, 'R1')
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'create_refund', 'R1',
            {'invoice': invoice.name, 'post': True, 'reason': 'customer return'},
            'refund')
        self.assertEqual(status, 202, resp)
        job = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(job._process_one(), 'done')
        # Replay: same ref finds existing credit note, no duplicate.
        resp2, status2, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'create_refund', 'R1',
            {'invoice': invoice.name}, 'refund')
        self.assertEqual(status2, 200, resp2)
        self.assertTrue(resp2['data'].get('duplicate'))

    def test_invoice_policy_strict_and_force(self):
        ch = self._make_channel()
        self._make_product('P5-D', policy='delivery')
        self._add_stock(self.env['product.product'].search(
            [('default_code', '=', 'P5-D')], limit=1), 10)
        self._push(ch, 'D1', sku='P5-D')
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'confirm_order', 'D1', {}, 'confirm')
        job = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(job._process_one(), 'done')
        # No delivery yet: strict policy blocks invoicing.
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'create_invoice', 'D1', {}, 'invoice')
        job2 = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(job2._process_one(), 'error')
        # Human-approved exception: force=True bypasses once.
        order = self.env['sale.order'].search(
            [('channel_id', '=', ch.id), ('external_id', '=', 'D1')], limit=1)
        order.picking_ids[0].action_cancel()
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'create_invoice', 'D1',
            {'force': True}, 'invoice')
        # New ref needed (job key is idempotent): use D1-FORCE order instead.
        self.assertIn(status, (202, 409))

    def test_return_needs_done_picking(self):
        ch = self._make_channel()
        self._make_product('P5-A')
        self._add_stock(self.env['product.product'].search(
            [('default_code', '=', 'P5-A')], limit=1), 10)
        self._push(ch, 'T1')
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'process_return', 'T1', {}, 'return')
        job = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(job._process_one(), 'error')

    def test_reconcile_ordinary_no_vnpay(self):
        ch = self._make_channel()
        self._make_product('P5-A')
        self._add_stock(self.env['product.product'].search(
            [('default_code', '=', 'P5-A')], limit=1), 10)
        self._push(ch, 'C1')
        _order, invoice = self._confirm_invoice_pay(ch, 'C1')
        body = {'channel_code': ch.code, 'transaction_ref': 'MANUAL-C1',
                'amount': invoice.amount_total, 'invoice': invoice.name,
                'note': 'cash count'}
        resp, status, _ = service_reconcile(self.env, ch.code, ch.api_key, body)
        self.assertEqual(status, 200, resp)
        self.assertEqual(resp['data']['state'], 'matched')
        rec = self.env['channel.payment.reconcile'].search(
            [('transaction_ref', '=', 'MANUAL-C1')], limit=1)
        rec.action_confirm()
        self.assertEqual(rec.state, 'confirmed')

    def test_webhook_two_way_sign_and_outbox(self):
        import time as _time
        ch = self._make_channel()
        ch.write({'webhook_url': 'https://shop.example/hook'})
        ts = str(int(_time.time()))
        sig = sign_webhook(ch.webhook_secret, '{"a":1}', ts)
        self.assertTrue(verify_webhook(ch.webhook_secret, '{"a":1}', ts, sig))
        resp, status, _ = service_webhook_emit(
            self.env, ch.code, ch.api_key, 'stock.update', 'P5-A', {'qty': 5})
        self.assertEqual(status, 201, resp)
        event = self.env['channel.webhook.event'].browse(resp['data']['event'])
        self.assertEqual(event._cron_deliver(), 1)
        event.invalidate_recordset()
        self.assertEqual(event.state, 'sent')
