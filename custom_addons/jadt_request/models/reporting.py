from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError


class JadtReporting(models.Model):
    _inherit = 'jadt.request'

    response_hours = fields.Float(
        'Giờ đến phản hồi đầu', compute='_compute_response_hours', store=True, aggregator='avg',
    )
    outcome = fields.Selection(related='lead_id.won_status', string='Kết quả CRM', store=True)
    loss_reason_id = fields.Many2one(related='lead_id.lost_reason_id', string='Lý do mất cơ hội', store=True)

    @api.depends('first_response_at', 'create_date')
    def _compute_response_hours(self):
        for record in self:
            record.response_hours = (
                max(0, (record.first_response_at - record.create_date).total_seconds()) / 3600
                if record.first_response_at and record.create_date else False
            )

    @api.model
    def dashboard(self, days=30, grain='week'):
        if not self.env.user.has_group('jadt_request.group_request_manager'):
            raise AccessError(_('Chỉ quản lý JADT được xem tổng quan.'))
        if days not in (7, 30, 90, 365) or grain not in ('day', 'week', 'month'):
            raise ValidationError(_('Khoảng thời gian không hợp lệ.'))
        now = fields.Datetime.now()
        start = fields.Datetime.to_string(now - timedelta(days=days))
        period = [('create_date', '>=', start)]
        sales = period + [('kind', 'in', ['consult', 'demo'])]
        total = self.search_count(period)
        prospects = self.search_count(sales)
        won = self.search_count(sales + [('outcome', '=', 'won')])
        responded = period + [('first_response_at', '!=', False)]
        average, = self._read_group(responded, [], ['response_hours:avg'])[0]
        staff = self._read_group(period, ['user_id', 'state'], ['__count'])
        workload = {}
        for person, state, count in staff:
            row = workload.setdefault(person.id, {'name': person.name or _('Chưa phân công'), 'total': 0, 'done': 0})
            row['total'] += count
            if state == 'done':
                row['done'] += count
        for person, hours in self._read_group(responded, ['user_id'], ['response_hours:avg']):
            workload[person.id]['hours'] = round(hours, 2)

        def breakdown(field, domain):
            labels = dict(self._fields[field]._description_selection(self.env)) if field == 'topic' else {}
            counts = self._read_group(domain, [field], ['__count'], order='__count DESC')
            return [{
                'name': labels.get(item) if labels else item.display_name or _('Chưa ghi lý do'),
                'count': count,
            } for item, count in counts]

        timeline = self._read_group(period, [f'create_date:{grain}'], ['__count'])
        return {
            'period': period, 'total': total, 'prospects': prospects, 'won': won,
            'hours': None if average is False or average is None else round(average, 2),
            'overdue': self.search_count(period + [('deadline', '<', now), ('state', 'in', ['new', 'progress'])]),
            'staff': sorted(workload.values(), key=lambda row: -row['total']),
            'topics': breakdown('topic', period),
            'losses': breakdown('loss_reason_id', period + [('outcome', '=', 'lost')]),
            'timeline': [{'date': date.strftime('%m/%Y' if grain == 'month' else '%d/%m/%y'), 'count': count}
                         for date, count in timeline],
        }
