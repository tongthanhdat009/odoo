# Part of Odoo. See LICENSE file for full copyright and licensing details.

import logging

from odoo import Command, api, fields, models, tools
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

_NOTICES = {
    'ack': 'Tiếp nhận yêu cầu',
    'assignment': 'Phân công xử lý',
    'staff_reply': 'Phản hồi của nhân viên',
    'customer_reply': 'Phản hồi của khách',
    'demo': 'Xác nhận lịch demo',
    'overdue': 'Quá hạn phản hồi',
}
_STAFF_NOTICES = {'assignment', 'customer_reply', 'overdue'}
_MAIL_STATES = {
    'outgoing': 'Đang chờ gửi', 'sent': 'Đã gửi', 'exception': 'Gửi lỗi',
    'cancel': 'Đã hủy', 'received': 'Đã nhận',
}


class MailMail(models.Model):
    _inherit = 'mail.mail'

    jadt_request_id = fields.Many2one('jadt.request', copy=False, index='btree_not_null')
    jadt_notice = fields.Selection(list(_NOTICES.items()), copy=False)

    def _is_stale_request_notice(self):
        if not self.jadt_notice or self.state != 'outgoing':
            return False
        ticket = self.jadt_request_id.sudo()
        return (
            not ticket or self.model != ticket._name or self.res_id != ticket.id
            or self.record_company_id != ticket.company_id
            or self.email_to != ticket._notice_recipient(self.jadt_notice)
            or not ticket._notice_still_relevant(self.jadt_notice)
        )

    def send(self, auto_commit=False, raise_exception=False, post_send_callback=None):
        stale = self.filtered(lambda mail: mail._is_stale_request_notice())
        if stale:
            stale.cancel()
        return super(MailMail, self - stale).send(
            auto_commit=auto_commit, raise_exception=raise_exception, post_send_callback=post_send_callback,
        )


