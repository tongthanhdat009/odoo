# Part of Odoo. See LICENSE file for full copyright and licensing details.

import base64

from odoo.tests.common import TransactionCase

from odoo.addons.multi_channel_base.controllers.channel_api import (
    service_catalog,
    service_product,
    service_stock,
)
from odoo.addons.multi_channel_base.models.channel_webhook import (
    sign_webhook,
    verify_shop_webhook,
    verify_webhook,
)


class ChannelP1Case(TransactionCase):

    def _make_channel(self, code='p_wibu', **kw):
        vals = {'code': code, 'name': code.upper()}
        vals.update(kw)
        return self.env['sale.channel'].create(vals)

    def _make_product(self, code, price=100, **kw):
        vals = {'name': 'P1 %s' % code, 'default_code': code,
                'list_price': price, 'sale_ok': True, 'is_storable': True}
        vals.update(kw)
        return self.env['product.product'].create(vals)

    def _map(self, ch, prod, sku):
        return self.env['channel.product.map'].create({
            'channel_id': ch.id, 'product_id': prod.id, 'external_sku': sku})

    # --- catalog ---

    def test_catalog_basic_and_paging(self):
        ch = self._make_channel()
        for i in range(5):
            self._make_product('PG-%d' % i, price=10 + i)
        resp, status, _ = service_catalog(
            self.env, ch.code, ch.api_key, {'limit': '2'})
        self.assertEqual(status, 200, resp)
        items = resp['data']['items']
        self.assertEqual(len(items), 2)
        self.assertTrue(resp['data']['page']['has_more'])
        ids = [it['product_id'] for it in items]
        self.assertEqual(ids, sorted(ids))  # stable order
        resp2, _, _ = service_catalog(
            self.env, ch.code, ch.api_key,
            {'limit': '10', 'after_id': str(ids[-1])})
        ids2 = [it['product_id'] for it in resp2['data']['items']]
        self.assertTrue(all(i > ids[-1] for i in ids2))
        self.assertFalse(resp2['data']['page']['has_more'])
        first = items[0]
        for key in ('sku', 'default_code', 'name', 'price', 'currency',
                    'uom', 'active', 'qty', 'write_date', 'product_id'):
            self.assertIn(key, first, key)
        self.assertTrue(first['write_date'].endswith('Z'))  # UTC ISO

    def test_catalog_incremental_and_archive(self):
        ch = self._make_channel()
        old = self._make_product('OLD-1')
        resp, _, _ = service_catalog(self.env, ch.code, ch.api_key, {'limit': '50'})
        cursor_since = resp['data']['page']['next_since']
        cursor_id = resp['data']['page']['next_since_id']
        new = self._make_product('NEW-1')
        assert new.default_code == 'NEW-1'
        resp2, _, _ = service_catalog(
            self.env, ch.code, ch.api_key,
            {'limit': '50', 'since': cursor_since, 'since_id': str(cursor_id)})
        codes = [it['default_code'] for it in resp2['data']['items']]
        self.assertIn('NEW-1', codes)
        self.assertNotIn('OLD-1', codes)  # already synced, no repeat
        old.active = False
        resp3, _, _ = service_catalog(self.env, ch.code, ch.api_key, {'limit': '50'})
        self.assertNotIn('OLD-1', [it['default_code'] for it in resp3['data']['items']])
        resp4, _, _ = service_catalog(
            self.env, ch.code, ch.api_key, {'limit': '50', 'include_archived': '1'})
        archived = [it for it in resp4['data']['items'] if it['default_code'] == 'OLD-1']
        self.assertEqual(len(archived), 1)
        self.assertFalse(archived[0]['active'])  # shop can delist

    def test_catalog_bad_params(self):
        ch = self._make_channel()
        for params, code in [({'limit': '0'}, 400), ({'limit': '999'}, 400),
                             ({'limit': 'x'}, 400), ({'since': 'not-a-date'}, 400),
                             ({'after_id': '-1'}, 400)]:
            resp, status, _ = service_catalog(self.env, ch.code, ch.api_key, params)
            self.assertEqual(status, code, (params, resp))

    def test_catalog_price_currency_and_external_sku(self):
        ch = self._make_channel()
        prod = self._make_product('PR-1', price=12345)
        self._map(ch, prod, 'EXT-1')
        resp, _, _ = service_product(self.env, ch.code, ch.api_key, 'EXT-1')
        self.assertEqual(resp['data']['sku'], 'EXT-1')  # mapped external SKU
        self.assertEqual(resp['data']['price'], 12345)
        self.assertEqual(resp['data']['currency'], ch.company_id.currency_id.name)
        self._make_product('PR-2', price=7)
        resp2, _, _ = service_product(self.env, ch.code, ch.api_key, 'PR-2')
        self.assertEqual(resp2['data']['sku'], 'PR-2')  # fallback default_code
        resp3, status, _ = service_product(self.env, ch.code, ch.api_key, 'NOPE')
        self.assertEqual(status, 404, resp3)

    def test_catalog_variants_and_cross_channel_collision(self):
        ch_a = self._make_channel('p_a')
        ch_b = self._make_channel('p_b')
        size = self.env['product.attribute'].create({'name': 'Size T'})
        v_s = self.env['product.attribute.value'].create(
            {'name': 'S', 'attribute_id': size.id})
        v_m = self.env['product.attribute.value'].create(
            {'name': 'M', 'attribute_id': size.id})
        tmpl = self.env['product.template'].create({
            'name': 'Tee', 'sale_ok': True,
            'attribute_line_ids': [(0, 0, {'attribute_id': size.id,
                                           'value_ids': [(6, 0, [v_s.id, v_m.id])]})],
        })
        variants = tmpl.product_variant_ids
        self.assertEqual(len(variants), 2)
        variants[0].default_code = 'TEE-S'
        variants[1].default_code = 'TEE-M'
        prod_other = self._make_product('OTHER')
        self._map(ch_a, variants[0], 'DUPE')
        self._map(ch_b, prod_other, 'DUPE')
        resp_a, _, _ = service_catalog(self.env, ch_a.code, ch_a.api_key, {'limit': '50'})
        dupe_a = [it for it in resp_a['data']['items'] if it['sku'] == 'DUPE']
        self.assertEqual(len(dupe_a), 1)
        self.assertEqual(dupe_a[0]['product_id'], variants[0].id)
        resp_b, _, _ = service_product(self.env, ch_b.code, ch_b.api_key, 'DUPE')
        self.assertEqual(resp_b['data']['product_id'], prod_other.id)

    def test_stock_company_scoped(self):
        ch = self._make_channel()
        prod = self._make_product('ST-1')
        loc = self.env.ref('stock.stock_location_stock')
        self.env['stock.quant']._update_available_quantity(prod, loc, 7.0)
        resp, status, _ = service_stock(self.env, ch.code, ch.api_key, 'ST-1')
        self.assertEqual(status, 200, resp)
        self.assertEqual(resp['data']['qty'], 7.0)
        comp_b = self.env['res.company'].create({'name': 'StockB'})
        ch_b = self._make_channel('p_stockb')
        ch_b.company_id = comp_b
        resp_b, _, _ = service_stock(self.env, ch_b.code, ch_b.api_key, 'ST-1')
        self.assertEqual(resp_b['data']['qty'], 0.0)  # other company sees nothing

    def test_stock_mapped_sku_ok_unknown_sku_404(self):
        ch = self._make_channel()
        prod = self._make_product('STX-1')
        self._map(ch, prod, 'EXT-STX')
        loc = self.env.ref('stock.stock_location_stock')
        self.env['stock.quant']._update_available_quantity(prod, loc, 5.0)
        resp, status, _ = service_stock(self.env, ch.code, ch.api_key, 'EXT-STX')
        self.assertEqual(status, 200, resp)
        self.assertEqual(resp['data'], {'sku': 'EXT-STX', 'qty': 5.0})
        resp, status, _ = service_stock(self.env, ch.code, ch.api_key, 'NOPE-STX')
        self.assertEqual(status, 404, resp)
        self.assertEqual(resp['error']['code'], 'unknown_sku')
        self.assertFalse(resp['success'])

    # --- CSV import ---

    def _import_wizard(self, ch, rows):
        import csv as _csv
        import io as _io
        buf = _io.StringIO()
        w = _csv.writer(buf)
        w.writerow(['external_sku', 'default_code'])
        w.writerows(rows)
        wiz = self.env['channel.map.import'].create({
            'channel_id': ch.id,
            'csv_file': base64.b64encode(buf.getvalue().encode()),
            'filename': 'map.csv',
        })
        wiz.action_preview()
        return wiz

    def test_csv_import_preview_and_confirm(self):
        ch = self._make_channel()
        self._make_product('CSV-A')
        self._make_product('CSV-B')
        wiz = self._import_wizard(ch, [
            ('SKU-A', 'CSV-A'),          # ok
            ('SKU-A', 'CSV-B'),          # dup in file
            ('SKU-X', 'MISSING'),        # unknown product
            ('', 'CSV-A'),               # empty
        ])
        by_row = {ln.row_no: ln for ln in wiz.line_ids}
        self.assertEqual(by_row[2].status, 'ok')
        self.assertEqual(by_row[3].status, 'error')
        self.assertEqual(by_row[4].status, 'error')
        self.assertEqual(by_row[5].status, 'error')
        wiz.action_confirm()
        self.assertTrue(self.env['channel.product.map'].search([
            ('channel_id', '=', ch.id), ('external_sku', '=', 'SKU-A')], limit=1))
        # Re-import same file: valid row becomes skipped, nothing duplicated.
        wiz2 = self._import_wizard(ch, [('SKU-A', 'CSV-A')])
        self.assertEqual(wiz2.line_ids.status, 'skipped')
        n_before = self.env['channel.product.map'].search_count(
            [('channel_id', '=', ch.id)])
        wiz2.action_confirm()
        n_after = self.env['channel.product.map'].search_count(
            [('channel_id', '=', ch.id)])
        self.assertEqual(n_before, n_after)

    def test_csv_import_ambiguous_and_bad_header(self):
        ch = self._make_channel()
        self._make_product('AMB', price=1)
        self._make_product('AMB', price=2)  # same default_code twice
        wiz = self._import_wizard(ch, [('SKU-AMB', 'AMB')])
        self.assertEqual(wiz.line_ids.status, 'error')
        self.assertIn('Ambiguous', wiz.line_ids.message)
        wiz.action_confirm()  # creates nothing
        self.assertEqual(
            self.env['channel.product.map'].search_count([('channel_id', '=', ch.id)]), 0)
        bad = self.env['channel.map.import'].create({
            'channel_id': ch.id,
            'csv_file': base64.b64encode(b'a,b\n1,2\n'),
            'filename': 'bad.csv',
        })
        from odoo.exceptions import UserError as _UE
        with self.assertRaises(_UE):
            bad.action_preview()

    # --- cron alerts ---

    def test_cron_missing_map_no_duplicates(self):
        ch = self._make_channel()
        self._make_product('HAS-1')
        from odoo.addons.multi_channel_base.controllers.channel_api import (
            service_order_push,
        )
        body = {'channel_code': ch.code, 'external_id': 'AL1',
                'items': [{'sku': 'ZZ9', 'qty': 1, 'price_vnd': 1}],
                'customer': {'name': 'Z'}, 'payment_method': 'cod'}
        resp, status, _ = service_order_push(self.env, ch.code, ch.api_key, body)
        self.assertEqual(status, 422, resp)
        Alert = self.env['channel.sync.alert']
        self.assertEqual(Alert._cron_missing_map_alerts(), 1)
        self.assertEqual(Alert._cron_missing_map_alerts(), 0)  # rerun: no dup
        self.assertEqual(Alert.search_count([('channel_id', '=', ch.id)]), 1)
        self._make_product('ZZ9')  # resolved now: no new alert
        self.assertEqual(Alert._cron_missing_map_alerts(), 0)
        self.assertEqual(Alert.search_count([('channel_id', '=', ch.id)]), 1)

    # --- webhook HMAC ---

    def test_webhook_sign_verify(self):
        secret = 's3cret'
        body = b'{"sku":"X","qty":3}'
        ts = '1700000000'
        sig = sign_webhook(secret, body, ts)
        self.assertTrue(verify_webhook(secret, body, ts, sig, now=1700000100))
        self.assertFalse(verify_webhook('other', body, ts, sig, now=1700000100))
        self.assertFalse(verify_webhook(secret, b'{"sku":"Y","qty":3}', ts, sig,
                                        now=1700000100))  # tampered
        self.assertFalse(verify_webhook(secret, body, ts, sig, now=1700000000 + 10000))  # expired
        self.assertFalse(verify_webhook(secret, body, 'not-a-ts', sig))
        ch = self._make_channel()
        self.assertTrue(ch.webhook_secret)
        old = ch.webhook_secret
        ch.action_regenerate_webhook_secret()
        self.assertNotEqual(old, ch.webhook_secret)

    def test_shop_webhook_compat(self):
        import hashlib
        import hmac
        secret = 's3cret'
        body = b'{"sku":"X","qty":3}'
        raw = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        self.assertTrue(verify_shop_webhook(secret, body, raw))
        self.assertFalse(verify_shop_webhook(secret, b'other', raw))
        self.assertFalse(verify_shop_webhook('other', body, raw))
        ts = '1700000000'
        sig = sign_webhook(secret, body, ts)
        self.assertTrue(verify_shop_webhook(secret, body, sig, timestamp=ts,
                                            now=1700000100))
        self.assertFalse(verify_shop_webhook(secret, body, sig, timestamp=ts,
                                             now=1700000000 + 10000))
