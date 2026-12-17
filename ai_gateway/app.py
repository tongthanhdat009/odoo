"""FastAPI gateway: LLM + allowlisted Odoo tools. Odoo stays source of truth."""
import json
import os
import secrets

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.security import APIKeyHeader

from .agent import Agent, AgentBudgetExceeded
from .hub_insights import InsightInput, InsightReply, analyze
from .llm import FakeLLM, LLMClient, LLMError
from .odoo_client import OdooAPIError, OdooChannelClient
from .request_draft import DraftInput, RequestDraft, make_draft

app = FastAPI(title='channel-ai-gateway')
gateway_header = APIKeyHeader(name='X-Gateway-Key', auto_error=False)


def _gateway_key():
    return os.environ.get('GATEWAY_API_KEY', '')


def _check_key(key, *, required=False):
    want = _gateway_key()
    if required and not want.strip():
        raise HTTPException(status_code=503, detail='gateway unavailable')
    if want and not secrets.compare_digest(key.encode(), want.encode()):
        raise HTTPException(status_code=401, detail='bad gateway key')


def _odoo(channel_code):
    return OdooChannelClient(
        os.environ.get('ODOO_BASE_URL', 'http://localhost:8069'),
        os.environ.get('ODOO_API_KEY', ''), channel_code,
        timeout=float(os.environ.get('ODOO_TIMEOUT', '20')))


def _llm(body=None, *, timeout=30.0, fake_script=()):
    if os.environ.get('GATEWAY_FAKE_LLM') == '1':
        return FakeLLM(fake_script)
    model = body.get('model') if isinstance(body, dict) else None
    return LLMClient(model=model.strip() if isinstance(model, str) else None, timeout=timeout)


@app.get('/health')
def health():
    return {'ok': True}


async def _read_draft(request: Request, key: str | None = Depends(gateway_header)) -> DraftInput:
    _check_key(key or '', required=True)
    if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
        raise HTTPException(status_code=415, detail='JSON required')
    # Bound chunked requests too. Even 5,200 escaped surrogate pairs fit in 64 KiB.
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 65536:
            raise HTTPException(status_code=413, detail='request too large')
        body.extend(chunk)
    try:
        return DraftInput.model_validate_json(body)
    except ValueError:
        # FastAPI's default validation response would echo the customer's input.
        raise HTTPException(status_code=422, detail='invalid draft request') from None


@app.post('/requests/draft', openapi_extra={'requestBody': {
    'required': True, 'content': {'application/json': {'schema': DraftInput.model_json_schema()}},
}})
def request_draft(body: DraftInput = Depends(_read_draft)) -> RequestDraft:
    fake = {'topic': 'other', 'summary': 'Yêu cầu hỗ trợ JADT.',
            'draft': 'Chào bạn, bạn có thể mô tả thêm vấn đề cần hỗ trợ không?'}
    llm = _llm(timeout=20.0, fake_script=[{'final': json.dumps(fake)}])
    try:
        return make_draft(llm, body)
    except (LLMError, ValueError, RecursionError):
        raise HTTPException(status_code=502, detail='draft unavailable') from None


async def _read_insights(request: Request, key: str | None = Depends(gateway_header)) -> InsightInput:
    _check_key(key or '', required=True)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 4096:
            raise HTTPException(status_code=413, detail='request too large')
        body.extend(chunk)
    try:
        return InsightInput.model_validate_json(body)
    except ValueError:
        raise HTTPException(status_code=422, detail='invalid aggregate data') from None


@app.post('/hub/insights', openapi_extra={'requestBody': {
    'required': True, 'content': {'application/json': {'schema': InsightInput.model_json_schema()}},
}})
def hub_insights(body: InsightInput = Depends(_read_insights)) -> InsightReply:
    fake = {'final': 'Kiểm tra thời điểm đồng bộ trước khi đối chiếu số liệu.'}
    try:
        return analyze(_llm(timeout=12.0, fake_script=[fake]), body)
    except (LLMError, ValueError, RecursionError):
        raise HTTPException(status_code=502, detail='analysis unavailable') from None


@app.post('/suggest')
def suggest(body: dict, x_gateway_key: str = Header(default='')):
    _check_key(x_gateway_key)
    channel_code = body.get('channel_code', '')
    try:
        data = _odoo(channel_code)._do('POST', '/api/v1/channel/suggest', json=body)
    except OdooAPIError as exc:
        raise HTTPException(status_code=exc.status, detail='%s: %s' % (exc.code, exc))
    return data


@app.post('/agent/run')
def agent_run(body: dict, x_gateway_key: str = Header(default='')):
    _check_key(x_gateway_key)
    task = body.get('task', '')
    channel_code = body.get('channel_code', '')
    if not task or not channel_code:
        raise HTTPException(status_code=400, detail='task and channel_code required')
    traces = []

    def sink(rec):
        traces.append(rec)
        try:
            _odoo(channel_code)._do('POST', '/api/v1/channel/agent/trace',
                                    json=dict(rec, channel_code=channel_code))
        except OdooAPIError:
            pass

    agent = Agent(_llm(body), _odoo(channel_code), trace_sink=sink,
                  budget_seconds=float(body.get('budget_seconds', 60)))
    try:
        result = agent.run(task)
    except AgentBudgetExceeded as exc:
        raise HTTPException(status_code=408, detail=str(exc))
    result['traces'] = traces
    return result


@app.post('/agent/run/stream')
def agent_run_stream(body: dict, x_gateway_key: str = Header(default='')):
    _check_key(x_gateway_key)
    task = body.get('task', '')
    channel_code = body.get('channel_code', '')
    if not task or not channel_code:
        raise HTTPException(status_code=400, detail='task and channel_code required')
    traces = []

    def sink(rec):
        traces.append(rec)
        try:
            _odoo(channel_code)._do('POST', '/api/v1/channel/agent/trace',
                                    json=dict(rec, channel_code=channel_code))
        except OdooAPIError:
            pass

    agent = Agent(_llm(body), _odoo(channel_code), trace_sink=sink,
                  budget_seconds=float(body.get('budget_seconds', 60)))

    def gen():
        try:
            for ev in agent.run_stream(task):
                yield 'data: %s\n\n' % json.dumps(ev)
        except AgentBudgetExceeded as exc:
            yield 'data: %s\n\n' % json.dumps({'type': 'error',
                                               'error': str(exc)[:200]})

    return StreamingResponse(gen(), media_type='text/event-stream')