class JadtRequestBusiness(models.Model):
    _inherit = 'jadt.request'

    lead_id = fields.Many2one(
        'crm.lead', string='Cơ hội', readonly=True, copy=False, check_company=True, index='btree_not_null',
    )
    demo_start = fields.Datetime(string='Bắt đầu', copy=False)
    demo_stop = fields.Datetime(string='Kết thúc', copy=False)
    event_id = fields.Many2one('calendar.event', string='Lịch demo', readonly=True, copy=False)
    notification_ids = fields.One2many(
        'mail.mail', 'jadt_request_id', readonly=True, groups='base.group_system',
    )
    unqueued_notices = fields.Json(readonly=True, copy=False, groups='base.group_system')
    overdue_notified = fields.Boolean(
        compute='_reset_overdue_reminder', store=True, copy=False, groups='base.group_system',
    )
    delivery_summary = fields.Text(string='Lịch sử email', compute='_compute_delivery')
    delivery_failed = fields.Boolean(string='Có email lỗi', compute='_compute_delivery')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('lead_id') or vals.get('event_id'):
                raise ValidationError('Hãy tạo cơ hội và đặt lịch từ yêu cầu đã tiếp nhận.')
            vals.update(lead_id=False, event_id=False)
        tickets = self.with_context(mail_notify_force_send=False, mail_auto_subscribe_no_notify=True)
        return super(JadtRequestBusiness, tickets).create(vals_list)

    def write(self, vals):
        if {'lead_id', 'event_id'} & vals.keys():
            raise AccessError('Hãy dùng thao tác tạo cơ hội hoặc đặt lịch demo.')
        if {'demo_start', 'demo_stop'} & vals.keys() and self.filtered('event_id'):
            raise UserError('Hãy chỉnh sửa cuộc hẹn đã đặt trong ứng dụng Lịch.')
        tickets = self.with_context(mail_notify_force_send=False, mail_auto_subscribe_no_notify=True)
        return super(JadtRequestBusiness, tickets).write(vals)

    def _sales_request(self):
        self._lock_request()
        if self.kind == 'feedback':
            raise UserError('Góp ý được xử lý riêng trong mục phản hồi.')
        if not self.env.user.has_group('sales_team.group_sale_salesman'):
            raise AccessError('Bạn cần quyền bán hàng để xử lý cơ hội.')
        if self.lead_id:
            self.lead_id.check_access('read')
            if self.lead_id.company_id != self.company_id:
                raise UserError('Cơ hội và yêu cầu phải thuộc cùng công ty.')
        return self.with_context(
            {}, allowed_company_ids=[self.company_id.id], lang=self.env.lang,
            mail_notify_force_send=False, mail_auto_subscribe_no_notify=True,
        )

    def action_create_lead(self):
        ticket = self._sales_request()
        if ticket.lead_id:
            return ticket.lead_id.get_formview_action()
        if ticket.state == 'done':
            raise UserError('Yêu cầu đã hoàn tất.')
        user = ticket.user_id or ticket.website_id.crm_default_user_id or ticket.env.user
        if (not user.active or user.share or ticket.company_id not in user.company_ids
                or not user.has_group('sales_team.group_sale_salesman')):
            raise UserError('Hãy phân công nhân viên bán hàng có quyền tại công ty của yêu cầu.')
        team = ticket.website_id.crm_default_team_id or ticket.env['crm.team']._get_default_team_id(
            user_id=user.id, domain=[('use_opportunities', '=', True)],
        )
        if (not team.active or not team.use_opportunities
                or (team.company_id and team.company_id != ticket.company_id)):
            raise UserError('Hãy cấu hình đội bán hàng có quy trình cơ hội cho website của công ty.')
        values = {
            'type': 'opportunity',
            'name': f'{ticket.name} · {ticket.subject}',
            'description': tools.plaintext2html(ticket.description),
            'company_id': ticket.company_id.id,
            'user_id': user.id,
            'team_id': team.id,
            'partner_id': ticket.partner_id.id,
            'contact_name': ticket.contact_name,
            'partner_name': ticket.company_name,
        }
        # CRM inverses write phone and email back to a linked contact.
        if not ticket.partner_id:
            values.update(email_from=ticket.email, phone=ticket.phone)
        lead = ticket.env['crm.lead'].create(values)
        super(JadtRequestBusiness, ticket).write({'lead_id': lead.id})
        return lead.get_formview_action()

    def _open_opportunity(self):
        ticket = self._sales_request()
        lead = ticket.lead_id
        if not lead or not lead.active or lead.won_status != 'pending':
            raise UserError('Hãy chọn một yêu cầu có cơ hội đang mở.')
        lead.check_access('write')
        return lead

    def action_new_quotation(self):
        lead = self._open_opportunity()
        action = lead.action_sale_quotations_new()
        if not lead.partner_id:
            # sale_crm opens a partner selection wizard on the originating lead.
            action['context'] = {
                'active_model': lead._name, 'active_id': lead.id, 'active_ids': lead.ids,
                'allowed_company_ids': [lead.company_id.id],
            }
        return action

    def action_follow_up(self):
        lead = self._open_opportunity()
        return {
            'type': 'ir.actions.act_window', 'name': 'Lên lịch chăm sóc',
            'res_model': 'mail.activity.schedule', 'views': [(False, 'form')], 'target': 'new',
            'context': {
                'active_model': lead._name, 'active_id': lead.id, 'active_ids': lead.ids,
                'allowed_company_ids': [lead.company_id.id], 'mail_notify_force_send': False,
                'default_activity_user_id': lead.user_id.id or self.env.uid,
                'default_summary': f'Chăm sóc khách hàng · {self.name}',
            },
        }

    def action_schedule_demo(self):
        lead = self._open_opportunity()
        if self.event_id:
            return self.event_id.get_formview_action()
        if (not self.demo_start or not self.demo_stop or self.demo_start <= fields.Datetime.now()
                or self.demo_stop <= self.demo_start):
            raise UserError('Hãy chọn thời gian bắt đầu trong tương lai và kết thúc sau giờ bắt đầu.')
        organizer = lead.user_id or self.env.user
        if not organizer.active or organizer.share or self.company_id not in organizer.company_ids:
            raise UserError('Hãy kiểm tra nhân viên phụ trách cơ hội.')
        attendees = organizer.partner_id | self.partner_id
        event = lead.env['calendar.event'].with_context(
            no_mail_to_attendees=True, mail_activity_quick_update=True, skip_contact_description=True,
        ).create({
            'name': f'Demo JADT · {self.name}',
            'start': self.demo_start,
            'stop': self.demo_stop,
            'user_id': organizer.id,
            'partner_ids': [Command.set(attendees.ids)],
            'privacy': 'private',
            'opportunity_id': lead.id,
            'res_model_id': self.env['ir.model']._get_id('crm.lead'),
            'res_id': lead.id,
        })
        super(JadtRequestBusiness, self).write({'event_id': event.id})
        self._queue_notice('demo')
        return self.event_id.get_formview_action()

    def _notify_intake(self):
        self._queue_notice('ack')
        self._notify_assignment()

    def _notify_assignment(self):
        if self.user_id:
            self._queue_notice('assignment')

    def _notify_reply(self, reply):
        if reply.from_customer and not self.user_id:
            return
        self._queue_notice('customer_reply' if reply.from_customer else 'staff_reply', reply.id)

    def _notice_recipient(self, notice):
        if notice in _STAFF_NOTICES:
            user = self.user_id
            if not self._can_assign(user, self.company_id, self.kind):
                return False
            return tools.email_normalize(user.email)
        return tools.email_normalize(self.partner_id.email if self.partner_id else self.email)

    def _queue_notice(self, notice, reply_id=False):
        self.ensure_one()
        ticket = self.sudo().with_context({}, allowed_company_ids=[self.company_id.id])
        try:
            with self.env.cr.savepoint():
                recipient = ticket._notice_recipient(notice)
                company = ticket.company_id
                sender = company.email_formatted or company.default_from_email
                if not sender or not recipient or company != ticket.website_id.company_id:
                    raise UserError('Kiểm tra địa chỉ email của công ty và người nhận.')
                body = ''
                if notice == 'staff_reply':
                    reply = ticket.env['jadt.request.reply'].browse(reply_id).exists()
                    if not reply or reply.request_id != ticket or reply.from_customer:
                        raise UserError('Phản hồi không thuộc yêu cầu này.')
                    body = reply.body
                template = ticket.env.ref(f'jadt_request.mail_{notice}')
                template.with_context(jadt_body=body).send_mail(ticket.id, force_send=False, email_values={
                    'jadt_request_id': ticket.id,
                    'jadt_notice': notice,
                    'record_company_id': company.id,
                    'record_alias_domain_id': company.alias_domain_id.id,
                    'author_id': company.partner_id.id,
                    'email_from': sender,
                    'reply_to': sender,
                    'email_to': recipient,
                    'email_cc': False,
                    'recipient_ids': [],
                    'is_internal': True,
                    'auto_delete': False,
                })
        except Exception as error:
            _logger.warning('JADT could not queue %s for request %s (%s)', notice, self.id, type(error).__name__)
            job = [notice, reply_id]
            pending = ticket.unqueued_notices or []
            if job not in pending:
                ticket.unqueued_notices = pending + [job]

    def _linked_notifications(self):
        return self.sudo().notification_ids.filtered(
            lambda mail: mail.model == self._name and mail.res_id == self.id
            and mail.record_company_id == self.company_id and mail.jadt_notice
        )

    def _notice_still_relevant(self, notice):
        if notice == 'overdue':
            return self.state in ('new', 'progress') and self.deadline < fields.Datetime.now()
        if notice == 'demo':
            event = self.event_id
            return (
                event.active and event.opportunity_id == self.lead_id
                and event.start == self.demo_start and event.stop == self.demo_stop
                and event.start > fields.Datetime.now()
                and (not self.partner_id or self.partner_id in event.partner_ids)
            )
        return True

    @api.depends('notification_ids.state', 'unqueued_notices')
    def _compute_delivery(self):
        for ticket in self:
            pending = ticket.sudo().unqueued_notices or []
            mails = ticket._linked_notifications()
            lines = [f'{_NOTICES[notice]} · Lỗi tạo thư' for notice, _ in pending]
            lines.extend(f'{_NOTICES[mail.jadt_notice]} · {_MAIL_STATES[mail.state]}' for mail in mails)
            ticket.delivery_summary = '\n'.join(lines)
            ticket.delivery_failed = bool(pending or mails.filtered(lambda mail: mail.state == 'exception'))

    def action_retry_notifications(self):
        self._lock_request()
        ticket = self.sudo()
        failed = ticket._linked_notifications().filtered(lambda mail: mail.state == 'exception')
        for mail in failed:
            if (ticket._notice_still_relevant(mail.jadt_notice) and mail.email_to
                    and mail.email_to == ticket._notice_recipient(mail.jadt_notice)):
                mail.action_retry()
            else:
                mail.cancel()
        pending = ticket.unqueued_notices or []
        if pending:
            ticket.unqueued_notices = False
            for notice, reply_id in pending:
                if ticket._notice_still_relevant(notice):
                    ticket._queue_notice(notice, reply_id)
        return True

    @api.depends('deadline', 'user_id')
    def _reset_overdue_reminder(self):
        self.overdue_notified = False

    @api.model
    def _cron_remind_overdue(self):
        domain = [
            ('deadline', '<', fields.Datetime.now()), ('state', 'in', ['new', 'progress']),
            ('user_id', '!=', False), ('overdue_notified', '=', False),
        ]
        tickets = self.search(domain, order='deadline, id', limit=100)
        for ticket in tickets.try_lock_for_update().filtered_domain(domain):
            ticket._queue_notice('overdue')
            ticket.overdue_notified = True
