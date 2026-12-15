# Part of Odoo. See LICENSE file for full copyright and licensing details.

import re
from io import BytesIO
from unicodedata import normalize

from PIL import Image
from werkzeug.exceptions import NotFound

from odoo.addons.portal.controllers.portal import CustomerPortal, pager
from odoo.exceptions import UserError
from odoo.http import request, route
from odoo.tools import format_datetime
from odoo.tools.image import IMAGE_MAX_RESOLUTION


_REQUESTS_PER_PAGE = 12
_MAX_FILES = 3
_MAX_FILE_BYTES = 5 * 1024 * 1024
_MAX_BODY = 5000
_MAX_COMMENT = 1000
_PRIVATE_HEADERS = [('Cache-Control', 'private, no-store')]


def _valid_document(name, data):
    if not re.fullmatch(r'[\w(][\w ().,-]{0,149}\.(pdf|png|jpe?g)', name, re.IGNORECASE):
        return False
    extension = name.rsplit('.', 1)[1].lower()
    if extension == 'pdf':
        return data.startswith(b'%PDF-') and data.rstrip().endswith(b'%%EOF')
    image_format = 'PNG' if extension == 'png' else 'JPEG'
    try:
        with Image.open(BytesIO(data), formats=[image_format]) as image:
            if image.width * image.height > IMAGE_MAX_RESOLUTION:
                return False
            image.verify()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False
    return True


def _read_documents(files):
    uploads = [upload for upload in files if upload.filename]
    if len(uploads) > _MAX_FILES:
        raise ValueError('Mỗi phản hồi chỉ được gửi tối đa 3 tệp.')
    documents = []
    for upload in uploads:
        name = normalize('NFC', upload.filename.strip())
        data = upload.read(_MAX_FILE_BYTES + 1)
        if not data or len(data) > _MAX_FILE_BYTES:
            raise ValueError('Hãy chọn tệp có nội dung và dung lượng tối đa 5 MB.')
        if not _valid_document(name, data):
            raise ValueError('Hãy kiểm tra tên và nội dung tệp. JADT nhận tệp PDF, PNG hoặc JPEG.')
        documents.append((name, data))
    return documents


def _owner_domain():
    if request.website.company_id != request.env.company:
        raise NotFound()
    return [
        ('partner_id', '=', request.env.user.partner_id.id),
        ('website_id', '=', request.website.id),
        ('company_id', '=', request.env.company.id),
    ]


def _owned_request(request_id):
    ticket = request.env['jadt.request'].sudo().search(_owner_domain() + [('id', '=', request_id)], limit=1)
    if not ticket:
        raise NotFound()
    return ticket


def _reply_documents(reply):
    return reply.attachment_ids.filtered(
        lambda doc: doc.type == 'binary' and not doc.url and not doc.res_field
        and doc.res_model == reply._name and doc.res_id == reply.id
        and doc.company_id == reply.request_id.company_id
    )


def _appointment(ticket):
    event = ticket.event_id
    if not event.active or ticket.partner_id not in event.partner_ids:
        return None
    if event.allday:
        dates = event.start_date.strftime('%d/%m/%Y')
        if event.stop_date != event.start_date:
            dates += event.stop_date.strftime(' đến %d/%m/%Y')
        return f'Cả ngày {dates}'
    tz = request.env.user.tz or 'Asia/Ho_Chi_Minh'
    start = format_datetime(request.env, event.start, tz=tz, dt_format='HH:mm dd/MM/yyyy')
    stop = format_datetime(request.env, event.stop, tz=tz, dt_format='HH:mm dd/MM/yyyy')
    return f'{start} đến {stop} ({tz})'


def _quotations(ticket):
    orders = request.env['sale.order']
    if not ticket.lead_id or not orders.has_access('read'):
        return orders
    domain = [
        ('opportunity_id', '=', ticket.lead_id.id),
        ('partner_id', '=', ticket.partner_id.id),
        ('company_id', '=', ticket.company_id.id),
        ('state', '=', 'sent'),
    ]
    if 'website_id' in orders._fields:
        domain.append(('website_id', 'in', [False, ticket.website_id.id]))
    return orders.search(domain, order='date_order desc, id desc')


