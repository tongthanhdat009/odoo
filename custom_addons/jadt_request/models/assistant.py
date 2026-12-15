import math
import re
from collections import Counter

import requests

from odoo import fields, models, _
from odoo.exceptions import UserError

from .request import TOPICS


EXAMPLES = {
    'orders': ('đơn bị ghi hai lần trùng lặp đơn hàng gửi lại mã đơn nhiều lần mất đơn đồng bộ đơn hàng',
               'Bạn cho biết kênh bán và mã đơn gốc để chúng tôi đối chiếu các lần gửi nhé.'),
    'stock': ('kho hàng lệch tồn kho hết hàng số lượng trên web sai tồn sản phẩm mã sku đồng bộ tồn kho',
              'Bạn cho biết mã sản phẩm, kênh bán và thời điểm kiểm kho để chúng tôi đối chiếu số lượng nhé.'),
    'payment': ('tiền về thiếu chuyển khoản đối soát chênh lệch hóa đơn thanh toán giao dịch hoàn tiền',
                'Bạn cho biết mã hóa đơn và ngày giao dịch để chúng tôi đối chiếu khoản thu nhé.'),
    'demo': ('demo hẹn lịch xem thử trải nghiệm dùng thử giới thiệu phần mềm trình diễn',
             'Bạn cho biết khung giờ thuận tiện và kênh bán muốn xem trong buổi demo nhé.'),
    'feedback': ('góp ý phản hồi trải nghiệm khiếu nại cải thiện khó sử dụng chức năng giao diện',
                 'Cảm ơn bạn đã góp ý. Bạn có thể mô tả thêm thao tác và kết quả mong đợi không?'),
    'other': ('', 'Bạn cho biết thêm kênh bán đang dùng và quy trình cần hỗ trợ nhé.'),
}


def _vector(text):
    words = re.findall(r'\w+', text.lower())
    return Counter(words + list(zip(words, words[1:])))


def _similarity(left, right):
    scale = math.hypot(*left.values()) * math.hypot(*right.values())
    return sum(count * right[word] for word, count in left.items()) / scale if scale else 0


def local_suggestion(text, default_topic):
    vector = _vector(text)
    samples = {key: _vector(example) for key, (example, _) in EXAMPLES.items()}
    scores = {key: _similarity(vector, sample) for key, sample in samples.items()}
    topic = max(scores, key=scores.get)
    if scores[topic] < 0.16:
        topic = default_topic
    sentences = re.split(r'(?<=[.!?])\s+|\n+', text)
    summary = max(sentences, key=lambda sentence: _similarity(_vector(sentence), samples[topic]))
    return topic, summary[:350], 'Chào bạn, ' + EXAMPLES[topic][1][0].lower() + EXAMPLES[topic][1][1:]


class RequestAssistant(models.Model):
    _inherit = 'jadt.request'

    ai_topic = fields.Selection(TOPICS, 'Phân loại đề xuất', readonly=True)
    ai_summary = fields.Text('Tóm tắt', readonly=True)
    ai_draft = fields.Text('Bản nháp', readonly=True)
    ai_source = fields.Char('Nguồn đề xuất', readonly=True)

    def action_suggest(self):
        self._lock_request()
        if self.state == 'done':
            raise UserError(_('Yêu cầu đã hoàn tất.'))
        text = (self.subject + '\n' + self.description)[:5200]
        text = re.sub(r'\S+@\S+|(?:\+?\d[\s.()-]*){8,}', '[ẩn]', text)
        for private in (self.contact_name, self.company_name):
            if private:
                text = re.sub(re.escape(private), '[ẩn]', text, flags=re.I)
        gateway = self.env['ir.config_parameter'].sudo().get_param('jadt_request.gateway_url')
        if gateway and self.kind != 'feedback' and self.topic != 'feedback':
            try:
                key = self.env['ir.config_parameter'].sudo().get_param('jadt_request.gateway_key')
                response = requests.post(
                    gateway.rstrip('/') + '/requests/draft', json={'text': text},
                    headers={'X-Gateway-Key': key or ''}, timeout=(3, 25), allow_redirects=False,
                )
                response.raise_for_status()
                topic, summary, draft = self._parse_draft(response.json())
                source = 'AI Gateway'
            except (requests.RequestException, ValueError, KeyError, TypeError):
                raise UserError(_('Dịch vụ AI không trả về đề xuất hợp lệ. Bạn có thể trả lời thủ công.')) from None
        else:
            topic, summary, draft = local_suggestion(text, self.topic)
            source = 'Phân loại và trích xuất cục bộ'
        self.sudo().write({'ai_topic': topic, 'ai_summary': summary, 'ai_draft': draft, 'ai_source': source})

    def _parse_draft(self, payload):
        topic, summary, draft = (payload[key] for key in ('topic', 'summary', 'draft'))
        if topic not in EXAMPLES or not all(isinstance(s, str) and s.strip() for s in (summary, draft)):
            raise ValueError
        return topic, summary[:500], draft[:3000]

    def action_review_draft(self):
        action = self.action_compose()
        action['context']['default_body'] = self.ai_draft
        return action
