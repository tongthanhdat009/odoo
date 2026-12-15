from unittest.mock import patch

import requests

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests.common import HttpCase, TransactionCase, new_test_user, tagged


def snapshot(**values):
    return {
        'id': 1, 'external_id': 'PNR-1', 'ordered_at': '2026-01-01T08:00:00+07:00',
        'status': 'paid', 'gross': 1000000, 'discount': 50000, 'services': 150000,
        'paid': 1100000, 'refunded': 0, 'payment_method': 'internal', 'transaction_id': 'TX-1',
        **values,
    }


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
        with patch('odoo.addons.multi_channel_base.models.shop_report.requests.get') as get:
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
        with patch('odoo.addons.multi_channel_base.models.shop_report.requests.get', side_effect=requests.Timeout):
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


@tagged('post_install', '-at_install')
class TestRevenueBrowser(HttpCase):
    def test_revenue_dashboard(self):
        company = self.env['res.company'].create({'name': 'Shop Browser', 'currency_id': self.env.ref('base.VND').id})
        self.env.ref('base.user_admin').company_ids = [Command.link(company.id)]
        channel = self.env['sale.channel'].create({
            'name': 'QA Revenue', 'code': 'revenue_test', 'company_id': company.id,
        })
        self.env['channel.shop.order']._import_page(channel, {'items': [snapshot()], 'has_more': False})
        self.browser_js('/odoo/shop-revenue', """
            const scope = document.querySelector('.mc-revenue');
            if (scope.scrollWidth > scope.clientWidth + 1) throw Error('Dashboard overflow');
            const shop = Array.from(scope.querySelectorAll('article')).find(el => el.innerText.includes('QA Revenue'));
            if (!shop || !shop.innerText.includes('1.100.000')) throw Error('Shop totals missing');
            shop.querySelector('.mc-issue').click();
            const observer = new MutationObserver(() => {
                if (document.querySelector('.o_list_view')?.innerText.includes('PNR-1')) {
                    observer.disconnect();
                    console.log('test successful');
                }
            });
            observer.observe(document.body, {childList: true, subtree: true});
        """, ready="!!document.querySelector('.mc-revenue button.mc-details')", login='admin')
