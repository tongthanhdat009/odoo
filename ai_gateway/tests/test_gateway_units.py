"""Offline unit tests for llm.py and odoo_client.py (no network)."""
import httpx
import pytest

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


def test_fake_llm_script():
    fake = FakeLLM([{'tool': 'stock.get', 'args': {'sku': 'A'}},
                    {'final': 'done'}])
    r1 = fake.chat([])
    assert r1['tool_calls'][0]['name'] == 'stock.get'
    assert fake.chat([])['content'] == 'done'
