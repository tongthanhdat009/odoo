# Part of Odoo. See LICENSE file for full copyright and licensing details.

from odoo.tests.common import TransactionCase


class TestChannelPush(TransactionCase):

    def test_channel_key_generated(self):
        channel = self.env['sale.channel'].create({'code': 't_wibu', 'name': 'Wibu'})
        self.assertTrue(channel.api_key)
        old = channel.api_key
        channel.action_regenerate_key()
        self.assertNotEqual(old, channel.api_key)

    def test_order_log_unique(self):
        channel = self.env['sale.channel'].create({'code': 't_om', 'name': 'OM'})
        self.env['channel.order.log'].create({
            'channel_id': channel.id, 'external_id': 'X1', 'state': 'done'})
        with self.assertRaises(Exception):
            self.env['channel.order.log'].create({
                'channel_id': channel.id, 'external_id': 'X1', 'state': 'done'})
