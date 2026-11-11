"""FastAPI gateway: LLM + allowlisted Odoo tools. Odoo stays source of truth."""
import json
import os

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse

from .agent import Agent, AgentBudgetExceeded
from .llm import FakeLLM, LLMClient
from .odoo_client import OdooAPIError, OdooChannelClient

app = FastAPI(title='channel-ai-gateway')


def _gateway_key():
    return os.environ.get('GATEWAY_API_KEY', '')


def _check_key(key):
    want = _gateway_key()
    if want and key != want:
        raise HTTPException(status_code=401, detail='bad gateway key')


def _odoo(channel_code):
    return OdooChannelClient(
        os.environ.get('ODOO_BASE_URL', 'http://localhost:8069'),
        os.environ.get('ODOO_API_KEY', ''), channel_code,
        timeout=float(os.environ.get('ODOO_TIMEOUT', '20')))


def _llm(body=None):
    if os.environ.get('GATEWAY_FAKE_LLM') == '1':
        return FakeLLM([])
    if isinstance(body, dict):
        model = body.get('model')
        if isinstance(model, str) and model.strip():
            return LLMClient(model=model.strip())
    return LLMClient()


@app.get('/health')
def health():
    return {'ok': True}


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
