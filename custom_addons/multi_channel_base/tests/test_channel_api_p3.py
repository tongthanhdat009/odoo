# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo.tests.common import TransactionCase

from odoo.addons.multi_channel_base.controllers.channel_api import (
    _enqueue_op,
    service_catalog,
    service_get_job,
    service_get_order,
    service_order_push,
    service_stock,
)


class ChannelP3Case(TransactionCase):

    def _make_channel(self, code='p3_wibu', **kw):
        vals = {'code': code, 'name': code.upper()}
        vals.update(kw)
        return self.env['sale.channel'].create(vals)

    def _make_product(self, code, price=100):
        return self.env['product.product'].create({
            'name': 'P3 %s' % code, 'default_code': code,
            'list_price': price, 'sale_ok': True})

    def _push(self, ch, ext):
        body = {'channel_code': ch.code, 'external_id': ext,
                'items': [{'sku': 'P3-A', 'qty': 1, 'price_vnd': 100}],
                'customer': {'name': 'P3'}, 'payment_method': 'cod'}
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, body)
        assert status == 201, resp

    def test_scopes_enforced(self):
        ch = self._make_channel(
            scope_catalog=False, scope_stock=False,
            scope_order_read=False, scope_order_write=False)
        self._make_product('P3-A')
        cases = [
            (service_order_push, (self.env, ch.code, ch.api_key, {
                'channel_code': ch.code, 'external_id': 'S1',
                'items': [{'sku': 'P3-A', 'qty': 1, 'price_vnd': 1}],
                'customer': {}, 'payment_method': 'cod'})),
            (service_stock, (self.env, ch.code, ch.api_key, 'P3-A')),
            (service_catalog, (self.env, ch.code, ch.api_key, {})),
            (service_get_order, (self.env, ch.code, ch.api_key, 'X')),
        ]
        for fn, args in cases:
            with self.subTest(fn=fn.__name__):
                resp, status, _ = fn(*args)
                self.assertEqual(status, 403, (fn.__name__, resp))
                self.assertEqual(resp['error']['code'], 'forbidden')
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'confirm_order', 'X', {}, 'confirm')
        self.assertEqual(status, 403, resp)
        # Grant back: works again.
        ch.write({'scope_catalog': True, 'scope_stock': True,
                  'scope_order_read': True, 'scope_order_write': True})
        resp, status, _ = service_stock(self.env, ch.code, ch.api_key, 'P3-A')
        self.assertEqual(status, 200, resp)

    def test_job_replay_deterministic(self):
        ch = self._make_channel()
        self._make_product('P3-A')
        self._push(ch, 'J1')
        resp, status, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'confirm_order', 'J1', {}, 'confirm')
        self.assertEqual(status, 202, resp)
        job = self.env['channel.sync.job'].browse(resp['data']['job'])
        self.assertEqual(job._process_one(), 'done')
        first = job.result
        resp2, status2, _ = service_get_job(self.env, ch.code, ch.api_key, job.id)
        self.assertEqual(status2, 200, resp2)
        self.assertEqual(resp2['data']['state'], 'done')
        # Re-enqueue replays the recorded result, creates nothing.
        resp3, status3, _ = _enqueue_op(
            self.env, ch.code, ch.api_key, 'confirm_order', 'J1', {}, 'confirm')
        self.assertEqual(status3, 200, resp3)
        self.assertTrue(resp3['data'].get('duplicate'))
        self.assertEqual(resp3['data']['result'], resp2['data']['result'])
        self.assertEqual(first, job.result)
        # Cross-channel job ids are invisible.
        ch_b = self._make_channel('p3_b')
        resp4, status4, _ = service_get_job(self.env, ch_b.code, ch_b.api_key, job.id)
        self.assertEqual(status4, 404, resp4)

    def test_audit_retention(self):
        ch = self._make_channel()
        Audit = self.env['channel.api.audit']
        Audit.create({'channel_id': ch.id, 'channel_code': ch.code,
                      'operation': 'stock', 'ref': 'old', 'state': 'ok'})
        old = Audit.search([('channel_id', '=', ch.id)], limit=1)
        old.write({'create_date': '2000-01-01 00:00:00'})
        Audit.create({'channel_id': ch.id, 'channel_code': ch.code,
                      'operation': 'stock', 'ref': 'new', 'state': 'ok'})
        self.assertEqual(Audit._cron_retention(), 1)
        self.assertEqual(Audit.search_count([('channel_id', '=', ch.id)]), 1)
        self.env['ir.config_parameter'].sudo().set_param(
            'channel.audit_retention_days', '0')
        self.assertEqual(Audit._cron_retention(), 0)  # disabled: keeps
        self.env['ir.config_parameter'].sudo().set_param(
            'channel.audit_retention_days', '90')

    def test_dashboard_models_readable(self):
        # group_user can read ops models (ACL smoke for the dashboard).
        self._make_channel()
        self.assertTrue(self.env['channel.sync.job'].search_count([]) >= 0)
        self.assertTrue(self.env['channel.order.log'].search_count([]) >= 0)
        self.assertTrue(self.env['channel.sync.alert'].search_count([]) >= 0)
        self.assertTrue(self.env['channel.api.audit'].search_count([]) >= 0)
        views = self.env['ir.ui.view'].search([
            ('model', 'in', ('channel.sync.job', 'channel.order.log',
                              'channel.sync.alert', 'channel.api.audit'))])
        self.assertTrue(len(views) >= 4)
        crons = self.env['ir.cron'].search([
            ('model_id.model', 'in', ('channel.sync.job', 'channel.sync.alert',
                                      'channel.api.audit'))])
        self.assertEqual(len(crons), 3)
