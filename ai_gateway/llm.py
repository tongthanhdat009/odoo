"""LLM client: OpenAI-compatible chat completions + offline fake for tests."""
import json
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
        except httpx.InvalidURL:
            raise LLMError('invalid llm endpoint') from None
        except httpx.HTTPError as exc:
            raise LLMError('llm unreachable: %s' % exc)
        if resp.status_code != 200:
            raise LLMError('llm http %d: %s' % (resp.status_code, resp.text[:300]))
        try:
            data = self._parse_response(resp)
            return data['choices'][0]['message']
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError('llm bad schema: %s' % exc)

    def chat_stream(self, messages, tools=None, max_tokens=512):
        payload = {'model': self.model, 'messages': messages, 'max_tokens': max_tokens,
                   'stream': True}
        if tools:
            payload['tools'] = tools
        try:
            with httpx.stream(
                    'POST', self.base_url + '/chat/completions', json=payload,
                    headers={'Authorization': 'Bearer %s' % self.api_key},
                    timeout=self.timeout) as resp:
                if resp.status_code != 200:
                    try:
                        body = resp.read().decode('utf-8', 'replace')
                    except Exception:
                        body = ''
                    raise LLMError('llm http %d: %s' % (resp.status_code, body[:300]))
                for line in resp.iter_lines():
                    text = line.strip() if isinstance(line, str) else line.decode(
                        'utf-8', 'replace').strip()
                    if not text.startswith('data:'):
                        continue
                    chunk = text[5:].strip()
                    if chunk == '[DONE]':
                        break
                    try:
                        data = json.loads(chunk)
                    except ValueError:
                        continue
                    try:
                        content = data['choices'][0]['delta'].get('content')
                    except (KeyError, IndexError, TypeError, AttributeError):
                        continue
                    if content:
                        yield content
        except LLMError:
            raise
        except httpx.HTTPError as exc:
            raise LLMError('llm unreachable: %s' % exc)


class FakeLLM:
    """Scripted stand-in: each chat() pops the next scripted turn.

    Turn shapes: {'final': str} | {'tool': name, 'args': dict} |
    {'raw': <malformed>} | {'raise': str} | {'sleep': seconds}.
    """

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0
        self._stream_pos = 0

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

    def chat_stream(self, messages, tools=None, max_tokens=512):
        import json as _json
        pos = getattr(self, '_stream_pos', 0)
        turn = None
        idx = None
        for i in range(pos, len(self.script)):
            cand = self.script[i]
            if not isinstance(cand, dict):
                continue
            if 'final' in cand or 'tool' in cand or 'content' in cand:
                turn = cand
                idx = i
                break
            if 'raise' in cand:
                self._stream_pos = i + 1
                raise LLMError(cand['raise'])
            # 'raw' / 'sleep' / unknown: skip for streaming, keep index moving
            continue
        if turn is None:
            self._stream_pos = len(self.script)
            yield 'done (script exhausted)'
            return
        self._stream_pos = idx + 1
        if 'final' in turn:
            content = turn['final']
        elif 'tool' in turn:
            content = _json.dumps({'tool': turn['tool'],
                                   'arguments': turn.get('args', {})})
        else:
            content = turn.get('content', '')
        if not isinstance(content, str):
            content = str(content)
        if not content:
            return
        if len(content) <= 1:
            yield content
            return
        mid = len(content) // 2
        yield content[:mid]
        yield content[mid:]
