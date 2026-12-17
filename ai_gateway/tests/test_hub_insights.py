import json
from unittest.mock import Mock

import httpx
import pytest

from ai_gateway.app import app


pytestmark = pytest.mark.anyio
URL = '/hub/insights'
BODY = {
    'topic': 'sales', 'days': 30, 'shops': 2, 'stale': 0, 'orders': 5, 'net': 300000,
    'previous_net': 250000, 'refunded': 0, 'discrepancies': 1, 'failed_jobs': 0,
    'failed_pushes': 0, 'api_errors_24h': 0, 'stock_mismatches': 1, 'stock_shops': 1, 'stock_stale': 0,
}


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv('GATEWAY_API_KEY', 'fixture-gateway')
    monkeypatch.delenv('GATEWAY_FAKE_LLM', raising=False)
    monkeypatch.setenv('LLM_BASE_URL', 'https://provider.invalid/v1')
    post = Mock()
    monkeypatch.setattr(httpx, 'post', post)
    return post


@pytest.fixture
async def client(provider):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url='http://gateway', headers={'X-Gateway-Key': 'fixture-gateway'}) as client:
        yield client


async def test_analysis_requires_key_and_rejects_free_text(client, provider, monkeypatch):
    for change in [{'orders': True}, {'customer': 'buyer@example.invalid'}, {'topic': 'stock.adjust'},
                   {'model': 'override'}, {'orders': '5'}]:
        response = await client.post(URL, json={**BODY, **change})
        assert response.status_code == 422
        assert 'buyer@example.invalid' not in response.text
    assert (await client.post(URL, content=b' ' * 4097)).status_code == 413
    del client.headers['X-Gateway-Key']
    assert (await client.post(URL, json=BODY)).status_code == 401
    monkeypatch.delenv('GATEWAY_API_KEY')
    assert (await client.post(URL, json=BODY)).status_code == 503
    provider.assert_not_called()


async def test_analysis_uses_one_tool_free_request(client, provider):
    advice = 'Kiểm tra chứng từ.'
    provider.return_value = httpx.Response(200, json={'choices': [{'message': {'content': advice}}]})
    response = await client.post(URL, json=BODY)
    assert response.json() == {'advice': advice}
    provider.assert_called_once()
    request = provider.call_args.kwargs['json']
    assert 'tools' not in request
    assert json.loads(request['messages'][-1]['content']) == BODY
    assert 'fixture-gateway' not in str(request)


@pytest.mark.parametrize('message', [
    {'tool_calls': [{'name': 'payment.validate'}], 'content': 'bad'},
    {'function_call': {'name': 'order.push.draft'}, 'content': 'bad'},
    {'content': 'buyer@example.org'}, {'content': ' '}, {'content': '<script>'},
])
async def test_analysis_rejects_provider_actions_and_invalid_content(client, provider, message):
    provider.return_value = httpx.Response(200, json={'choices': [{'message': message}]})
    response = await client.post(URL, json=BODY)
    assert response.status_code == 502
    assert response.json() == {'detail': 'analysis unavailable'}
    provider.assert_called_once()
