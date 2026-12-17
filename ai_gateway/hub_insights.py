from typing import Annotated, Literal

from pydantic import BaseModel, Field

from .llm import LLMError


Count = Annotated[int, Field(ge=0)]
PROMPT = """Bạn hỗ trợ quản lý JADT đọc số liệu tổng hợp của các kênh được phép.
Chỉ phân tích chủ đề đã chọn. Dùng tiếng Việt, tối đa ba câu, nêu một ưu tiên
và một bước kiểm tra thủ công cụ thể. Đơn và hoàn tiền tính theo ngày đặt,
previous_net là thực thu kỳ liền trước cùng độ dài, đơn vị VND. Khi days=1,
so sánh hôm nay với cùng giờ hôm qua theo giờ Việt Nam. Lỗi tác vụ,
đẩy đơn và lệch tồn là trạng thái hiện tại. API tính 24 giờ. Nếu dữ liệu cũ,
nhắc kiểm tra đồng bộ. Không suy đoán nguyên nhân, danh tính hay mã đơn.
Không gọi công cụ, không tuyên bố đã thao tác. Chỉ trả văn bản thuần."""


class InsightInput(BaseModel, extra='forbid', strict=True):
    topic: Literal['sales', 'issues', 'stock']
    days: Literal[1, 7, 30, 90]
    shops: int = Field(ge=1)
    stale: Count
    orders: Count
    net: int
    previous_net: int
    refunded: Count
    discrepancies: Count
    failed_jobs: Count
    failed_pushes: Count
    api_errors_24h: Count
    stock_mismatches: Count
    stock_shops: Count
    stock_stale: Count


class InsightReply(BaseModel, extra='forbid', str_strip_whitespace=True):
    advice: str = Field(min_length=1, max_length=800, pattern=r'^[^<>{}@\x00]*$')


def analyze(llm, body: InsightInput) -> InsightReply:
    reply = llm.chat([
        {'role': 'system', 'content': PROMPT},
        {'role': 'user', 'content': body.model_dump_json()},
    ], max_tokens=384)
    if not isinstance(reply, dict) or reply.get('tool_calls') or reply.get('function_call'):
        raise LLMError('invalid analysis')
    return InsightReply(advice=reply.get('content'))
