from base64 import b64decode
from datetime import timedelta, timezone
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

import requests

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import HttpCase, TransactionCase, new_test_user, tagged


def snapshot(**values):
    return {
        'id': 1, 'external_id': 'PNR-1', 'ordered_at': '2026-01-01T08:00:00+07:00',
        'status': 'paid', 'gross': 1000000, 'discount': 50000, 'services': 150000,
        'paid': 1100000, 'refunded': 0, 'payment_method': 'internal', 'transaction_id': 'TX-1',
        **values,
    }


def create_admin_channel(env, code, name):
    company = env['res.company'].create({'name': name + ' Company', 'currency_id': env.ref('base.VND').id})
    env.ref('base.user_admin').company_ids = [Command.link(company.id)]
    return env['sale.channel'].create({'name': name, 'code': code, 'company_id': company.id})


class TestShopReport(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({'name': 'Report QA', 'currency_id': cls.env.ref('base.VND').id})
        cls.channel = cls.env['sale.channel'].create({
            'name': 'Shop QA', 'code': 'shop_qa', 'company_id': cls.company.id,
        })
        cls.orders = cls.env['channel.shop.order']
        cls.url = 'https://shop.example.org/api/internal/odoo/snapshots'
        cls.env['ir.config_parameter'].set_param('channel.report_url.shop_qa', cls.url)

    def sync(self, *items, more=False):
        with patch('odoo.addons.multi_channel_base.models.channel_hub.requests.get') as get:
            get.return_value.status_code = 200
            get.return_value.json.return_value = {'items': list(items), 'has_more': more}
            self.channel._sync_report_page()
            self.assertEqual(get.call_args.args[0], self.url)
            self.assertEqual(get.call_args.kwargs['headers']['X-Channel-Key'], self.channel.api_key)
            self.assertFalse(get.call_args.kwargs['allow_redirects'])

    def test_replay_partial_full_and_no_financial_writes(self):
        before = [self.env[model].search_count([]) for model in ('sale.order', 'account.move', 'account.payment')]
        self.sync(snapshot())
        self.sync(snapshot())
        self.sync(snapshot(status='partial_refund', refunded=250000))
        order = self.orders.search([('channel_id', '=', self.channel.id)])
        self.assertEqual(len(order), 1)
        self.assertEqual(order.net, 850000)
        self.assertEqual(order.ordered_at.hour, 1)
        self.assertEqual(order.match_state, 'missing')
        self.sync(snapshot(status='refunded', refunded=1100000))
        self.assertEqual(order.net, 0)
        self.assertEqual(order.status, 'refunded')
        self.assertEqual(before, [self.env[model].search_count([]) for model in ('sale.order', 'account.move', 'account.payment')])

    def test_revisit_old_orders_and_surface_differences(self):
        self.sync(snapshot(status='pending', paid=0, transaction_id=''), more=True)
        self.assertEqual(self.channel.report_cursor, 1)
        self.sync(snapshot(id=2, external_id='B', status='cancelled', paid=0, transaction_id=''))
        self.assertEqual(self.channel.report_cursor, 0)
        self.sync(snapshot(paid=1000000))
        order = self.orders.search([('channel_id', '=', self.channel.id), ('external_id', '=', 'PNR-1')])
        self.assertEqual(order.match_state, 'mismatch')
        self.assertEqual(order.net, 1000000)
        self.assertEqual(self.orders.search_count([('channel_id', '=', self.channel.id)]), 2)

    def test_invalid_page_rolls_back_and_recovers(self):
        for invalid in [snapshot(id=2, external_id='B', refunded=-1), snapshot(id=1),
                        snapshot(id=2, external_id='C', paid=True)]:
            self.sync(snapshot(), invalid, more=True)
            self.assertTrue(self.channel.report_error)
            self.assertEqual(self.channel.report_cursor, 0)
            self.assertFalse(self.orders.search([('channel_id', '=', self.channel.id)]))
        with patch('odoo.addons.multi_channel_base.models.channel_hub.requests.get', side_effect=requests.Timeout):
            self.channel._sync_report_page()
        self.assertTrue(self.channel.report_error)
        self.sync(snapshot())
        self.assertFalse(self.channel.report_error)
        self.assertTrue(self.channel.report_last_success)

    def test_overrefund_is_flagged_without_losing_other_orders(self):
        self.sync(snapshot(status='refunded', refunded=1200000), snapshot(id=2, external_id='B'))
        rows = self.orders.search([('channel_id', '=', self.channel.id)])
        self.assertEqual(len(rows), 2)
        refund = rows.filtered(lambda row: row.source_id == 1)
        self.assertEqual((refund.net, refund.match_state), (-100000, 'mismatch'))
        self.assertFalse(self.channel.report_error)

    def test_deposit_counts_as_received_until_settled(self):
        self.sync(snapshot(status='pending', paid=250000))
        orders = self.orders.with_context(allowed_company_ids=[self.company.id])
        shop = orders.dashboard()['shops'][0]
        self.assertEqual((shop['deposit'], shop['mismatch'], shop['net']), (1, 0, 250000))
        self.sync(snapshot())
        shop = orders.dashboard()['shops'][0]
        self.assertEqual((shop['count'], shop['deposit'], shop['net']), (1, 0, 1100000))

    def test_duplicate_reference_across_pages_and_correction(self):
        self.sync(snapshot(), more=True)
        self.sync(snapshot(id=2, external_id='B'))
        rows = self.orders.search([('channel_id', '=', self.channel.id)], order='source_id')
        self.assertEqual(rows.mapped('transaction_state'), ['duplicate', 'duplicate'])
        self.sync(snapshot(id=2, external_id='B', transaction_id=''))
        self.assertEqual(rows.mapped('transaction_state'), ['missing', 'no_ref'])
        self.sync(snapshot(id=2, external_id='B', transaction_id='', status='cancelled', paid=0))
        self.assertEqual(rows[1].transaction_state, 'na')

    def test_original_receipt_reference_is_channel_scoped_and_independent_of_credits(self):
        other = self.env['sale.channel'].create({
            'name': 'Other shop', 'code': 'other_shop_qa', 'company_id': self.company.id,
        })
        reports = self.env['channel.payment.reconcile']
        values = {'transaction_ref': 'TX-1', 'amount': 1100000, 'currency_id': self.company.currency_id.id}
        reports.create(dict(values, channel_id=other.id))
        item = snapshot(status='partial_refund', refunded=250000)
        self.sync(item)
        row = self.orders.search([('channel_id', '=', self.channel.id)])
        self.assertEqual(row.transaction_state, 'missing')
        report = reports.create(dict(values, channel_id=self.channel.id))
        self.sync(item)
        self.assertEqual((row.transaction_state, row.match_state, row.net), ('pending', 'missing', 850000))
        self.assertEqual(reports.search(row.action_open_reconciliation()['domain']), report)
        report.amount = 850000
        self.sync(item)
        self.assertEqual(row.transaction_state, 'mismatch')
        self.assertEqual((report.amount, report.state), (850000, 'pending'))

    def test_comparison_trend_methods_and_product_counts(self):
        product = self.env['product.product'].create({
            'name': 'QA service', 'default_code': 'QA-REPORT', 'type': 'service', 'company_id': False,
        })
        line = {'sku': product.default_code, 'price_vnd': 550000}
        self.env['sale.order']._channel_create_order(
            self.channel, 'PNR-1', [line, line], {'name': 'QA customer'}, 'internal',
        )
        now = fields.Datetime.now().replace(tzinfo=timezone.utc)
        recent = (now - timedelta(days=1)).isoformat()
        previous = (now - timedelta(days=8)).isoformat()
        self.sync(
            snapshot(ordered_at=recent, status='partial_refund', refunded=250000),
            snapshot(id=2, external_id='B', ordered_at=recent, payment_method='cod',
                     status='cancelled', paid=0, transaction_id=''),
            snapshot(id=3, external_id='C', ordered_at=previous, transaction_id='TX-3'),
        )
        data = self.orders.with_context(allowed_company_ids=[self.company.id]).dashboard(7)
        shop = data['shops'][0]
        self.assertEqual((shop['count'], shop['cancelled'], shop['refund_count'], shop['partial_refund']), (2, 1, 1, 1))
        self.assertEqual((shop['net'], shop['previous_net']), (850000, 1100000))
        self.assertEqual(shop['transactions']['missing'], 1)
        self.assertEqual({r['method']: r['net'] for r in shop['methods']}, {'internal': 850000, 'cod': 0})
        self.assertEqual(shop['products'], [{'name': product.display_name, 'count': 1}])
        self.assertEqual([(point['count'], point['net']) for point in data['trend']], [(2, 850000)])
        self.assertEqual(self.orders.search_count(data['domain']), 2)

    def test_revenue_exports_follow_scope_and_escape_sheet_formulas(self):
        self.sync(snapshot(payment_method='=1+1'))
        outside = create_admin_channel(self.env, 'outside_export', 'Outside Export')
        self.orders._import_page(outside, {'items': [snapshot(payment_method='outside-only')], 'has_more': False})
        admin = self.env.ref('base.user_admin')
        admin.company_ids = [Command.link(self.company.id)]
        orders = self.orders.with_user(admin).with_context(allowed_company_ids=self.company.ids)
        with ZipFile(BytesIO(b64decode(orders.export_xlsx()))) as workbook:
            strings = workbook.read('xl/sharedStrings.xml')
            self.assertIn(b'Shop QA', strings)
            self.assertNotIn(b'Outside Export', strings)
            self.assertNotIn(b'outside-only', strings)
            self.assertIn(b'1100000', workbook.read('xl/worksheets/sheet1.xml'))
            self.assertIn(b'=1+1', strings)
            for name in workbook.namelist():
                if name.startswith('xl/worksheets/'):
                    self.assertNotIn(b'<f>', workbook.read(name))
        html, _ = orders.env['ir.actions.report']._render_qweb_html(
            'multi_channel_base.shop_revenue_pdf', [], data={'days': 0},
        )
        self.assertIn(b'Shop QA', html)
        self.assertNotIn(b'Outside Export', html)
        self.assertNotIn(b'outside-only', html)
        self.assertIn(b'1.100.000', html)
        with self.assertRaises(ValidationError):
            orders.export_xlsx(-1)

    def test_channel_manager_can_save_without_access_to_keys(self):
        manager = new_test_user(self.env, login='channel_manager', groups='sales_team.group_sale_manager')
        channel = self.env['sale.channel'].with_user(manager).create({'code': 'extra_shop', 'name': 'Extra shop'})
        channel.write({'code': 'renamed_shop'})
        self.assertEqual(channel.code, 'renamed_shop')
        with self.assertRaises(AccessError):
            channel.read(['api_key'])

    def test_report_access_respects_company_and_role(self):
        self.sync(snapshot())
        user = new_test_user(self.env, login='revenue_manager', groups='sales_team.group_sale_manager')
        other = self.orders.with_user(user)
        self.assertFalse(other.search([('channel_id', '=', self.channel.id)]))
        self.assertNotIn(self.channel.id, [row['id'] for row in other.dashboard(0)['shops']])
        user.company_ids = [Command.link(self.company.id)]
        data = other.with_context(allowed_company_ids=[self.company.id]).dashboard(0)
        self.assertEqual(data['shops'][0]['net'], 1100000)
        self.assertEqual(data['shops'][0]['missing'], 1)
        with self.assertRaises(AccessError):
            self.orders.with_user(self.env.ref('base.public_user')).dashboard(0)
        with self.assertRaises(AccessError):
            self.orders.with_user(self.env.ref('base.public_user')).export_xlsx()
        with self.assertRaises(AccessError):
            self.env['report.multi_channel_base.shop_revenue_pdf'].with_user(
                self.env.ref('base.public_user'),
            )._get_report_values([])


@tagged('post_install', '-at_install')
class TestRevenueBrowser(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.first = create_admin_channel(cls.env, 'revenue_test', 'QA Revenue')
        cls.first.scope_stock = False
        cls.second = create_admin_channel(cls.env, 'revenue_refund', 'QA Refund')
        outside = create_admin_channel(cls.env, 'revenue_outside', 'Outside Revenue')
        for channel, item in (
            (cls.first, snapshot()),
            (cls.second, snapshot(external_id='PNR-2', status='partial_refund', refunded=250000)),
            (outside, snapshot(external_id='PNR-OUT')),
        ):
            cls.env['channel.shop.order']._import_page(channel, {'items': [item], 'has_more': False})

    def test_revenue_dashboard(self):
        self.browser_js('/odoo/shop-revenue', """
            const scope = document.querySelector('.mc-revenue');
            if (document.querySelector('.o_main_navbar').innerText.includes('Kho hàng')) {
                throw Error('Unexpected inventory menu for a service company');
            }
            if (scope.scrollWidth > scope.clientWidth + 1) throw Error('Dashboard overflow');
            if (scope.innerText.includes('QA Refund') || scope.innerText.includes('Outside Revenue')) {
                throw Error('Unselected company on revenue dashboard');
            }
            const total = scope.querySelector('.mc-summary strong').innerText;
            if (!total.includes('1.100.000')) throw Error('Wrong revenue total: ' + total);
            if (!scope.innerText.includes('QA Revenue')) throw Error('Shop name missing');
            scope.querySelector('article .mc-issue').click();
            const observer = new MutationObserver(() => {
                const rows = document.querySelectorAll('.o_list_view .o_data_row');
                if (!rows.length) return;
                observer.disconnect();
                if (rows.length !== 1 || !rows[0].innerText.includes('PNR-1')) {
                    throw Error('Wrong order in shop details');
                }
                console.log('test successful');
            });
            observer.observe(document.body, {childList: true, subtree: true});
        """, ready="!!document.querySelector('.mc-revenue button.mc-details')", login='admin',
            cookies={'cids': str(self.first.company_id.id)})

    def test_revenue_two_selected_companies(self):
        self.browser_js('/odoo/shop-revenue', """
            const scope = document.querySelector('.mc-revenue');
            if (!document.querySelector('.o_main_navbar').innerText.includes('Kho hàng')) {
                throw Error('Missing inventory menu for selected companies');
            }
            const shops = [...scope.querySelectorAll('article')];
            if (!shops.some(shop => shop.innerText.includes('QA Revenue') && shop.innerText.includes('1.100.000'))
                || !shops.some(shop => shop.innerText.includes('QA Refund') && shop.innerText.includes('850.000'))
                || scope.innerText.includes('Outside Revenue')) {
                throw Error('Incorrect shops or amounts for selected companies');
            }
            const total = scope.querySelector('.mc-summary strong').innerText;
            if (!total.includes('1.950.000')) throw Error('Wrong combined revenue: ' + total);
            scope.querySelector('.mc-details').click();
            const observer = new MutationObserver(() => {
                const rows = [...document.querySelectorAll('.o_list_view .o_data_row')];
                if (!rows.length) return;
                observer.disconnect();
                if (rows.length !== 2 || !rows.some(row => row.innerText.includes('PNR-1'))
                    || !rows.some(row => row.innerText.includes('PNR-2'))) {
                    throw Error('Wrong orders in combined revenue details');
                }
                console.log('test successful');
            });
            observer.observe(document.body, {childList: true, subtree: true});
        """, ready="!!document.querySelector('.mc-revenue button.mc-details')", login='admin',
            cookies={'cids': f'{self.first.company_id.id}-{self.second.company_id.id}'})
