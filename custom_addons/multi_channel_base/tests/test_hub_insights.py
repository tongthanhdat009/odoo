from datetime import timedelta
from unittest.mock import patch

import requests

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user


class TestHubInsights(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        companies = cls.env['res.company'].create([
            {'name': name, 'currency_id': cls.env.ref('base.VND').id}
            for name in ('Insights A', 'Insights B')
        ])
        cls.env.ref('base.user_admin').company_ids = [Command.link(company.id) for company in companies]
        cls.manager = new_test_user(cls.env, login='insights_manager', groups='sales_team.group_sale_manager')
        cls.manager.company_ids = [Command.link(company.id) for company in companies]
        cls.channels = cls.env['sale.channel'].create([
            {'code': f'hub_{company.id}', 'name': company.name, 'company_id': company.id,
             'scope_ai': index == 0, 'scope_stock': index == 0}
            for index, company in enumerate(companies)
        ])
        cls.partner = cls.env['res.partner'].create({
            'name': 'Hub Buyer', 'email': 'test@example.invalid', 'company_id': False,
        })
        cls.orders = cls.env['sale.order']
        for index, channel in enumerate(cls.channels):
            order = cls.orders.with_company(channel.company_id).create({
                'company_id': channel.company_id.id, 'channel_id': channel.id, 'partner_id': cls.partner.id,
                'external_id': f'PRIVATE-{index}',
            })
            cls.orders |= order
            cls.env['channel.shop.order'].create({
                'company_id': channel.company_id.id, 'channel_id': channel.id, 'source_id': 1,
                'external_id': order.external_id, 'sale_order_id': order.id, 'match_state': 'missing',
                'ordered_at': fields.Datetime.now() - timedelta(days=1 + index * 100),
                'status': 'partial_refund' if index else 'paid', 'paid': 150000,
                'refunded': index * 50000, 'net': 150000 - index * 50000,
            })
        cls.orders = cls.orders.with_user(cls.manager).with_context(allowed_company_ids=companies.ids)
        cls.links = cls.orders.env['channel.hub.customer.link']
        cls.reports = cls.orders.env['channel.shop.order']
        cls.link = {
            'channel_id': cls.channels[0].id, 'partner_id': cls.partner.id,
            'peer_channel_id': cls.channels[1].id, 'peer_partner_id': cls.partner.id, 'verified': True,
        }

    def test_same_partner_identity_still_requires_explicit_verification(self):
        self.assertEqual(self.orders[0].hub_net, 150000)
        self.assertEqual(self.orders[0].hub_activity_ids, self.orders[0])
        with self.assertRaises(ValidationError):
            self.links.create(dict(self.link, verified=False))

    def test_verified_customer_and_company_switch(self):
        link = self.links.create(self.link)
        for order in self.orders:
            self.assertEqual(order.hub_link_ids, link)
            self.assertEqual((order.hub_net, order.hub_purchases, order.hub_recent), (250000, 2, 1))
        limited = self.orders[0].with_context(allowed_company_ids=[self.channels[0].company_id.id])
        self.assertFalse(limited.hub_link_ids)
        self.assertEqual((limited.hub_net, limited.hub_purchases), (150000, 1))
        with self.assertRaises(AccessError):
            link.with_env(limited.env).read(['peer_partner_id'])

    def test_manager_only_and_local_fallback(self):
        with self.assertRaises(AccessError):
            self.reports.with_user(self.env.ref('base.public_user')).hub_insights()
        with self.assertRaises(ValidationError):
            self.reports.hub_insights('stock.adjust')
        self.env['ir.config_parameter'].set_param('channel_ai.gateway_key', 'fixture')
        self.env['ir.config_parameter'].set_param('channel_ai.gateway_url', 'https://gateway.invalid')
        with patch('requests.post', side_effect=requests.Timeout):
            result = self.reports.hub_insights('sales', 30, True)
        self.assertFalse(result['advice'])
        self.assertIn('150.000', result['summary'])
        self.assertEqual(len(self.reports.hub_insights('stock')['rows']), 1)

    def test_gateway_only_receives_aggregates_for_enabled_channels(self):
        self.env['ir.config_parameter'].set_param('channel_ai.gateway_key', 'fixture')
        self.env['ir.config_parameter'].set_param('channel_ai.gateway_url', 'https://gateway.invalid')
        with patch('requests.post') as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {'advice': 'Kiểm tra hóa đơn.'}
            result = self.reports.hub_insights('issues', 30, True)
        post.assert_called_once()
        self.assertEqual(post.call_args.args[0], 'https://gateway.invalid/hub/insights')
        data = post.call_args.kwargs['json']
        self.assertEqual((data['topic'], data['shops'], data['net']), ('issues', 1, 150000))
        self.assertTrue(all(type(value) is int for key, value in data.items() if key != 'topic'))
        self.assertEqual(result['advice'], 'Kiểm tra hóa đơn.')
        self.assertEqual(result['ai_shops'], [self.channels[0].name])