class JadtRequestPortal(CustomerPortal):

    @route(['/my/requests', '/my/requests/page/<int:page>'], type='http', auth='user',
           website=True, methods=['GET'], sitemap=False)
    def portal_requests(self, page=1, **kwargs):
        domain = _owner_domain()
        tickets = request.env['jadt.request'].sudo()
        pagination = pager('/my/requests', tickets.search_count(domain), page=page, step=_REQUESTS_PER_PAGE)
        values = self._prepare_portal_layout_values()
        values.update({
            'page_name': 'jadt_requests',
            'pager': pagination,
            'tickets': tickets.search(
                domain, order='create_date desc, id desc', limit=_REQUESTS_PER_PAGE, offset=pagination['offset'],
            ),
        })
        return request.render('jadt_request.portal_requests', values, headers=_PRIVATE_HEADERS)

    def _render_request(self, ticket, error=None, body='', comment=''):
        values = self._prepare_portal_layout_values()
        values.update({
            'page_name': 'jadt_request',
            'ticket': ticket,
            'appointment': _appointment(ticket),
            'quotations': _quotations(ticket),
            'documents': {reply.id: _reply_documents(reply) for reply in ticket.reply_ids},
            'error': error,
            'body': body,
            'comment': comment,
            'max_body': _MAX_BODY,
            'max_comment': _MAX_COMMENT,
        })
        return request.render(
            'jadt_request.portal_request', values, status=400 if error else 200, headers=_PRIVATE_HEADERS,
        )

    @route('/my/requests/<int:request_id>', type='http', auth='user', website=True, methods=['GET'], sitemap=False)
    def portal_request(self, request_id, **kwargs):
        return self._render_request(_owned_request(request_id))

    @route('/my/requests/<int:request_id>/reply', type='http', auth='user', website=True,
           methods=['POST'], csrf=True, max_content_length=_MAX_FILES * _MAX_FILE_BYTES + 65536)
    def portal_reply(self, request_id, **kwargs):
        ticket = _owned_request(request_id)
        if ticket.state == 'done':
            return self._render_request(ticket, 'Yêu cầu đã hoàn tất. Hãy gửi yêu cầu mới nếu cần hỗ trợ thêm.')
        body = request.httprequest.form.get('body', '').strip()
        if len(body) > _MAX_BODY or '\x00' in body:
            return self._render_request(ticket, 'Nội dung không hợp lệ hoặc dài quá 5.000 ký tự.')
        try:
            documents = _read_documents(request.httprequest.files.getlist('attachments'))
        except ValueError as exc:
            return self._render_request(ticket, str(exc), body=body)
        if not body and not documents:
            return self._render_request(ticket, 'Hãy nhập nội dung hoặc đính kèm tài liệu.')
        try:
            with request.env.cr.savepoint():
                ticket._add_customer_reply(body, documents)
        except UserError:
            return self._render_request(ticket, 'Chưa gửi được phản hồi. Vui lòng kiểm tra và thử lại.', body=body)
        return request.redirect(f'/my/requests/{ticket.id}#trao-doi')

    @route('/my/requests/<int:request_id>/documents/<int:document_id>', type='http', auth='user',
           website=True, methods=['GET'], sitemap=False)
    def portal_document(self, request_id, document_id, **kwargs):
        ticket = _owned_request(request_id)
        reply = ticket.env['jadt.request.reply'].search([
            ('request_id', '=', ticket.id), ('attachment_ids', 'in', [document_id]),
        ], limit=1)
        document = _reply_documents(reply).filtered(lambda doc: doc.id == document_id)
        if not document:
            raise NotFound()
        stream = request.env['ir.binary']._get_stream_from(document, mimetype='application/octet-stream')
        response = stream.get_response(as_attachment=True)
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @route('/my/requests/<int:request_id>/rate', type='http', auth='user', website=True,
           methods=['POST'], csrf=True, max_content_length=16384)
    def portal_rate(self, request_id, **kwargs):
        ticket = _owned_request(request_id)
        if ticket.state != 'done' or ticket.rating:
            return self._render_request(ticket, 'Bạn có thể đánh giá một lần sau khi yêu cầu hoàn tất.')
        form = request.httprequest.form
        score = form.get('score')
        comment = form.get('comment', '').strip()
        if len(comment) > _MAX_COMMENT or '\x00' in comment:
            return self._render_request(ticket, 'Nhận xét không hợp lệ hoặc dài quá 1.000 ký tự.')
        if score not in ('1', '2', '3', '4', '5'):
            return self._render_request(ticket, 'Hãy chọn mức đánh giá từ 1 đến 5 sao.', comment=comment)
        try:
            with request.env.cr.savepoint():
                ticket._rate(int(score), comment)
        except UserError:
            return self._render_request(ticket, 'Chưa gửi được đánh giá. Vui lòng thử lại.', comment=comment)
        return request.redirect(f'/my/requests/{ticket.id}#danh-gia')
