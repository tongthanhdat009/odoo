import json
from unittest.mock import Mock

import httpx
import pytest

from ai_gateway.app import app


pytestmark = pytest.mark.anyio
URL = '/requests/draft'
KEY = 'test-gateway-key'
TEXT = 'Đơn hàng đã được ghi nhận hai lần.'
RESULT = {'topic': 'orders', 'summary': 'Đơn hàng trùng.', 'draft': 'Bạn cho biết mã đơn nhé.'}
FENCED_RESULT = f'```json\n{json.dumps(RESULT)}\n```'


def completion(message):
    return httpx.Response(200, json={'choices': [{'message': message}]})


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv('GATEWAY_API_KEY', KEY)
    monkeypatch.delenv('GATEWAY_FAKE_LLM', raising=False)
    monkeypatch.setenv('LLM_BASE_URL', 'https://provider.invalid/v1')
    monkeypatch.setenv('LLM_API_KEY', 'test-provider-key')
    monkeypatch.setenv('LLM_MODEL', 'configured-model')
    post = Mock(return_value=completion({'content': json.dumps(RESULT)}))
    monkeypatch.setattr(httpx, 'post', post)
    return post


@pytest.fixture
async def client(provider):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url='http://gateway', headers={'X-Gateway-Key': KEY}) as client:
        yield client


async def test_draft_requires_configured_key(client, provider, monkeypatch):
    del client.headers['X-Gateway-Key']
    for headers in ({}, {'X-Gateway-Key': 'wrong'}):
        response = await client.post(URL, headers=headers, json={'text': TEXT})
        assert response.status_code == 401
    for key in ('', '   '):
        monkeypatch.setenv('GATEWAY_API_KEY', key)
        response = await client.post(URL, json={'text': TEXT})
        assert response.status_code == 503
    provider.assert_not_called()


@pytest.mark.parametrize('body', [
    {}, [], {'text': 42}, {'text': '  '}, {'text': 'x' * 5201}, {'text': 'x\x00'},
    {'text': TEXT, 'kind': 'feedback'}, {'text': TEXT, 'model': 'override'},
    {'text': 'Góp ý về JADT\nNội dung riêng'}, {'text': 'Private feedback'},
])
async def test_rejects_invalid_or_private_input_before_provider(client, provider, body):
    response = await client.post(URL, json=body)
    assert response.status_code == 422
    assert 'Nội dung riêng' not in response.text
    provider.assert_not_called()


@pytest.mark.parametrize(('content_type', 'status'), [('text/plain', 415), ('application/json', 422)])
async def test_invalid_body_does_not_echo_content(client, provider, content_type, status):
    response = await client.post(URL, content='buyer@example.org', headers={'Content-Type': content_type})
    assert response.status_code == status
    assert 'buyer@example.org' not in response.text
    provider.assert_not_called()


async def test_draft_rejects_oversize_stream(client, provider):
    async def chunks():
        yield b' ' * 65536
        yield b'{}'

    response = await client.post(URL, content=chunks(), headers={'Content-Type': 'application/json'})
    assert response.status_code == 413
    provider.assert_not_called()


@pytest.mark.parametrize('template', ['{}', '```json\n{}\n```'], ids=['plain', 'fenced'])
async def test_draft_masks_contacts_and_uses_one_tool_free_completion(client, provider, template):
    contact = 'buyer@example.org +84 912 345 678'
    content = json.dumps({
        **RESULT, 'summary': 'Từ ' + contact, 'draft': 'Xin chào ' + contact,
    })
    provider.return_value = completion({'content': template.format(content)})
    response = await client.post(URL, json={'text': TEXT + '\n' + contact})
    assert response.status_code == 200
    assert response.json() == {
        'topic': 'orders', 'summary': 'Từ [redacted-email] [redacted-phone]',
        'draft': 'Xin chào [redacted-email] [redacted-phone]',
    }
    provider.assert_called_once()
    options = provider.call_args.kwargs
    payload = options['json']
    assert payload['model'] == 'configured-model'
    assert 'tools' not in payload and 0 < payload['max_tokens'] <= 1024
    assert options['timeout'] < 25
    assert payload['messages'][-1] == {
        'role': 'user', 'content': TEXT + '\n[redacted-email] [redacted-phone]',
    }
    assert KEY not in str(payload)


@pytest.mark.parametrize('topic', ['orders', 'stock', 'payment', 'demo', 'feedback', 'other'])
async def test_draft_topics_and_limits(client, provider, topic):
    result = {'topic': topic, 'summary': 'ế' * 500, 'draft': 'a' * 3000}
    provider.return_value = completion({'content': json.dumps(result)})
    response = await client.post(URL, json={'text': 'ế' * 5200})
    assert response.status_code == 200
    assert response.json() == result


@pytest.mark.parametrize('message', [
    None, {'content': 'private debug text'}, {'content': None},
    {'content': 'private debug text\n' + FENCED_RESULT},
    {'content': FENCED_RESULT + '\nprivate debug text'},
    {'content': FENCED_RESULT + '\n' + FENCED_RESULT},
    {'content': '```json\n{}\n```'},
    {'content': FENCED_RESULT, 'function_call': {'name': 'stock.get'}},
    {'content': json.dumps(RESULT), 'tool_calls': [{'name': 'stock.get'}]},
    {'content': json.dumps({**RESULT, 'tool': 'stock.get'})},
    {'content': json.dumps({**RESULT, 'topic': 'unknown'})},
    {'content': json.dumps({**RESULT, 'summary': 'x' * 501})},
    {'content': json.dumps({**RESULT, 'draft': 'x' * 3001})},
    {'content': json.dumps({**RESULT, 'summary': '  '})},
    {'content': json.dumps({**RESULT, 'draft': 123})},
])
async def test_draft_rejects_bad_provider_output(client, provider, message):
    provider.return_value = completion(message)
    response = await client.post(URL, json={'text': TEXT})
    assert response.status_code == 502
    assert 'private debug text' not in response.text
    provider.assert_called_once()


@pytest.mark.parametrize('failure', [httpx.Response(500, text='private debug text'),
                                     httpx.ReadTimeout('private debug text'),
                                     httpx.InvalidURL('private debug text')])
async def test_draft_hides_provider_failures(client, provider, failure):
    provider.side_effect = [failure]
    response = await client.post(URL, json={'text': TEXT})
    assert response.status_code == 502
    assert 'private debug text' not in response.text
    assert 'test-provider-key' not in response.text


async def test_draft_offline_mode(client, provider, monkeypatch):
    monkeypatch.setenv('GATEWAY_FAKE_LLM', '1')
    response = await client.post(URL, json={'text': TEXT})
    assert response.status_code == 200
    assert set(response.json()) == {'topic', 'summary', 'draft'}
    provider.assert_not_called()
