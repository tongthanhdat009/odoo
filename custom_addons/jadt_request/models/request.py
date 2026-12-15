from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError


REQUEST_KINDS = [
    ('contact', 'Liên hệ'), ('consult', 'Tư vấn'), ('demo', 'Yêu cầu demo'), ('feedback', 'Góp ý riêng'),
]
TOPICS = [
    ('orders', 'Đơn trùng'), ('stock', 'Tồn kho'), ('payment', 'Đối soát'),
    ('demo', 'Demo'), ('feedback', 'Góp ý'), ('other', 'Khác'),
]


class JadtRequest(models.Model):
    _name = 'jadt.request'
    _description = 'Yêu cầu JADT'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'priority desc, deadline, id'
    _check_company_auto = True

    name = fields.Char('Mã yêu cầu', required=True, readonly=True, copy=False)
    website_id = fields.Many2one('website', required=True, readonly=True, ondelete='restrict', check_company=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, index=True, ondelete='restrict')
    partner_id = fields.Many2one('res.partner', 'Liên hệ đã xác minh', check_company=True, tracking=True, ondelete='restrict')
    contact_name = fields.Char('Họ tên', required=True, readonly=True)
    email = fields.Char('Email', required=True, readonly=True)
    phone = fields.Char('Điện thoại', readonly=True)
    company_name = fields.Char('Đơn vị của khách', readonly=True)
    subject = fields.Char('Chủ đề', required=True, readonly=True)
    description = fields.Text('Nội dung ban đầu', required=True, readonly=True)
    kind = fields.Selection(REQUEST_KINDS, 'Loại yêu cầu', required=True, readonly=True, index=True)
    topic = fields.Selection(TOPICS, 'Nhu cầu', required=True, default='other', tracking=True)
    submission_key = fields.Char(copy=False, groups='base.group_system')
    submission_hash = fields.Char(copy=False, groups='base.group_system')
    state = fields.Selection([
        ('new', 'Mới tiếp nhận'), ('progress', 'Đang xử lý'),
        ('waiting', 'Chờ khách hàng'), ('done', 'Hoàn tất'),
    ], 'Trạng thái', default='new', group_expand=True, tracking=True, required=True, index=True)
    priority = fields.Selection([('0', 'Thường'), ('1', 'Ưu tiên'), ('2', 'Khẩn')],
                                'Ưu tiên', default='0', required=True, tracking=True)
    user_id = fields.Many2one('res.users', 'Phụ trách', domain=[('share', '=', False)],
                              check_company=True, tracking=True, index=True)
    deadline = fields.Datetime('Hạn phản hồi', required=True, tracking=True, index=True,
                               default=lambda self: fields.Datetime.now() + timedelta(days=1))
    first_response_at = fields.Datetime('Phản hồi đầu tiên', readonly=True)
    closed_at = fields.Datetime('Hoàn tất lúc', readonly=True)
    reply_ids = fields.One2many('jadt.request.reply', 'request_id', string='Trao đổi', readonly=True)
    rating = fields.Integer('Điểm hài lòng', readonly=True, aggregator='avg')
    rating_comment = fields.Text('Nhận xét', readonly=True)

    _unique_reference = models.Constraint('UNIQUE(name)', 'Mã yêu cầu đã tồn tại.')
    _unique_submission = models.Constraint('UNIQUE(website_id, submission_key)', 'Yêu cầu đã được tiếp nhận.')

    @api.model
    def _can_assign(self, user, company, kind):
        group = 'group_request_feedback' if kind == 'feedback' else 'group_request_user'
        return (user.active and not user.share and company in user.company_ids
                and user.has_group('jadt_request.' + group))

    @api.constrains('user_id', 'kind', 'company_id')
    def _valid_assignee(self):
        for ticket in self.filtered('user_id'):
            if not self._can_assign(ticket.user_id.sudo(), ticket.company_id, ticket.kind):
                raise ValidationError(_('Người phụ trách cần có quyền xử lý loại yêu cầu này.'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals['name'] = self.env.ref('jadt_request.sequence_request').next_by_id()
        tickets = super(JadtRequest, self.with_context(mail_create_nosubscribe=True)).create(vals_list)
        if not self.env.context.get('jadt_skip_notify'):
            for ticket in tickets:
                ticket._notify_intake()
        return tickets

    def _check_staff(self):
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group('jadt_request.group_request_user'):
            raise AccessError(_('Bạn không có quyền tiếp nhận yêu cầu.'))
        self.check_access('write')

    def _lock_request(self):
        self._check_staff()
        self.lock_for_update()
        self.invalidate_recordset()

    def write(self, vals):
        protected = {'name', 'company_id', 'website_id', 'kind', 'submission_key', 'submission_hash',
                     'email', 'contact_name', 'phone', 'company_name', 'subject', 'description', 'rating',
                     'rating_comment', 'reply_ids', 'closed_at', 'first_response_at',
                     'ai_topic', 'ai_summary', 'ai_draft', 'ai_source'}
        if not self.env.su and protected.intersection(vals):
            raise AccessError(_('Không thể ghi đè dữ liệu gốc hoặc lịch sử của phiếu.'))
        if 'partner_id' in vals and not self.env.su:
            if not self.env.user.has_group('jadt_request.group_request_manager') or any(self.mapped('partner_id')):
                raise AccessError(_('Chỉ quản lý được liên kết khách đã xác minh cho phiếu chưa có chủ sở hữu.'))
        changed = self.filtered(lambda t: t.user_id.id != vals['user_id']) if 'user_id' in vals else self.browse()
        if 'state' in vals:
            vals = dict(vals, closed_at=fields.Datetime.now() if vals['state'] == 'done' else False)
        result = super().write(vals)
        changed._cancel_pending_staff_notices()
        if not self.env.context.get('jadt_skip_notify'):
            for ticket in changed.filtered('user_id'):
                ticket._notify_assignment()
        return result

    def action_take(self):
        self._lock_request()
        if self.state == 'done' or self.user_id:
            raise UserError(_('Yêu cầu đã hoàn tất hoặc đã có người phụ trách.'))
        self.write({'user_id': self.env.uid, 'state': 'progress'})

    def action_compose(self):
        self._check_staff()
        return {
            'name': _('Phản hồi khách hàng'), 'type': 'ir.actions.act_window',
            'res_model': 'jadt.request.compose', 'view_mode': 'form', 'target': 'new',
            'context': {'default_request_id': self.id},
        }

    def _add_customer_reply(self, body, attachments):
        self.ensure_one()
        self.lock_for_update()
        self.invalidate_recordset()
        if self.state == 'done':
            raise UserError(_('Phiếu đã đóng.'))
        reply = self.env['jadt.request.reply'].sudo().create({
            'request_id': self.id, 'body': body.strip(), 'from_customer': True,
        })
        if attachments:
            docs = self.env['ir.attachment'].sudo().create([{
                'name': name, 'raw': data, 'res_model': reply._name, 'res_id': reply.id,
                'company_id': self.company_id.id, 'public': False,
            } for name, data in attachments])
            reply.attachment_ids = docs
        self.write({'state': 'progress', 'deadline': fields.Datetime.now() + timedelta(days=1)})
        if not self.env.context.get('jadt_skip_notify'):
            self._notify_reply(reply)
        return reply

    def _rate(self, score, comment):
        self.ensure_one()
        self.lock_for_update()
        self.invalidate_recordset()
        if self.state != 'done' or self.rating or score not in range(1, 6):
            raise UserError(_('Chỉ được đánh giá một lần sau khi yêu cầu hoàn tất.'))
        self.write({'rating': score, 'rating_comment': comment})


class JadtReply(models.Model):
    _name = 'jadt.request.reply'
    _description = 'Trao đổi với khách hàng'
    _order = 'create_date, id'

    request_id = fields.Many2one('jadt.request', required=True, index=True, ondelete='cascade')
    body = fields.Text('Nội dung')
    from_customer = fields.Boolean('Từ khách hàng')
    attachment_ids = fields.Many2many('ir.attachment', string='Tài liệu')


class JadtCompose(models.TransientModel):
    _name = 'jadt.request.compose'
    _description = 'Phản hồi khách hàng'

    request_id = fields.Many2one('jadt.request', required=True, readonly=True)
    body = fields.Text('Nội dung gửi khách', required=True)

    def action_send(self):
        self.ensure_one()
        ticket = self.request_id
        ticket._lock_request()
        body = self.body.strip()
        if ticket.state == 'done' or not body or len(body) > 5000:
            raise UserError(_('Hãy kiểm tra trạng thái phiếu và nhập từ 1 đến 5.000 ký tự.'))
        reply = self.env['jadt.request.reply'].sudo().create({'request_id': ticket.id, 'body': body})
        vals = {'state': 'waiting'}
        if not ticket.first_response_at:
            vals['first_response_at'] = fields.Datetime.now()
        if not ticket.user_id:
            vals['user_id'] = self.env.uid
        ticket.sudo().write(vals)
        if not self.env.context.get('jadt_skip_notify'):
            ticket._notify_reply(reply)
        return {'type': 'ir.actions.act_window_close'}
