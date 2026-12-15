# Part of Odoo. See LICENSE file for full copyright and licensing details.

from unittest.mock import patch

from odoo.tests.common import TransactionCase


class FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class TestDiscussBot(TransactionCase):

    def _make_channel(self, **kw):
        sale = self.env['sale.channel'].create({'code': 't_bot', 'name': 'Bot'})
        partner = self.env['res.partner'].create({'name': 'Bot Tester'})
        vals = {'name': 'bot-test', 'channel_type': 'group',
                'ai_agent_enabled': True, 'ai_sale_channel_id': sale.id}
        vals.update(kw)
        return self.env['discuss.channel'].create(vals), sale, partner

    def test_post_enqueues_reply_job(self):
        channel, sale, partner = self._make_channel()
        channel.message_post(body='<p>hello bot</p>', message_type='comment',
                             author_id=partner.id)
        job = self.env['channel.sync.job'].search([
            ('operation', '=', 'discuss_reply'),
            ('channel_id', '=', sale.id),
        ], limit=1)
        self.assertTrue(job, 'discuss_reply job should be enqueued')

    def test_disabled_channel_no_job(self):
        channel, __, partner = self._make_channel(ai_agent_enabled=False)
        channel.message_post(body='<p>hello</p>', message_type='comment',
                             author_id=partner.id)
        self.assertFalse(self.env['channel.sync.job'].search(
            [('operation', '=', 'discuss_reply')]))

    def test_bot_own_message_no_job(self):
        channel, __, __ = self._make_channel()
        bot_id = self.env['ir.model.data']._xmlid_to_res_id('base.partner_root')
        channel.message_post(body='<p>bot says hi</p>', message_type='comment',
                             author_id=bot_id)
        self.assertFalse(self.env['channel.sync.job'].search(
            [('operation', '=', 'discuss_reply')]))

    def test_run_posts_bot_reply(self):
        self.env['ir.config_parameter'].sudo().set_param('channel_ai.gateway_key', 'discuss-test')
        channel, sale, partner = self._make_channel()
        channel.message_post(body='<p>price?</p>', message_type='comment',
                             author_id=partner.id)
        job = self.env['channel.sync.job'].search(
            [('operation', '=', 'discuss_reply')], limit=1)
        bot_id = self.env['ir.model.data']._xmlid_to_res_id('base.partner_root')
        with patch('odoo.addons.multi_channel_base.models.channel_job.requests') as req:
            req.post.return_value = FakeResp(
                {'status': 'done', 'answer': '**42** USD', 'traces': []})
            job._run_discuss_reply()
            self.assertEqual(req.post.call_args.kwargs['headers'], {'X-Gateway-Key': 'discuss-test'})
            self.assertFalse(req.post.call_args.kwargs['allow_redirects'])
        reply = self.env['mail.message'].search([
            ('model', '=', 'discuss.channel'), ('res_id', '=', channel.id),
            ('author_id', '=', bot_id),
        ], limit=1, order='id desc')
        self.assertTrue(reply, 'bot reply should be posted')
        self.assertIn('<b>42</b>', reply.body)

    def test_run_empty_answer_posts_fallback(self):
        channel, __, partner = self._make_channel()
        channel.message_post(body='<p>hi</p>', message_type='comment',
                             author_id=partner.id)
        job = self.env['channel.sync.job'].search(
            [('operation', '=', 'discuss_reply')], limit=1)
        bot_id = self.env['ir.model.data']._xmlid_to_res_id('base.partner_root')
        with patch('odoo.addons.multi_channel_base.models.channel_job.requests') as req:
            req.post.return_value = FakeResp({'status': 'done', 'answer': ''})
            outcome = job._run_discuss_reply()
            self.assertEqual(req.post.call_args.kwargs['headers'], {})
        self.assertTrue(outcome['answered'])
        reply = self.env['mail.message'].search([
            ('model', '=', 'discuss.channel'), ('res_id', '=', channel.id),
            ('author_id', '=', bot_id),
        ], limit=1, order='id desc')
        self.assertIn('chưa tìm được câu trả lời', reply.body)

    def test_get_answer_none_when_ai_enabled(self):
        channel, __, partner = self._make_channel()
        ans = self.env['mail.bot']._get_answer(
            channel, 'hello',
            {'author_id': partner.id, 'message_type': 'comment'})
        self.assertIsNone(ans)

    def test_get_answer_super_when_ai_disabled(self):
        channel, __, partner = self._make_channel(ai_agent_enabled=False)
        ans = self.env['mail.bot']._get_answer(
            channel, 'hello',
            {'author_id': partner.id, 'message_type': 'comment'})
        self.assertIs(ans, False)

    def test_run_empty_answer_uses_configured_fallback(self):
        channel, __, partner = self._make_channel()
        channel.message_post(body='<p>hi</p>', message_type='comment',
                             author_id=partner.id)
        job = self.env['channel.sync.job'].search(
            [('operation', '=', 'discuss_reply')], limit=1)
        bot_id = self.env['ir.model.data']._xmlid_to_res_id('base.partner_root')
        self.env['ir.config_parameter'].sudo().set_param(
            'channel_ai.discuss_fallback', 'custom fallback reply xyz')
        try:
            with patch('odoo.addons.multi_channel_base.models.channel_job.requests') as req:
                req.post.return_value = FakeResp({'status': 'done', 'answer': ''})
                outcome = job._run_discuss_reply()
        finally:
            self.env['ir.config_parameter'].sudo().set_param(
                'channel_ai.discuss_fallback', False)
        self.assertTrue(outcome['answered'])
        reply = self.env['mail.message'].search([
            ('model', '=', 'discuss.channel'), ('res_id', '=', channel.id),
            ('author_id', '=', bot_id),
        ], limit=1, order='id desc')
        self.assertIn('custom fallback reply xyz', reply.body)
