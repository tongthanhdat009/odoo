import hashlib
import json
import re
from uuid import uuid4

from psycopg2.errors import UniqueViolation
from werkzeug.exceptions import NotFound

from odoo import api, http, models, tools
from odoo.http import request


INTENTS = {
    'contact': ('contact', 'other', ''),
    'demo': ('demo', 'demo', 'Demo JADT'),
    'orders': ('consult', 'orders', 'Tư vấn chống trùng đơn'),
    'stock': ('consult', 'stock', 'Tư vấn đồng bộ tồn kho'),
    'payment': ('consult', 'payment', 'Tư vấn đối soát thanh toán'),
    'feedback': ('feedback', 'feedback', 'Góp ý về JADT'),
}


CONTACT_FIELDS = {
    'name': ('contact1', 'Họ và tên', 150),
    'phone': ('contact2', 'Số điện thoại', 40),
    'email_from': ('contact3', 'Email', 254),
    'company': ('contact4', 'Cửa hàng hoặc công ty', 200),
    'subject': ('contact5', 'Chủ đề', 200),
    'description': ('contact6', 'Nội dung', 5000),
}


class FormDefaults(models.AbstractModel):
    _name = 'jadt.form.defaults'
    _description = 'Giá trị khởi tạo biểu mẫu JADT'

    @api.model
    def _values(self, subject):
        intent = next((key for key, values in INTENTS.items() if values[2] == subject), 'contact')
        return {'intent': intent, 'token': uuid4().hex, 'limits': {
            name: limit for name, (_, _, limit) in CONTACT_FIELDS.items()
        }}


def _key(token):
    return tools.hmac(request.env(su=True), 'jadt.intake', (request.session.sid, request.env.uid, token))


def _accept(values):
    tickets = request.env['jadt.request'].sudo().with_company(request.website.company_id)
    domain = [('website_id', '=', request.website.id), ('submission_key', '=', values['submission_key'])]
    existing = tickets.search(domain, limit=1)
    if not existing:
        salesperson = request.website.sudo().crm_default_user_id
        if values['kind'] != 'feedback' and tickets._can_assign(salesperson, request.website.company_id, values['kind']):
            values['user_id'] = salesperson.id
        try:
            with tickets.env.cr.savepoint():
                return tickets.create(values).name
        except UniqueViolation as exc:
            if exc.diag.constraint_name != 'jadt_request_unique_submission':
                raise
            # Another transaction committed after this request's repeatable-read snapshot.
            with request.env.registry.cursor() as cr:
                existing = tickets.with_env(tickets.env(cr=cr)).search(domain, limit=1)
                return existing.name if existing.submission_hash == values['submission_hash'] else False
    return existing.name if existing.submission_hash == values['submission_hash'] else False


class Intake(http.Controller):
    @http.route('/website/form/jadt.request', auth='public', type='http', website=True,
                methods=['POST'], csrf=True, captcha='website_form', max_content_length=65536)
    def submit(self, **post):
        form = request.httprequest.form
        token = form.get('submission_token', '')
        intent = form.get('intent', '')
        if not re.fullmatch('[a-f0-9]{32}', token) or intent not in INTENTS:
            return request.make_json_response({'error': 'Vui lòng tải lại biểu mẫu.'})
        kind, topic, _label = INTENTS[intent]
        clean = {field: form.get(field, '').strip() for field in CONTACT_FIELDS}
        invalid = {field for field, value in clean.items() if (
            len(value) > CONTACT_FIELDS[field][2] or '\x00' in value or
            (field != 'description' and ('\r' in value or '\n' in value)) or
            (not value and field not in ('company', 'phone'))
        )}
        email = tools.email_normalize(clean['email_from'])
        if not email or email.casefold() != clean['email_from'].casefold():
            invalid.add('email_from')
        if invalid:
            errors = {element: label for name, (element, label, _) in CONTACT_FIELDS.items() if name in invalid}
            return request.make_json_response({
                'error': 'Vui lòng kiểm tra ' + ', '.join(errors.values()) + '.',
                'error_fields': dict.fromkeys(errors, True),
            })

        user = request.env.user
        partner = user.partner_id if not user._is_public() else None
        if partner and partner.company_id and partner.company_id != request.website.company_id:
            return request.make_json_response({'error': 'Tài khoản thuộc công ty khác. Vui lòng kiểm tra website.'})
        values = {
            'website_id': request.website.id, 'company_id': request.website.company_id.id,
            'partner_id': partner.id if partner else False,
            'kind': kind, 'topic': topic, 'subject': clean['subject'], 'description': clean['description'],
            'contact_name': clean['name'], 'email': email, 'company_name': clean['company'], 'phone': clean['phone'],
            'submission_key': _key(token),
        }
        values['submission_hash'] = hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
        reference = _accept(values)
        if not reference:
            return request.make_json_response({'error': 'Phiếu này đã được gửi. Vui lòng mở biểu mẫu mới.'})
        return request.make_json_response({'id': reference})

    @http.route('/yeu-cau/da-nhan/<string:token>', auth='public', type='http', website=True,
                methods=['GET'], sitemap=False)
    def receipt(self, token):
        ticket = request.env['jadt.request'].sudo().search([
            ('submission_key', '=', _key(token)), ('website_id', '=', request.website.id),
            ('company_id', '=', request.website.company_id.id),
        ], limit=1)
        if not ticket:
            raise NotFound()
        return request.render('jadt_request.receipt', {
            'reference': ticket.name, 'owned': ticket.partner_id == request.env.user.partner_id,
        }, headers=[('Cache-Control', 'private, no-store')])
