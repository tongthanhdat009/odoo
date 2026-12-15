# Part of Odoo. See LICENSE file for full copyright and licensing details.

from lxml import html

from odoo.tests.common import HttpCase, TransactionCase, tagged


class TestLandingMeta(TransactionCase):
    def test_homepage_meta_updated(self):
        page = self.env.ref('website.homepage_page')
        self.assertIn('JADT', page.website_meta_title or '')
        self.assertIn('Odoo', page.website_meta_description or '')


@tagged('post_install', '-at_install')
class TestLandingHomepage(HttpCase):
    def test_homepage_renders_landing(self):
        resp = self.url_open('/')
        self.assertEqual(resp.status_code, 200, resp.content[:500])
        page = html.fromstring(resp.content.decode('utf-8'))
        self.assertIn('JADT', page.findtext('.//title'))
        self.assertEqual(len(page.xpath('//header')), 1)
        self.assertEqual(len(page.xpath('//footer')), 1)
        self.assertIn('Bán nhiều nơi', page.findtext('.//h1'))
        self.assertTrue(page.xpath('//section//a[starts-with(@href, "/contactus?subject=")]'))
        self.assertTrue(page.xpath('//section//a[@href="/contactus"]'))
        self.assertTrue(page.xpath('//header//a[@href="/web/login"]'))

    def test_demo_request_keeps_website_form(self):
        resp = self.url_open('/contactus?subject=Demo%20JADT')
        self.assertEqual(resp.status_code, 200, resp.content[:500])
        page = html.fromstring(resp.content.decode('utf-8'))
        self.assertIn('JADT', page.findtext('.//title'))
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
