# Part of Odoo. See LICENSE file for full copyright and licensing details.

import base64

from lxml import html

from odoo.tests.common import HttpCase, TransactionCase, tagged


class TestLandingMeta(TransactionCase):
    def test_homepage_meta_updated(self):
        page = self.env.ref('website.homepage_page')
        self.assertIn('JADT', page.website_meta_title or '')
        self.assertIn('Odoo', page.website_meta_description or '')


@tagged('post_install', '-at_install')
class TestLandingHomepage(HttpCase):
    def _assert_jadt_layout(self, page):
        for tag in ('header', 'footer'):
            sections = page.xpath(f'//{tag}')
            self.assertEqual(len(sections), 1, tag)
            section = sections[0]
            self.assertIn(f'jl-{tag}', section.classes)
            self.assertTrue(section.xpath('.//a[@href="/"]//img[contains(@src, "jadt-mark")]'))
            self.assertTrue(section.xpath('.//a[@href="/#tinh-nang"]'))
        self.assertTrue(page.xpath('//link[@rel="shortcut icon" and contains(@href, "/favicon")]'))
        self.assertTrue(page.xpath('//footer//a[@href="/website/search"]'))

    def test_website_brand_assets(self):
        site = self.env.ref('website.default_website')
        self.assertNotEqual(site.logo, site._default_logo())
        self.assertNotEqual(site.favicon, site._default_favicon())
        self.assertEqual(self.url_open('/favicon.ico').content, base64.b64decode(site.favicon))
        self.assertEqual(self.url_open(site.image_url(site, 'logo')).content, base64.b64decode(site.logo))

    def test_auth_pages_keep_forms_and_navigation(self):
        self.env.ref('website.default_website').auth_signup_uninvited = 'b2c'
        self.env['ir.config_parameter'].set_param('auth_signup.reset_password', 'True')
        for path, heading in (
            ('/web/login', 'Đăng nhập'),
            ('/web/signup', 'Tạo tài khoản'),
            ('/web/reset_password', 'Đặt lại mật khẩu'),
        ):
            with self.subTest(path=path):
                response = self.url_open(f'{path}?redirect=/my')
                self.assertEqual(response.status_code, 200)
                page = html.fromstring(response.content.decode())
                self._assert_jadt_layout(page)
                self.assertEqual(page.xpath('//main//h1/text()'), [heading])
                forms = page.xpath('//form[@method="post" and .//input[@name="login"]]')
                self.assertEqual(len(forms), 1)
                form = forms[0]
                self.assertTrue(form.xpath('.//input[@name="csrf_token" and @value]'))
                self.assertEqual(form.xpath('.//input[@name="redirect"]/@value'), ['/my'])
                if path == '/web/login':
                    self.assertEqual(form.get('action'), '/web/login')
                    self.assertTrue(form.xpath('.//input[@type="password" and @name="password"]'))

    def test_website_navigation_on_public_pages(self):
        for path, status in (
            ('/website/search?search=JADT', 200), ('/pages', 200), ('/website/info', 200),
            ('/contactus-thank-you', 200), ('/jadt-missing-page', 404),
        ):
            with self.subTest(path=path):
                response = self.url_open(path)
                self.assertEqual(response.status_code, status)
                self._assert_jadt_layout(html.fromstring(response.content))
                self.assertNotIn(b'Fake Buena Vista Avenue', response.content)

    def test_backend_brand_assets(self):
        self.authenticate('admin', 'admin')
        page = html.fromstring(self.url_open('/odoo').content)
        self.assertEqual(page.xpath('//link[@rel="shortcut icon"]/@href'), ['/favicon.ico'])
        icons = self.url_open('/web/manifest.webmanifest').json()['icons']
        self.assertEqual({icon['sizes'] for icon in icons}, {'192x192', '512x512'})
        self.assertIn(page.xpath('//link[@rel="apple-touch-icon"]/@href')[0], [icon['src'] for icon in icons])
        for icon in icons:
            self.assertTrue(icon['src'].startswith('/jadt_landing/'))
            self.assertEqual(self.url_open(icon['src']).status_code, 200)

    def test_homepage_renders_landing(self):
        resp = self.url_open('/')
        self.assertEqual(resp.status_code, 200, resp.content[:500])
        page = html.fromstring(resp.content.decode('utf-8'))
        self.assertIn('JADT', page.findtext('.//title'))
        self._assert_jadt_layout(page)
        self.assertIn('Bán nhiều nơi', page.findtext('.//h1'))
        self.assertTrue(page.xpath('//section//a[starts-with(@href, "/contactus?subject=")]'))
        self.assertTrue(page.xpath('//section//a[@href="/contactus"]'))
        self.assertTrue(page.xpath('//header//a[@href="/web/login"]'))

    def test_demo_request_keeps_website_form(self):
        resp = self.url_open('/contactus?subject=Demo%20JADT')
        self.assertEqual(resp.status_code, 200, resp.content[:500])
        page = html.fromstring(resp.content.decode('utf-8'))
        self.assertIn('JADT', page.findtext('.//title'))
        self._assert_jadt_layout(page)
        self.assertTrue(page.xpath('//form[@action="/website/form/"]//input[@name="subject"]'))
        self.assertTrue(page.xpath('//form//textarea[@name="description"]'))
        self.assertIn('Demo JADT', page.xpath('//*[@data-for="contactus_form"]/@data-values')[0])

    def test_homepage_keeps_staff_menu(self):
        self.authenticate('admin', 'admin')
        resp = self.url_open('/')
        self.assertEqual(resp.status_code, 200, resp.content[:500])
        page = html.fromstring(resp.content)
        self.assertTrue(page.xpath('//header//a[@href="/odoo"]'))
        self.assertTrue(page.xpath('//header//a[starts-with(@href, "/web/session/logout")]'))
