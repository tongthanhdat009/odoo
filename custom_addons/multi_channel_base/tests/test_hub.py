from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import HttpCase, TransactionCase, new_test_user, tagged

from .test_shop_report import create_admin_channel, snapshot


class TestChannelHub(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({
            'name': 'QA - Hub', 'currency_id': cls.env.ref('base.VND').id,
        })
        cls.env.ref('base.user_admin').company_ids = [Command.link(cls.company.id)]
        cls.channel = cls.env['sale.channel'].with_context(allowed_company_ids=cls.company.ids).create({
            'code': 'hub_qa', 'name': 'Kênh thử', 'company_id': cls.company.id,
        })
        cls.params = cls.env['ir.config_parameter']
        cls.url = 'https://qa.example.org/api/internal/odoo/snapshots'
        cls.params.set_param('channel.report_url.hub_qa', cls.url)

    def overview(self):
        return next(row for row in self.channel.hub_overview()['channels'] if row['id'] == self.channel.id)

    def test_own_company_and_access(self):
        viewer = new_test_user(self.env, login='hub_staff', groups='sales_team.group_sale_salesman')
        manager = new_test_user(self.env, login='hub_manager', groups='sales_team.group_sale_manager')
        for user in (viewer, self.env.ref('base.public_user')):
            with self.assertRaises(AccessError):
                self.env['sale.channel'].with_user(user).hub_overview()
        channels = self.env['sale.channel'].with_user(manager)
        self.assertNotIn(self.channel.id, [row['id'] for row in channels.hub_overview()['channels']])
        with self.assertRaises(AccessError):
            channels.browse(self.channel.id).action_hub_probe()
        with self.assertRaises(AccessError):
            channels.browse(self.channel.id).action_hub_backfill('2026-01-01', '2026-01-02')
        self.assertNotIn(self.channel.api_key, str(self.overview()))

    @patch('requests.get')
    def test_probe_and_deduplicated_incident(self, get):
        self.assertEqual(self.overview()['state'], 'waiting')
        get.side_effect = requests.Timeout
        self.assertFalse(self.channel.action_hub_probe()['ok'])
        self.assertEqual(self.overview()['state'], 'error')
        self.channel._update_hub_activity()
        self.channel._update_hub_activity()
        tasks = self.channel.activity_ids
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks.user_id, self.env.ref('base.user_admin'))
        get.side_effect = None
        get.return_value.status_code = 200
        get.return_value.json.return_value = {'items': [snapshot()], 'has_more': False}
        self.assertTrue(self.channel.action_hub_probe()['ok'])
        self.assertFalse(get.call_args.kwargs['allow_redirects'])
        self.assertFalse(self.channel.report_last_success)
        self.assertFalse(self.env['channel.shop.order'].search([('channel_id', '=', self.channel.id)]))
        self.channel.report_last_success = fields.Datetime.now()
        self.channel.scope_stock = False
        self.channel._update_hub_activity()
        self.assertFalse(tasks.exists())
        self.assertEqual(self.overview()['state'], 'ok')

    @patch('requests.get')
    def test_no_configuration_or_invalid_response(self, get):
        self.params.set_param('channel.report_url.hub_qa', False)
        self.assertEqual(self.overview()['state'], 'unconfigured')
        with self.assertRaises(UserError):
            self.channel.action_hub_probe()
        get.assert_not_called()
        self.params.set_param('channel.report_url.hub_qa', self.url)
        get.return_value.status_code = 200
        get.return_value.json.return_value = {'items': [snapshot(paid=-1)], 'has_more': False}
        self.assertFalse(self.channel.action_hub_probe()['ok'])

    @patch('requests.get')
    def test_backfill_by_vietnam_date_resumes_and_does_not_advance_normal_cursor(self, get):
        self.channel.report_cursor = 76
        self.channel.action_hub_backfill('2026-01-01', '2026-01-01')
        with self.assertRaises(UserError):
            self.channel.action_hub_backfill('2026-01-01', '2026-01-01')
        get.return_value.status_code = 200
        get.return_value.json.return_value = {'items': [
            snapshot(ordered_at='2025-12-31T16:59:59Z'),
            snapshot(id=2, external_id='IN', ordered_at='2025-12-31T17:00:00Z'),
        ], 'has_more': True}
        self.channel._hub_backfill_page()
        get.side_effect = requests.Timeout
        self.channel._hub_backfill_page()
        self.assertEqual(self.channel.hub_scan_state, 'error')
        self.assertEqual(self.channel.hub_after, 2)
        self.channel.action_resume_hub_backfill()
        get.side_effect = None
        get.return_value.json.return_value = {'items': [
            snapshot(id=3, external_id='OUT', ordered_at='2026-01-01T17:00:00Z'),
        ], 'has_more': False}
        self.channel._hub_backfill_page()
        self.assertEqual(get.call_args.kwargs['params']['after'], 2)
        self.assertEqual(self.channel.hub_scan_state, 'done')
        self.assertEqual(self.channel.report_cursor, 76)
        rows = self.env['channel.shop.order'].search([('channel_id', '=', self.channel.id)])
        self.assertEqual(rows.external_id, 'IN')
        self.assertFalse(rows.sale_order_id)
        self.assertFalse(self.channel.sync_job_ids)

    def test_coverage_is_per_mapping(self):
        products = self.env['product.product'].create([{'name': 'A'}, {'name': 'B'}])
        maps = self.env['channel.product.map'].create([
            {'channel_id': self.channel.id, 'product_id': p.id, 'external_sku': p.name} for p in products
        ])
        alerts = self.env['channel.sync.alert']
        alerts._record_stock_check(self.channel, 'A', products[0], 0, from_shop=True)
        maps[1].last_shop_check = fields.Datetime.now() - timedelta(hours=2)
        self.channel.report_last_success = fields.Datetime.now()
        data = self.overview()
        self.assertEqual((data['fresh_skus'], data['skus'], data['state']), (1, 2, 'warning'))
        maps[0].external_sku = 'NEW'
        self.assertFalse(self.overview()['fresh_skus'])

    def test_requeue_only_via_manager_action(self):
        manager = new_test_user(self.env, login='hub_leader', groups='sales_team.group_sale_manager')
        staff = new_test_user(self.env, login='hub_sales', groups='sales_team.group_sale_salesman')
        job = self.env['channel.sync.job'].create({
            'operation': 'confirm_order', 'channel_id': self.channel.id, 'external_id': 'FAILED', 'state': 'error',
        })
        for user in (manager, staff):
            user.company_ids = [Command.link(self.company.id)]
        restricted = job.with_context(allowed_company_ids=self.company.ids)
        with self.assertRaises(AccessError):
            restricted.with_user(staff).action_requeue()
        with self.assertRaises(AccessError):
            restricted.with_user(manager).write({'state': 'pending'})
        restricted.with_user(manager).action_requeue()
        self.assertEqual(job.state, 'pending')

    def test_manager_cannot_enable_automation_on_create(self):
        manager = new_test_user(self.env, login='hub_new_channel', groups='sales_team.group_sale_manager')
        channels = self.env['sale.channel'].with_user(manager)
        for field in ('auto_invoice', 'scope_ai', 'agent_approve_over'):
            values = {'name': 'Unsafe', 'code': 'unsafe_' + field}
            with self.assertRaises(AccessError):
                channels.create(dict(values, **{field: 1}))
            with self.assertRaises(AccessError):
                channels.with_context(**{'default_' + field: 1}).create(values)
        channel = channels.create({'name': 'Ordinary', 'code': 'ordinary'})
        log = self.env['channel.order.log'].create({'channel_id': channel.id, 'external_id': 'TEST'})
        with self.assertRaises(AccessError):
            log.with_user(manager).write({'external_id': 'OTHER'})
        with self.assertRaises(AccessError):
            channel.write({'report_last_success': fields.Datetime.now()})
        with self.assertRaises(AccessError):
            channels.with_context(default_hub_scan_state='running').create({'name': 'Fake', 'code': 'fake'})
        maps = channels.env['channel.product.map']
        values = {'channel_id': channel.id, 'product_id': self.env['product.product'].create({'name': 'QA'}).id,
                  'external_sku': 'TEST'}
        with self.assertRaises(AccessError):
            maps.with_context(default_last_shop_check=fields.Datetime.now()).create(values)
        mapping = maps.create(values)
        with self.assertRaises(AccessError):
            mapping.write({'last_shop_check': fields.Datetime.now()})

    def test_today_and_operator_scope(self):
        orders = self.env['channel.shop.order'].with_context(allowed_company_ids=self.company.ids)
        day = self.channel._hub_today_start(fields.Datetime.now())
        orders._import_page(self.channel, {'items': [
            snapshot(ordered_at=day.isoformat() + 'Z'),
            snapshot(id=2, external_id='OTHER', ordered_at=(day - timedelta(days=1)).isoformat() + 'Z'),
        ], 'has_more': False})
        today = orders.hub_insights('sales', 1, False, self.channel.code)
        self.assertEqual(today['rows'][0]['previous_net'], 1100000)
        self.assertEqual(today['rows'][0]['count'], 1)
        self.assertFalse(orders.hub_insights('sales', 1, False, 'unknown')['rows'])


