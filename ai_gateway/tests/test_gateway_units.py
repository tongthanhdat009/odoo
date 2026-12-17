"""Offline unit tests for llm.py and odoo_client.py (no network)."""
import json

import httpx
import pytest

from ai_gateway.agent import Agent
from ai_gateway.llm import FakeLLM, LLMClient, LLMError
from ai_gateway.odoo_client import OdooAPIError, OdooChannelClient


def _transport(handler):
    def _h(request):
        return handler(request)
    return httpx.MockTransport(_h)


def test_llm_chat_ok():
    def h(request):
        return httpx.Response(200, json={'choices': [{'message': {
            'role': 'assistant', 'content': 'hi'}}]})
    client = LLMClient('http://x', 'k', 'm')
    orig = httpx.post
    httpx.post = lambda *a, **k: h(None)
    try:
        assert client.chat([{'role': 'user', 'content': 'hi'}])['content'] == 'hi'
    finally:
        httpx.post = orig


def test_llm_http_error():
    orig = httpx.post
    httpx.post = lambda *a, **k: httpx.Response(500, text='bad')
    try:
        with pytest.raises(LLMError):
            LLMClient('http://x', 'k', 'm').chat([])
    finally:
        httpx.post = orig


def test_llm_bad_schema():
    orig = httpx.post
    httpx.post = lambda *a, **k: httpx.Response(200, json={'nope': 1})
    try:
        with pytest.raises(LLMError):
            LLMClient('http://x', 'k', 'm').chat([])
    finally:
        httpx.post = orig


def test_odoo_client_ok_and_error():
    def h(request):
        if request.url.path.endswith('/stock/A'):
            return httpx.Response(200, json={'success': True,
                                             'data': {'sku': 'A', 'qty': 3}})
        return httpx.Response(200, json={'success': False,
                                         'error': {'code': 'auth',
                                                   'message': 'no'}})
    c = OdooChannelClient('http://odoo', 'key', 'wibu', transport=_transport(h))
    assert c.stock_get('A') == {'sku': 'A', 'qty': 3}
    with pytest.raises(OdooAPIError) as exc:
        c.stock_get('B')
    assert exc.value.code == 'auth'


def test_odoo_client_non_json():
    def h(request):
        return httpx.Response(500, text='<html>oops')
    c = OdooChannelClient('http://odoo', 'key', 'wibu', transport=_transport(h))
    with pytest.raises(OdooAPIError):
        c.stock_get('A')


def test_draft_tool_uses_dedicated_channel_route():
    def draft(request):
        assert request.method == 'POST'
        assert request.url.path == '/api/v1/channel/order_push_draft'
        assert request.headers['X-Channel-Key'] == 'key'
        assert json.loads(request.content)['channel_code'] == 'wibu'
        return httpx.Response(201, json={'success': True, 'data': {'order': 'S1'}})

    client = OdooChannelClient('http://odoo', 'key', 'wibu', transport=_transport(draft))
    assert client.order_push_draft({'channel_code': 'airline', 'external_id': 'N1'}) == {'order': 'S1'}


def test_fake_llm_script():
    fake = FakeLLM([{'tool': 'stock.get', 'args': {'sku': 'A'}},
                    {'final': 'done'}])
    r1 = fake.chat([])
    assert r1['tool_calls'][0]['name'] == 'stock.get'
    assert fake.chat([])['content'] == 'done'


def test_fake_llm_chat_stream_chunks():
    fake = FakeLLM([{'final': 'hello world'}])
    chunks = list(fake.chat_stream([]))
    assert len(chunks) == 2
    assert ''.join(chunks) == 'hello world'


def test_fake_llm_chat_stream_tool_json():
    fake = FakeLLM([{'tool': 'catalog.search', 'args': {'q': 'x'}}])
    chunks = list(fake.chat_stream([]))
    assert ''.join(chunks) == json.dumps({'tool': 'catalog.search',
                                          'arguments': {'q': 'x'}})


def test_fake_llm_chat_stream_exhausted():
    chunks = list(FakeLLM([]).chat_stream([]))
    assert ''.join(chunks) == 'done (script exhausted)'


class _StubOdoo:
    channel_code = 'wibu'

    def __init__(self):
        self.calls = []

    def catalog_search(self, q, limit=10):
        self.calls.append(('catalog.search', q))
        return {'items': []}


def test_agent_run_stream_tool_then_done():
    script = [{'tool': 'catalog.search', 'args': {'q': 'x'}},
              {'final': 'ok'}]
    stub = _StubOdoo()
    agent = Agent(FakeLLM(script), stub, trace_sink=lambda rec: None,
                  budget_seconds=5)
    events = list(agent.run_stream('find x'))
    types = [e['type'] for e in events]
    assert types[0] == 'token'
    assert 'tool' in types and 'result' in types and types[-1] == 'done'
    assert types.index('tool') < types.index('result') < len(types) - 1
    assert events[-1]['answer'] == 'ok'
    assert stub.calls == [('catalog.search', 'x')]
    for e in events:
        assert 'correlation_id' in e
    tool_ev = next(e for e in events if e['type'] == 'tool')
    assert tool_ev['name'] == 'catalog.search'
