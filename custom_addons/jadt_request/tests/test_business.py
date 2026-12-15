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
        cls.staff.write({'email': 'staff@jadt.example.com', 'notification_type': 'email'})
        cls.team = cls.env['crm.team'].create({
            'name': 'JADT', 'use_opportunities': True, 'company_id': cls.company.id,
        })
        cls.website.write({'crm_default_team_id': cls.team.id, 'crm_default_user_id': cls.staff.id})
        cls.intake_only = new_test_user(
            cls.env, login='intake-only', groups='jadt_request.group_request_user', email=cls.staff.email,
        )
        cls.other_company = cls.env['res.company'].create({'name': 'JADT other'})

    def setUp(self):
        super().setUp()
        direct_send = patch.object(type(self.env['ir.mail_server']), '_connect__')
        send = direct_send.start()
        self.addCleanup(direct_send.stop)
        self.addCleanup(send.assert_not_called)

    def _ticket(self, *, as_public=False, **values):
        tickets = self.env['jadt.request']
        if as_public:
            tickets = tickets.with_user(self.website.user_id).sudo().with_company(self.company)
        return tickets.create({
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

    def _assert_inbox(self, ticket, recipient, labels):
        notifications = self.env['mail.notification'].search([
            ('mail_message_id.model', '=', ticket._name), ('mail_message_id.res_id', '=', ticket.id),
            ('mail_message_id.message_type', '=', 'user_notification'),
        ], order='id')
        self.assertRecordValues(notifications, [{
            'res_partner_id': recipient.partner_id.id, 'notification_type': 'inbox', 'is_read': False,
        } for _ in labels])
        self.assertEqual(notifications.mapped('mail_message_id.subject'), [
            f'{label} · {ticket.name}' for label in labels
        ])
        for message in notifications.mail_message_id:
            self.assertNotIn('private-message', message.body)
            self.assertNotIn('Private customer reply', message.body)

    def test_public_intake_with_inbox_assignee_without_email(self):
        self.staff.write({'email': False, 'notification_type': 'inbox'})
        ticket = self._ticket(as_public=True, user_id=self.website.crm_default_user_id.id)
        self.assertFalse(ticket.delivery_failed, ticket.delivery_summary)
        ticket._add_customer_reply('Private customer reply', [])
        ticket.deadline = fields.Datetime.now() - timedelta(minutes=5)
        self.env['jadt.request']._cron_remind_overdue()
        self.env['jadt.request']._cron_remind_overdue()

        self.assertFalse(ticket.delivery_failed, ticket.delivery_summary)
        self.assertRecordValues(self.env['mail.mail'].search([
            ('model', '=', ticket._name), ('res_id', '=', ticket.id),
        ]), [{'jadt_notice': 'ack', 'state': 'outgoing', 'email_to': ticket.email}])
        self._assert_inbox(ticket, self.staff, [
            'Phân công xử lý', 'Phản hồi của khách', 'Quá hạn phản hồi',
        ])

    def test_pending_staff_mail_follows_assignee_to_inbox_once(self):
        ticket = self._ticket(user_id=self.staff.id)
        assignment = ticket.notification_ids.filtered(lambda mail: mail.jadt_notice == 'assignment')
        ticket._add_customer_reply('Private customer reply', [])
        reply = ticket.notification_ids.filtered(lambda mail: mail.jadt_notice == 'customer_reply')
        reply.state = 'exception'
        self.staff.write({'email': False, 'notification_type': 'inbox'})

        assignment.send()
        assignment.send()
        ticket.with_user(self.staff).action_retry_notifications()
        ticket.with_user(self.staff).action_retry_notifications()

        self.assertEqual(assignment.state, 'cancel')
        self.assertEqual(reply.state, 'cancel')
        self.assertFalse(ticket.delivery_failed)
        self._assert_inbox(ticket, self.staff, ['Phân công xử lý', 'Phản hồi của khách'])

    def test_superseded_assignment_cannot_follow_shared_email_to_new_owner(self):
        ticket = self._ticket(user_id=self.staff.id)
        assignment = ticket.notification_ids.filtered(lambda mail: mail.jadt_notice == 'assignment')
        ticket._add_customer_reply('Private customer reply', [])
        reply = ticket.notification_ids.filtered(lambda mail: mail.jadt_notice == 'customer_reply')
        reply.state = 'exception'
        self.intake_only.notification_type = 'inbox'
        ticket.user_id = self.intake_only
        self.assertEqual(assignment.state, 'cancel')
        self.assertEqual(reply.state, 'cancel')
        self.assertEqual(ticket.notification_ids.filtered(lambda mail: mail.jadt_notice == 'ack').state, 'outgoing')
        assignment.send()
        self._assert_inbox(ticket, self.intake_only, ['Phân công xử lý'])

    def test_legacy_mail_can_retry_inbox_delivery_at_same_address(self):
        ticket = self._ticket(user_id=self.staff.id)
        assignment = ticket.notification_ids.filtered(lambda mail: mail.jadt_notice == 'assignment')
        assignment.jadt_assignee_id = False
        self.staff.notification_type = 'inbox'
        with patch.object(type(ticket), 'message_notify', side_effect=UserError('Inbox error')):
            assignment.send()
        self.assertTrue(ticket.delivery_failed)
        self.assertEqual(assignment.state, 'exception')
        ticket.with_user(self.staff).action_retry_notifications()
        self.assertFalse(ticket.delivery_failed)
        self.assertEqual(assignment.state, 'cancel')
        self._assert_inbox(ticket, self.staff, ['Phân công xử lý'])

    def test_inbox_retry_after_interrupted_assignment(self):
        self.staff.write({'email': False, 'notification_type': 'inbox'})
        with patch.object(type(self.env['jadt.request']), 'message_notify', side_effect=UserError('Inbox error')):
            ticket = self._ticket(as_public=True, user_id=self.staff.id)
        self.assertTrue(ticket.delivery_failed)
        ticket.with_user(self.staff).action_retry_notifications()
        ticket.with_user(self.staff).action_retry_notifications()
        self.assertFalse(ticket.delivery_failed)
        self._assert_inbox(ticket, self.staff, ['Phân công xử lý'])

    def test_reassignment_supersedes_failed_inbox_notice(self):
        self.staff.notification_type = 'inbox'
        self.intake_only.notification_type = 'inbox'
        with patch.object(type(self.env['jadt.request']), 'message_notify', side_effect=UserError('Inbox error')):
            ticket = self._ticket(user_id=self.staff.id)
        self.assertTrue(ticket.delivery_failed)
        ticket.with_user(self.staff).write({'user_id': self.intake_only.id})
        self.assertFalse(ticket.delivery_failed)
        self._assert_inbox(ticket, self.intake_only, ['Phân công xử lý'])
        ticket.with_user(self.staff).write({'user_id': self.staff.id})
        ticket.with_user(self.staff).action_retry_notifications()
        ticket.with_user(self.staff).action_retry_notifications()
        self.assertFalse(ticket.delivery_failed)
        notifications = self.env['mail.notification'].search([
            ('mail_message_id.model', '=', ticket._name), ('mail_message_id.res_id', '=', ticket.id),
            ('notification_type', '=', 'inbox'),
        ], order='id')
        self.assertEqual([item.res_partner_id for item in notifications], [
            self.intake_only.partner_id, self.staff.partner_id,
        ])

    def test_failed_staff_mails_reach_inbox_in_creation_order(self):
        ticket = self._ticket(user_id=self.staff.id)
        ticket._add_customer_reply('Private customer reply', [])
        ticket.notification_ids.filtered(lambda mail: mail.jadt_notice != 'ack').write({'state': 'exception'})
        self.staff.notification_type = 'inbox'
        ticket.with_user(self.staff).action_retry_notifications()
        self._assert_inbox(ticket, self.staff, ['Phân công xử lý', 'Phản hồi của khách'])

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
