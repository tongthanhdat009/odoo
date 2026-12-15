# Part of Odoo. See LICENSE file for full copyright and licensing details.

from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, new_test_user


class TestRequestBusiness(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.website = cls.env.ref('website.default_website')
        cls.company = cls.website.company_id
        cls.company.email = 'support@jadt.example.com'
        cls.staff = cls.env.ref('base.user_admin')
        cls.staff.email = 'staff@jadt.example.com'
        cls.team = cls.env['crm.team'].create({
            'name': 'JADT', 'use_opportunities': True, 'company_id': cls.company.id,
        })
        cls.website.write({'crm_default_team_id': cls.team.id, 'crm_default_user_id': cls.staff.id})
        cls.intake_only = new_test_user(cls.env, login='intake-only', groups='jadt_request.group_request_user')
        cls.other_company = cls.env['res.company'].create({'name': 'JADT other'})

    def setUp(self):
        super().setUp()
        direct_send = patch.object(type(self.env['ir.mail_server']), '_connect__')
        send = direct_send.start()
        self.addCleanup(direct_send.stop)
        self.addCleanup(send.assert_not_called)

    def _ticket(self, **values):
        return self.env['jadt.request'].create({
            'website_id': self.website.id, 'company_id': self.company.id,
            'contact_name': 'Khách thử nghiệm', 'email': 'customer@example.com',
            'kind': 'contact', 'description': 'private-message <script>alert(1)</script>',
            'subject': 'Unverified subject', **values,
        })

    def test_opportunity_once_and_quotation_without_partner(self):
        ticket = self._ticket().with_user(self.staff)
        self.assertFalse(ticket.lead_id)
        action = ticket.action_create_lead()
        lead = ticket.lead_id
        self.assertEqual(action['res_id'], lead.id)
        self.assertEqual(ticket.action_create_lead()['res_id'], lead.id)
        self.assertEqual(lead.type, 'opportunity')
        self.assertEqual(lead.team_id, self.team)
        self.assertEqual(lead.company_id, self.company)
        self.assertEqual(lead.user_id, self.staff)
        self.assertEqual(lead.email_from, ticket.email)
        self.assertNotIn('<script>', lead.description)
        action = ticket.action_new_quotation()
        wizard = self.env[action['res_model']].with_user(self.staff).with_context(action['context']).create({})
        self.assertEqual(wizard.lead_id, lead)
        quotation = wizard.action_apply()
        self.assertEqual(quotation['res_model'], 'sale.order')
        self.assertEqual(quotation['context']['default_opportunity_id'], lead.id)
        self.assertTrue(lead.partner_id)

    def test_sales_permissions_and_company(self):
        ticket = self._ticket()
        with self.assertRaises(AccessError):
            ticket.with_user(self.intake_only).action_create_lead()
        with self.assertRaises(UserError):
            self._ticket(kind='feedback').with_user(self.staff).action_create_lead()
        with self.assertRaises(AccessError):
            ticket.with_user(self.staff).write({'lead_id': False})
        self.website.crm_default_team_id = self.env['crm.team'].create({
            'name': 'Other sales', 'company_id': self.other_company.id, 'use_opportunities': True,
        })
        with self.assertRaises(UserError):
            ticket.with_user(self.staff).action_create_lead()
        self.assertFalse(ticket.lead_id)

    def test_calendar_confirmation_follow_up_and_quotation(self):
        partner = self.env['res.partner'].create({
            'name': 'Verified', 'email': 'customer@example.com', 'phone': '0901234567',
        })
        ticket = self._ticket(kind='demo', partner_id=partner.id, phone='unverified').with_user(self.staff)
        ticket.action_create_lead()
        self.assertEqual(partner.phone, '0901234567')
        self.assertEqual(ticket.action_new_quotation()['context']['default_partner_id'], partner.id)
        follow = ticket.action_follow_up()
        self.env[follow['res_model']].with_context(follow['context']).create({}).action_schedule_activities()
        self.assertEqual(ticket.lead_id.activity_ids.user_id, self.staff)
        with self.assertRaises(UserError):
            ticket.action_schedule_demo()
        start = (fields.Datetime.now() + timedelta(days=2)).replace(hour=2, minute=30)
        ticket.write({'demo_start': start, 'demo_stop': start + timedelta(hours=1)})
        ticket.action_schedule_demo()
        event = ticket.event_id
        self.assertEqual(ticket.action_schedule_demo()['res_id'], event.id)
        self.assertEqual(event.opportunity_id, ticket.lead_id)
        self.assertIn(partner, event.partner_ids)
        self.assertEqual(event.start, start)
        confirmation = ticket.sudo().notification_ids.filtered(lambda mail: mail.jadt_notice == 'demo')
        self.assertEqual(len(confirmation), 1)
        self.assertEqual(confirmation.state, 'outgoing')
        self.assertIn('09:30', confirmation.body_html)
        self.assertEqual(confirmation.email_to, partner.email)

    def test_changed_and_cancelled_appointments_never_reach_smtp(self):
        start = fields.Datetime.now() + timedelta(days=1)
        for change in ({'active': False}, {'start': start + timedelta(minutes=10)}):
            with self.subTest(change=change):
                ticket = self._ticket(kind='demo', demo_start=start, demo_stop=start + timedelta(hours=1))
                ticket = ticket.with_user(self.staff)
                ticket.action_create_lead()
                ticket.action_schedule_demo()
                notice = ticket.sudo().notification_ids.filtered(lambda mail: mail.jadt_notice == 'demo')
                self.assertEqual(notice.state, 'outgoing')
                ticket.event_id.with_context(no_mail_to_attendees=True).write(change)
                notice.send()
                self.assertEqual(notice.state, 'cancel')

    def test_verified_contact_address_required_for_private_replies(self):
        partner = self.env['res.partner'].create({'name': 'Verified'})
        ticket = self._ticket(kind='feedback', partner_id=partner.id)
        self.env['jadt.request.compose'].with_user(self.staff).create({
            'request_id': ticket.id, 'body': 'Private reply',
        }).action_send()
        self.assertTrue(ticket.delivery_failed)
        self.assertFalse(ticket.notification_ids.filtered(lambda mail: mail.jadt_notice == 'staff_reply'))
        partner.email = 'verified@example.org'
        ticket.with_user(self.staff).action_retry_notifications()
        notice = ticket.notification_ids.filtered(lambda mail: mail.jadt_notice == 'staff_reply')
        self.assertEqual(notice.email_to, partner.email)
        partner.email = False
        notice.send()
        self.assertEqual(notice.state, 'cancel')

    def test_intake_assignment_and_both_reply_directions(self):
        ticket = self._ticket()
        ack = ticket.notification_ids
        self.assertEqual(ack.state, 'outgoing')
        self.assertEqual(ack.email_to, ticket.email)
        self.assertFalse(ack.recipient_ids)
        self.assertEqual(ack.record_company_id, self.company)
        self.assertNotIn(ticket.subject, ack.subject)
        self.assertNotIn('private-message', ack.body_html)
        ticket.with_user(self.staff).action_take()
        self.env['jadt.request.compose'].with_user(self.staff).create({
            'request_id': ticket.id, 'body': 'Bản trả lời <b>đã duyệt</b>',
        }).action_send()
        ticket._add_customer_reply('Khách đã nhận', [])
        mails = {mail.jadt_notice: mail for mail in ticket.notification_ids}
        self.assertEqual(len(ticket.notification_ids), 4)
        self.assertEqual(mails['assignment'].email_to, self.staff.email)
        self.assertEqual(mails['customer_reply'].email_to, self.staff.email)
        self.assertEqual(mails['staff_reply'].email_to, ticket.email)
        self.assertIn('Bản trả lời', mails['staff_reply'].body_html)
        self.assertNotIn('<b>đã duyệt</b>', mails['staff_reply'].body_html)

    def test_retry_both_queue_and_delivery_failure(self):
        with patch.object(type(self.env['mail.template']), 'send_mail', side_effect=UserError('Queue error')):
            ticket = self._ticket()
        self.assertTrue(ticket.delivery_failed)
        self.assertFalse(ticket.notification_ids)
        ticket.with_user(self.staff).action_retry_notifications()
        self.assertEqual(ticket.notification_ids.state, 'outgoing')
        self.assertFalse(ticket.delivery_failed)
        ticket.notification_ids.state = 'exception'
        another = self._ticket()
        another.notification_ids.state = 'exception'
        self.assertTrue(ticket.delivery_failed)
        ticket.with_user(self.staff).action_retry_notifications()
        ticket.with_user(self.staff).action_retry_notifications()
        self.assertEqual(len(ticket.notification_ids), 1)
        self.assertEqual(ticket.notification_ids.state, 'outgoing')
        self.assertEqual(another.notification_ids.state, 'exception')

    def test_overdue_once_per_response_deadline(self):
        expired = fields.Datetime.now() - timedelta(hours=1)
        ticket = self._ticket(deadline=expired, user_id=self.staff.id)
        closed = self._ticket(deadline=expired, user_id=self.staff.id, state='done')
        future = self._ticket(user_id=self.staff.id)
        self.env['jadt.request']._cron_remind_overdue()
        self.env['jadt.request']._cron_remind_overdue()
        reminders = (ticket | closed | future).notification_ids.filtered(lambda mail: mail.jadt_notice == 'overdue')
        self.assertEqual(len(reminders), 1)
        self.assertEqual(reminders.jadt_request_id, ticket)
        self.assertEqual(reminders.email_to, self.staff.email)
        reminders.state = 'exception'
        ticket.state = 'waiting'
        ticket.with_user(self.staff).action_retry_notifications()
        self.assertEqual(reminders.state, 'cancel')
        ticket._add_customer_reply('Trao đổi tiếp', [])
        ticket.deadline = fields.Datetime.now() - timedelta(minutes=5)
        self.env['jadt.request']._cron_remind_overdue()
        fresh = (ticket.notification_ids - reminders).filtered(lambda mail: mail.jadt_notice == 'overdue')
        self.assertEqual(fresh.state, 'outgoing')
