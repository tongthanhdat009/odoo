# Part of Odoo. See LICENSE file for full copyright and licensing details.


from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

# Fields an approved suggestion may write. Closed allowlist: product
# marketing text and names only. Nothing financial, no stock, no orders.
SUGGESTION_ALLOWLIST = {
    'product.product': ('name', 'description_sale'),
}
SUGGESTION_KINDS = [
    ('description', 'Description'),
    ('translation', 'Translation'),
    ('sku_map', 'SKU Map Proposal'),
    ('error_summary', 'Error Summary'),
    ('answer', 'Catalog Answer'),
    ('approval', 'Approval Request'),
]


class ChannelAiSuggestion(models.Model):
    """Human-gated LLM output. The model never writes business records:
    suggestions sit in draft until a user approves and applies them, and the
    target is re-checked for staleness at apply time."""
    _name = 'channel.ai.suggestion'
    _description = 'Channel AI suggestion'
    _order = 'create_date desc'

    channel_id = fields.Many2one(
        comodel_name='sale.channel', required=True, index=True, ondelete='cascade')
    kind = fields.Selection(selection=SUGGESTION_KINDS, required=True, index=True)
    target_model = fields.Char(required=True)
    target_res_id = fields.Integer(required=True)
    target_field = fields.Char(required=True)
    content = fields.Text(required=True)
    source = fields.Char(help='Where the evidence came from (catalog SKU, doc id).')
    model_name = fields.Char()
    model_version = fields.Char()
    target_write_date = fields.Datetime(
        help='Record write_date at suggestion time; mismatch means stale.')
    state = fields.Selection(
        [('draft', 'Draft'), ('approved', 'Approved'), ('applied', 'Applied'),
         ('rejected', 'Rejected'), ('stale', 'Stale')],
        default='draft', required=True, index=True)
    approved_by = fields.Many2one(comodel_name='res.users', ondelete='set null')
    approval_snapshot = fields.Char(readonly=True, copy=False)

    def write(self, vals):
        if not self.env.su and ('kind' in vals or self.filtered(lambda rec: rec.kind == 'approval')):
            raise AccessError(self.env._('Hãy dùng thao tác duyệt hoặc từ chối đơn.'))
        return super().write(vals)

    @api.model
    def _validate_target(self, model_name, field_name):
        allowed = SUGGESTION_ALLOWLIST.get(model_name, ())
        if field_name not in allowed:
            raise UserError(
                _('Field %s.%s is not appliable by AI.') % (model_name, field_name))

    def action_hub_order(self):
        self.ensure_one()
        self.check_access('read')
        if self.kind != 'approval' or self.target_model != 'sale.order':
            raise UserError(self.env._('Chỉ mở được yêu cầu duyệt đơn.'))
        order = self.env['sale.order'].search([
            ('id', '=', self.target_res_id), ('channel_id', '=', self.channel_id.id),
            ('company_id', '=', self.channel_id.company_id.id),
        ], limit=1)
        if not order:
            raise UserError(self.env._('Đơn không còn thuộc kênh này.'))
        return order.get_formview_action()

    def action_refresh_approval(self):
        from .channel_job import _check_confirm_approval

        self.ensure_one()
        self.check_access('write')
        self.action_hub_order()
        order = self.env['sale.order'].browse(self.target_res_id)
        if order.state not in ('draft', 'sent'):
            raise UserError(self.env._('Đơn không còn chờ xác nhận.'))
        _check_confirm_approval(self.env, self.channel_id, order)
        if self.approval_snapshot != order._approval_snapshot():
            self.sudo().write({'state': 'stale'})
        return True

    def action_approve(self):
        self.check_access('write')
        self.lock_for_update()
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only drafts can be approved.'))
            if rec.kind == 'approval':
                rec.action_hub_order()
                order = self.env['sale.order'].browse(rec.target_res_id)
                if (rec.source != 'agent-guard' or order.state not in ('draft', 'sent')
                        or rec.approval_snapshot != order._approval_snapshot()):
                    raise UserError(self.env._('Đơn đã thay đổi. Hãy yêu cầu duyệt lại.'))
            else:
                rec._validate_target(rec.target_model, rec.target_field)
            rec.sudo().write({'state': 'approved', 'approved_by': self.env.uid})

    def action_reject(self):
        self.check_access('write')
        self.lock_for_update()
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only drafts can be rejected.'))
            rec.sudo().state = 'rejected'

    def action_apply(self):
        self.check_access('write')
        self.lock_for_update()
        for rec in self:
            if rec.kind == 'approval':
                raise UserError(_('Approval requests are not applied to fields.'))
            if rec.state != 'approved':
                raise UserError(_('Approve before applying.'))
            rec._validate_target(rec.target_model, rec.target_field)
            record = self.env[rec.target_model].sudo().browse(rec.target_res_id)
            if not record.exists():
                rec.state = 'stale'
                continue
            # Flush same-transaction writes, then re-read: without this the
            # cached write_date predates a concurrent in-txn edit (Odoo 19
            # defers write flushing; raw reads show the same staleness).
            self.env.flush_all()
            record.invalidate_recordset(['write_date'])
            # Compare full datetimes (not second-truncated strings): any
            # concurrent write, however fast, marks the suggestion stale.
            if record.write_date != rec.target_write_date:
                rec.state = 'stale'
                continue
            record.write({rec.target_field: rec.content or False})
            rec.state = 'applied'

    @api.model
    def create_suggestion(self, channel, kind, target_model, target_res_id,
                          target_field, content, source='', model_name='',
                          model_version=''):
        if not self.env.su:
            raise AccessError(self.env._('Chỉ dịch vụ kênh được tạo đề xuất.'))
        kinds = {k for k, _ in SUGGESTION_KINDS}
        if kind not in kinds:
            raise UserError(_('Unknown suggestion kind: %s') % kind)
        if kind != 'approval':
            self._validate_target(target_model, target_field)
        record = self.env[target_model].sudo().browse(int(target_res_id))
        if not record.exists() or (record.company_id and record.company_id != channel.company_id):
            raise UserError(_('Target record not found.'))
        return self.sudo().create({
            'channel_id': channel.id,
            'kind': kind,
            'state': 'draft',
            'approved_by': False,
            'target_model': target_model,
            'target_res_id': record.id,
            'target_field': target_field,
            'content': (content or '')[:4000],
            'source': (source or '')[:256],
            'model_name': (model_name or '')[:128],
            'model_version': (model_version or '')[:64],
            'target_write_date': record.write_date,
            'approval_snapshot': record._approval_snapshot() if kind == 'approval' else False,
        })
