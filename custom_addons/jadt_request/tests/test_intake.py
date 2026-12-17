import re
from unittest.mock import patch
from urllib.parse import quote

from lxml import html

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import HttpCase, TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestIntake(HttpCase):
    def _form(self, subject=''):
        response = self.url_open('/contactus?subject=' + quote(subject))
        self.assertEqual(response.status_code, 200)
        doc = html.fromstring(response.content.decode())
        form = doc.get_element_by_id('contactus_form')
        self.assertEqual(form.get('data-model_name'), 'jadt.request')
        self.assertEqual(form.xpath('.//input[@name="subject"]/@maxlength'), ['200'])
        data = {
            'csrf_token': re.search(r'csrf_token:\s*"([^"]+)"', response.text)[1],
            'name': 'Khách thử nghiệm', 'email_from': 'client@example.org',
            'subject': 'Chủ đề do khách sửa', 'description': 'Xin tư vấn.',
            'company': 'Gốm', 'phone': '0912345678',
        }
        for name in ('submission_token', 'intent'):
            data[name] = form.xpath(f'.//input[@name="{name}"]/@value')[0]
        return data, form.get('data-success-page')

    def _submit(self, data):
        result = self.url_open('/website/form/jadt.request', data=data)
        self.assertEqual(result.status_code, 200, result.text[:300])
        return result.json()

    def test_public_flow(self):
        site = self.env.ref('website.default_website')
        site.company_id.email = 'jadt@example.org'
        site.crm_default_user_id = False
        scenarios = [
            ('', 'contact', 'other'), ('Demo JADT', 'demo', 'demo'), ('Góp ý về JADT', 'feedback', 'feedback'),
            ('Tư vấn chống trùng đơn', 'consult', 'orders'), ('Tư vấn đồng bộ tồn kho', 'consult', 'stock'),
            ('Tư vấn đối soát thanh toán', 'consult', 'payment'),
        ]
        references = set()
        for subject, kind, topic in scenarios:
            with self.subTest(subject=subject):
                data, url = self._form(subject)
                data.update(user_id='2', company_id='999999', state='done', partner_id='1')
                outcome = self._submit(data)
                self.assertIn('id', outcome, outcome)
                self.assertEqual(outcome, self._submit(data))
                self.assertIn('error', self._submit(dict(data, description='Nội dung khác')))
                reference = outcome['id']
                self.assertRegex(reference, r'^REQ-\d{4}-\d+$')
                references.add(reference)
                ticket = self.env['jadt.request'].search([('name', '=', reference)])
                self.assertEqual((ticket.kind, ticket.topic), (kind, topic))
                self.assertEqual((ticket.company_id, ticket.state), (site.company_id, 'new'))
                self.assertFalse(ticket.user_id or ticket.partner_id)
                self.assertEqual(len(ticket.notification_ids.filtered(lambda m: m.jadt_notice == 'ack')), 1)
                receipt = self.url_open(url)
                self.assertIn(reference, receipt.text)
                page = html.fromstring(receipt.content)
                self.assertTrue(page.xpath('//header//img[contains(@src, "jadt-mark")]'))
                self.assertTrue(page.xpath('//footer//img[contains(@src, "jadt-mark")]'))
                self.assertTrue(page.xpath('//link[@rel="shortcut icon" and contains(@href, "/favicon")]'))
        self.assertEqual(len(references), len(scenarios))

    def test_invalid_then_authenticated(self):
        customer = new_test_user(self.env, login='owner@example.org', groups='base.group_portal')
        self.authenticate(customer.login, customer.login)
        data, url = self._form()
        self.assertIn('error', self._submit(dict(data, email_from='invalid')))
        invalid = self._submit(dict(data, subject='x' * 201))
        self.assertIn('Chủ đề', invalid['error'])
        self.assertEqual(invalid['error_fields'], {'contact5': True})
        self.assertIn('error', self._submit(dict(data, intent='secret')))
        self.assertIn('error', self._submit(dict(data, description=' ')))
        data.update(email_from=customer.login)
        result = self._submit(data)
        self.assertIn(result['id'], self.url_open('/my/requests').text)
        self.authenticate(None, None)
        self.assertEqual(self.url_open(url).status_code, 404)

    def test_website_salesperson_only_receives_standard_requests(self):
        site = self.env.ref('website.default_website')
        site.company_id.email = 'jadt@example.org'
        site.crm_default_user_id = self.env.ref('base.user_admin')
        for subject in ('Demo JADT', 'Góp ý về JADT'):
            values, _ = self._form(subject)
            name = self._submit(values)['id']
            ticket = self.env['jadt.request'].search([('name', '=', name)])
            if ticket.kind == 'feedback':
                self.assertFalse(ticket.user_id)
            else:
                self.assertEqual(ticket.user_id, site.crm_default_user_id)
                self.assertEqual(self._submit(values)['id'], name)

    def test_dashboard_opens_requests(self):
        self.browser_js('/odoo/jadt-overview', """
            const button = document.querySelector('.o_jadt_dashboard button.jr-primary');
            button.click();
            const observer = new MutationObserver(() => {
                if (document.querySelector('.o_list_view')) {
                    observer.disconnect();
                    console.log('test successful');
                }
            });
            observer.observe(document.body, {childList: true, subtree: true});
        """, ready="!!document.querySelector('.o_jadt_dashboard button.jr-primary')", login='admin')