@tagged('post_install', '-at_install')
class TestHubBrowser(HttpCase):
    def test_channel_app_follows_selected_companies(self):
        stock_shop = create_admin_channel(self.env, 'with_stock', 'Physical goods')
        service = create_admin_channel(self.env, 'no_stock', 'Service only')
        service.scope_stock = False
        menu = self.env['ir.ui.menu'].with_user(self.env.ref('base.user_admin'))
        app = self.env.ref('multi_channel_base.menu_channel_ops').id
        stock = self.env.ref('multi_channel_base.menu_channel_stock').id
        for companies, has_stock in [
            (service.company_id, False),
            (service.company_id | stock_shop.company_id, True),
            (service.company_id, False),
        ]:
            menus = menu.with_context(allowed_company_ids=companies.ids).load_web_menus(False)
            self.assertIn(app, menus['root']['children'])
            self.assertEqual(menus[app]['actionPath'], 'shop-revenue')
            self.assertEqual(stock in menus[app]['children'], has_stock)
            self.assertEqual(stock in menus, has_stock)

        staff = new_test_user(self.env, login='channel_staff', groups='sales_team.group_sale_salesman')
        menus = menu.with_user(staff).load_web_menus(False)
        self.assertIn(app, menus['root']['children'])
        self.assertIn(self.env.ref('multi_channel_base.menu_channel_ops_jobs').id, menus)
        for key in ('menu_shop_revenue', 'menu_shop_orders', 'menu_channel_hub', 'menu_hub_approvals',
                    'menu_hub_customer', 'menu_hub_operator'):
            self.assertNotIn(self.env.ref('multi_channel_base.' + key).id, menus)

    def test_operator_browser(self):
        company = self.env['res.company'].create({'name': 'Operator QA', 'currency_id': self.env.ref('base.VND').id})
        admin = self.env.ref('base.user_admin')
        admin.company_ids = [Command.link(company.id)]
        admin.company_id = company
        self.env['sale.channel'].create([
            {'code': code, 'name': code, 'company_id': company.id} for code in ('qa_one', 'qa_two')
        ])
        self.browser_js('/odoo/hub-operator', """
            const field = document.querySelector('[aria-label="Hỏi về kênh bán"]');
            const channel = document.querySelector('[aria-label="Kênh"]');
            const root = field.closest('.o_action');
            const ask = (question) => {
                field.value = question;
                field.dispatchEvent(new Event('input', { bubbles: true }));
                field.closest('form').requestSubmit();
            };
            let step = 0;
            const observer = new MutationObserver(() => {
                if (root.getAttribute('aria-busy') === 'true') return;
                const days = document.querySelector('[aria-label="Ngày đặt đơn"]');
                const rows = root.querySelectorAll('article');
                if (step === 0 && rows.length === 1) {
                    step++;
                    ask('Hôm nay thực thu tất cả đơn hàng bao nhiêu?');
                } else if (step === 1 && days.value === '1') {
                    if (channel.value !== 'qa_one' || rows.length !== 1) throw Error('Changed channel scope');
                    step++;
                    ask('Hôm nay tất cả kênh thực thu bao nhiêu?');
                } else if (step === 2 && !channel.value && rows.length >= 2) {
                    observer.disconnect();
                    console.log('test successful');
                }
            });
            observer.observe(root, {childList: true, subtree: true, attributes: true});
            channel.value = 'qa_one';
            channel.dispatchEvent(new Event('change', { bubbles: true }));
        """, ready="!!document.querySelector('[aria-label=\"Hỏi về kênh bán\"]')", login='admin')

    def test_customers_browser(self):
        self.browser_js('/odoo/hub-customers', """
            if (!document.body.innerText.includes('Customer 360')) throw Error('Wrong customer view');
            console.log('test successful');
        """, ready="!!document.querySelector('.o_list_view')", login='admin')

    def test_hub_browser(self):
        first = create_admin_channel(self.env, 'browserhub_first', 'First Branch QA')
        second = create_admin_channel(self.env, 'browserhub', 'Test Branch QA')
        outside = create_admin_channel(self.env, 'browserhub_outside', 'Outside Branch QA')
        self.env['channel.api.audit'].create([
            {'channel_id': channel.id, 'channel_code': channel.code, 'operation': 'stock', 'ref': ref}
            for channel, ref in [(first, 'FIRST-SKU'), (second, 'HUB-SKU'), (outside, 'OUTSIDE-SKU')]
        ])
        self.browser_js('/odoo/integration-center', """
            const scope = document.querySelector('.mc-hub');
            if (getComputedStyle(scope.querySelector('section')).display !== 'grid') throw Error('Missing hub styles');
            if (scope.scrollWidth > scope.clientWidth + 1) throw Error('Hub overflow');
            const shops = [...scope.querySelectorAll('article')];
            if (shops.length !== 2 || !shops.some(el => el.innerText.includes('First Branch QA'))
                || scope.innerText.includes('Outside Branch QA')) {
                throw Error('Wrong companies in integration center');
            }
            const shop = shops.find(el => el.innerText.includes('Test Branch QA'));
            if (!shop) throw Error('Missing channel');
            shop.querySelector('.mc-audit').click();
            const observer = new MutationObserver(() => {
                const rows = document.querySelectorAll('.o_list_view .o_data_row');
                if (!rows.length) return;
                observer.disconnect();
                if (rows.length !== 1 || !rows[0].innerText.includes('HUB-SKU')) {
                    throw Error('Audit must only show the selected branch');
                }
                console.log('test successful');
            });
            observer.observe(document.body, {childList: true, subtree: true});
        """, ready="!!document.querySelector('.mc-hub .mc-audit')", login='admin',
            cookies={'cids': f'{first.company_id.id}-{second.company_id.id}'})
