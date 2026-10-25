"""LLM client: OpenAI-compatible chat completions + offline fake for tests."""
import os

import httpx


class LLMError(Exception):
    pass


class LLMClient:
    def __init__(self, base_url=None, api_key=None, model=None, timeout=30.0):
        self.base_url = (base_url or os.environ.get('LLM_BASE_URL', '')).rstrip('/')
        self.api_key = api_key if api_key is not None else os.environ.get('LLM_API_KEY', '')
        self.model = model or os.environ.get('LLM_MODEL', '')
        self.timeout = timeout

    def _parse_response(self, resp):
        try:
            return resp.json()
        except ValueError:
            pass
        # Server-sent events: "data: {...}" lines ending with "data: [DONE]".
        payload = None
        for line in resp.text.splitlines():
            line = line.strip()
            if not line.startswith('data:'):
                continue
            chunk = line[5:].strip()
            if chunk == '[DONE]':
                break
            try:
                import json as _json
                payload = _json.loads(chunk)
            except ValueError:
                continue
        if payload is None:
            raise LLMError('llm bad body: %s' % resp.text[:300])
        return payload

    def chat(self, messages, tools=None, max_tokens=512):
        payload = {'model': self.model, 'messages': messages, 'max_tokens': max_tokens,
                   'stream': False}
        if tools:
            payload['tools'] = tools
        try:
            resp = httpx.post(
                self.base_url + '/chat/completions', json=payload,
                headers={'Authorization': 'Bearer %s' % self.api_key},
                timeout=self.timeout)
        except httpx.HTTPError as exc:
            raise LLMError('llm unreachable: %s' % exc)
        if resp.status_code != 200:
            raise LLMError('llm http %d: %s' % (resp.status_code, resp.text[:300]))
        try:
            data = self._parse_response(resp)
            return data['choices'][0]['message']
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError('llm bad schema: %s' % exc)


class FakeLLM:
    """Scripted stand-in: each chat() pops the next scripted turn.

    Turn shapes: {'final': str} | {'tool': name, 'args': dict} |
    {'raw': <malformed>} | {'raise': str} | {'sleep': seconds}.
    """

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    def chat(self, messages, tools=None, max_tokens=512):
        self.calls += 1
        if not self.script:
            return {'role': 'assistant', 'content': 'done (script exhausted)'}
        turn = self.script.pop(0)
        if 'raise' in turn:
            raise LLMError(turn['raise'])
        if 'sleep' in turn:
            import time
            time.sleep(turn['sleep'])
            return {'role': 'assistant', 'content': 'woke'}
        if 'raw' in turn:
            return turn['raw']
        if 'final' in turn:
            return {'role': 'assistant', 'content': turn['final']}
        if not turn.get('tool'):
            return {'role': 'assistant',
                    'content': turn.get('content', '')}
        return {'role': 'assistant', 'content': '',
                'tool_calls': [{'name': turn['tool'], 'arguments': turn.get('args', {})}]}
