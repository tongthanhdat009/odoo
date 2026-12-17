# Part of Odoo. See LICENSE file for full copyright and licensing details.

from datetime import timedelta

from lxml import html

from odoo import Command, fields
from odoo.tests.common import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestRequestPortal(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.website = cls.env.ref('website.default_website')
        cls.customer = new_test_user(
            cls.env, login='jadt.customer@example.com', groups='base.group_portal',
            company_id=cls.website.company_id.id, tz='Asia/Ho_Chi_Minh',
        )
        cls.ticket = cls._create_ticket()
        cls.url = f'/my/requests/{cls.ticket.id}'

    @classmethod
    def _create_ticket(cls, **values):
        return cls.env['jadt.request'].with_context(jadt_skip_notify=True).create({
            'website_id': cls.website.id,
            'company_id': cls.website.company_id.id,
            'partner_id': cls.customer.partner_id.id,
            'email': cls.customer.email,
            'contact_name': 'Khách JADT',
            'subject': 'Đối soát giao dịch',
            'description': 'Giao dịch đang chờ thanh toán.',
            'kind': 'consult',
            **values,
        })

    def _login(self):
        self.authenticate(self.customer.login, self.customer.login)

    def _page(self, url):
        response = self.url_open(url)
        self.assertEqual(response.status_code, 200, response.content[:500])
        return html.fromstring(response.content.decode())

    def _csrf(self):
        form = self._page(self.url).xpath('//form[starts-with(@action, "/my/requests/")]')[0]
        return form.xpath('./input[@name="csrf_token"]/@value')[0]

    def test_portal_branding(self):
        self._login()
        for path in (
            '/my', '/my/home', '/my/account', '/my/security', '/my/addresses',
            '/my/quotes', '/my/orders', '/my/invoices', '/my/requests', self.url,
        ):
            with self.subTest(path=path):
                page = self._page(path)
                self.assertFalse(page.xpath('//form[contains(@class, "oe_login_form")]'))
                self.assertTrue(page.xpath('//header//a[starts-with(@href, "/web/session/logout")]'))
                self.assertTrue(page.xpath('//link[@rel="shortcut icon" and contains(@href, "/favicon")]'))
                for tag in ('header', 'footer'):
                    sections = page.xpath(f'//{tag}')
                    if tag == 'footer' and path == '/my/account':
                        # The address form explicitly requests no_footer.
                        self.assertFalse(sections)
                        continue
                    self.assertEqual(len(sections), 1, tag)
                    section = sections[0]
                    self.assertIn(f'jl-{tag}', section.classes)
                    self.assertTrue(section.xpath('.//a[@href="/"]//img[contains(@src, "jadt-mark")]'))
                    self.assertTrue(section.xpath('.//a[@href="/#tinh-nang"]'))

    def test_owner_only_even_with_same_email_or_parent(self):
        anonymous = self.url_open(self.url, allow_redirects=False)
        self.assertIn(anonymous.status_code, (302, 303))
        self.assertIn('/web/login', anonymous.headers['Location'])
        child = self.env['res.partner'].create({
            'name': 'Đồng nghiệp', 'parent_id': self.customer.partner_id.id, 'email': self.customer.email,
        })
        other = self._create_ticket(partner_id=child.id, subject='Private colleague')
        unverified = self._create_ticket(partner_id=False, subject='Private guest')
        other_site = self.env['website'].create({
            'name': 'JADT second site', 'domain': 'https://jadt-other.example.com',
            'company_id': self.website.company_id.id,
        })
        external = self._create_ticket(website_id=other_site.id, subject='Private other site')
        self._login()
        self.assertTrue(self._page('/my').xpath('//a[@href="/my/requests"]'))
        listing = self._page('/my/requests')
        self.assertIn(self.ticket.subject, listing.text_content())
        self.assertFalse(self.ticket.with_user(self.customer).has_access('read'))
        token = self._csrf()
        for hidden in (other, unverified, external):
            with self.subTest(request_id=hidden.id):
                self.assertNotIn(hidden.subject, listing.text_content())
                url = f'/my/requests/{hidden.id}'
                self.assertEqual(self.url_open(url).status_code, 404)
                for action in ('reply', 'rate'):
                    response = self.url_open(f'{url}/{action}', data={
                        'csrf_token': token, 'body': 'Forbidden', 'score': '5',
                    })
                    self.assertEqual(response.status_code, 404)
                hidden.invalidate_recordset()
                self.assertFalse(hidden.reply_ids)
                self.assertFalse(hidden.rating)

    def test_pagination(self):
        for index in range(12):
            self._create_ticket(subject=f'Consultation {index}')
        self._login()
        page = self._page('/my/requests')
        self.assertTrue(page.xpath('//a[@href="/my/requests/page/2"]'))
        self.assertNotIn(self.ticket.subject, page.text_content())
        self.assertIn(self.ticket.subject, self._page('/my/requests/page/2').text_content())

    def test_reply_upload_download_and_private_chatter(self):
        self.ticket.message_post(body='Confidential staff note', subtype_xmlid='mail.mt_note')
        self.env['jadt.request.reply'].create({'request_id': self.ticket.id, 'body': 'Xin gửi tài liệu.'})
        self.ticket.state = 'waiting'
        self._login()
        body = '<b>Thông tin bổ sung</b>'
        content = b'%PDF-1.4\n%JADT\n%%EOF\n'
        response = self.url_open(self.url + '/reply', data={'csrf_token': self._csrf(), 'body': body},
                                 files={'attachments': ('Chứng từ.pdf', content, 'application/pdf')})
        self.assertEqual(response.status_code, 200)
        page = html.fromstring(response.content.decode())
        self.assertNotIn('Confidential staff note', page.text_content())
        self.assertIn('Xin gửi tài liệu.', page.text_content())
        self.assertIn(body, page.text_content())
        self.assertIn('Đang xử lý', page.text_content())
        download = page.xpath('//a[contains(@href, "/documents/")]/@href')[0]
        response = self.url_open(download)
        self.assertEqual(response.content, content)
        self.assertIn('attachment', response.headers['Content-Disposition'])
        self.assertIn('no-store', response.headers['Cache-Control'])
        self.assertEqual(response.headers['X-Content-Type-Options'], 'nosniff')
        self.ticket.invalidate_recordset()
        document = self.ticket.reply_ids.filtered('from_customer').attachment_ids
        self.assertFalse(document.public)
        self.assertFalse(document.with_user(self.customer).has_access('read'))
        second = self._create_ticket()
        self.assertEqual(self.url_open(f'/my/requests/{second.id}/documents/{document.id}').status_code, 404)
        stranger = new_test_user(self.env, login='jadt.other@example.com', groups='base.group_portal')
        self.authenticate(stranger.login, stranger.login)
        self.assertEqual(self.url_open(download).status_code, 404)

    def test_reject_invalid_replies_atomically(self):
        self._login()
        token = self._csrf()
        self.assertEqual(self.url_open(self.url + '/reply', data={'body': 'No token'}).status_code, 400)
        response = self.url_open(self.url + '/reply', data={'csrf_token': token, 'body': '   '})
        self.assertEqual(response.status_code, 400)
        valid = ('attachments', ('ok.pdf', b'%PDF-1.4\n%%EOF', 'application/pdf'))
        spoofed = ('attachments', ('note.pdf', b'<html>Invalid document</html>', 'application/pdf'))
        for files in ([valid, spoofed], [valid] * 4):
            response = self.url_open(self.url + '/reply', data={'csrf_token': token, 'body': 'Keep draft'}, files=files)
            self.assertEqual(response.status_code, 400)
            self.assertIn('Keep draft', response.text)
        self.ticket.invalidate_recordset()
        self.assertFalse(self.ticket.reply_ids)

    def test_single_rating_after_completion(self):
        self._login()
        data = {'csrf_token': self._csrf(), 'score': '5', 'comment': 'Rất hài lòng'}
        self.assertEqual(self.url_open(self.url + '/rate', data=data).status_code, 400)
        self.ticket.state = 'done'
        self.assertFalse(self._page(self.url).xpath('//form[contains(@action, "/reply")]'))
        late_reply = {'csrf_token': data['csrf_token'], 'body': 'Too late'}
        self.assertEqual(self.url_open(self.url + '/reply', data=late_reply).status_code, 400)
        self.assertEqual(self.url_open(self.url + '/rate', data=dict(data, score='6')).status_code, 400)
        result = self.url_open(self.url + '/rate', data=data)
        self.assertEqual(result.status_code, 200)
        self.assertIn('5/5 sao', result.text)
        self.assertIn(data['comment'], result.text)
        self.assertEqual(self.url_open(self.url + '/rate', data=dict(data, score='1')).status_code, 400)
        self.ticket.invalidate_recordset()
        self.assertEqual(self.ticket.rating, 5)

    def test_only_invited_times_and_sent_quotations(self):
        staff = self.env.ref('base.user_admin')
        self.website.company_id.email = 'support@jadt.example.com'
        self.website.crm_default_user_id = staff
        self.website.crm_default_team_id = self.env['crm.team'].create({
            'name': 'JADT portal sales', 'use_opportunities': True, 'company_id': self.website.company_id.id,
        })
        ticket = self.ticket.with_user(staff)
        ticket.action_create_lead()
        start = (fields.Datetime.now() + timedelta(days=3)).replace(hour=2, minute=30, second=0)
        ticket.write({'demo_start': start, 'demo_stop': start + timedelta(hours=1)})
        ticket.action_schedule_demo()
        ticket.event_id.with_context(dont_notify=True, no_mail_to_attendees=True).write({
            'description': 'Private meeting details',
        })
        orders = self.env['sale.order'].create([
            {'opportunity_id': ticket.lead_id.id, 'partner_id': partner.id, 'company_id': ticket.company_id.id}
            for partner in (self.customer.partner_id, self.customer.partner_id, staff.partner_id)
        ])
        orders[0].action_quotation_sent()
        orders[2].action_quotation_sent()
        self._login()
        page = self._page(self.url)
        self.assertIn('09:30', page.text_content())
        self.assertNotIn('Private meeting details', page.text_content())
        links = page.xpath('//a[starts-with(@href, "/my/orders/")]/@href')
        self.assertEqual(links, [f'/my/orders/{orders[0].id}'])
        ticket.event_id.with_context(dont_notify=True, no_mail_to_attendees=True).write({
            'partner_ids': [Command.unlink(self.customer.partner_id.id)],
        })
        self.assertNotIn('Lịch hẹn', self._page(self.url).text_content())