class TestWorkflow(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.site = cls.env.ref('website.default_website')
        cls.manager = cls.env.ref('base.user_admin')
        cls.staff = new_test_user(cls.env, login='jadt-staff', groups='jadt_request.group_request_user')

    def make_ticket(self, **overrides):
        return self.env['jadt.request'].with_context(jadt_skip_notify=True).create({
            'website_id': self.site.id, 'company_id': self.site.company_id.id, 'contact_name': 'Test',
            'email': 'test@example.org', 'subject': 'Báo lệch kho', 'description': 'Tồn kho trên web bị sai.',
            'kind': 'consult', **overrides,
        })

    def test_assignment_and_privacy(self):
        private = self.make_ticket(kind='feedback')
        with self.assertRaises(AccessError):
            private.with_user(self.staff).action_take()
        with self.assertRaises(UserError):
            private.with_user(self.manager).action_create_lead()
        with self.assertRaises(AccessError):
            private.with_user(self.staff).dashboard()
        second = self.env['res.company'].create({'name': 'Other JADT'})
        other_site = self.env['website'].create({'name': 'Second', 'company_id': second.id})
        ticket = self.make_ticket(company_id=second.id, website_id=other_site.id)
        self.assertFalse(ticket.with_user(self.staff).has_access('read'))
        self.assertFalse(ticket.with_user(self.manager).with_context(
            allowed_company_ids=[self.site.company_id.id]).has_access('read'))

    def test_no_response_average_is_empty(self):
        self.make_ticket()
        self.assertIsNone(self.env['jadt.request'].with_user(self.manager).dashboard()['hours'])

    def test_suggestion_then_review_and_reporting(self):
        ticket = self.make_ticket().with_user(self.staff)
        ticket.action_take()
        ticket.action_suggest()
        self.assertEqual(ticket.ai_topic, 'stock')
        with self.assertRaises(AccessError):
            ticket.write({'ai_source': 'AI Gateway'})
        self.assertFalse(ticket.reply_ids)
        ctx = ticket.action_review_draft()['context']
        wizard = self.env['jadt.request.compose'].with_user(self.staff).with_context(
            **ctx, jadt_skip_notify=True).create({})
        self.assertTrue(wizard.body)
        wizard.body = 'Nội dung đã duyệt'
        wizard.action_send()
        self.assertEqual(ticket.reply_ids.body, 'Nội dung đã duyệt')
        self.assertEqual(ticket.state, 'waiting')
        self.assertTrue(ticket.first_response_at)
        ticket.state = 'done'
        self.assertTrue(ticket.closed_at)
        for grain in ('day', 'week', 'month'):
            data = ticket.with_user(self.manager).dashboard(7, grain)
            self.assertGreaterEqual(data['total'], 1)
            self.assertTrue(data['timeline'])
            self.assertIn(self.staff.name, [row['name'] for row in data['staff']])

    def test_gateway_is_advisory(self):
        self.env['ir.config_parameter'].sudo().set_param('jadt_request.gateway_url', 'http://127.0.0.1:8090')
        ticket = self.make_ticket(description='Test 0912345678 test@example.org')
        with patch('odoo.addons.jadt_request.models.assistant.requests.post') as post:
            post.return_value.json.return_value = {'topic': 'demo', 'summary': 'Résumé', 'draft': 'Bonjour'}
            ticket.action_suggest()
            self.assertNotIn('0912345678', post.call_args.kwargs['json']['text'])
            self.assertNotIn('test@example.org', post.call_args.kwargs['json']['text'])
            self.assertEqual(ticket.ai_topic, 'demo')
            self.assertFalse(ticket.reply_ids)
            private = self.make_ticket(kind='feedback')
            private.action_suggest()
            post.assert_called_once()
