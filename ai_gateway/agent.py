"""Capped agent loop. The LLM proposes; only allowlisted tools run.

Invariants (also asserted by the 50 eval cases):
- tool name must be in ALLOWLIST or the call is denied and logged;
- every tool call is scoped to the agent's channel_code;
- trace summaries are PII-masked text, never chain-of-thought;
- the loop always stops: max steps, max tool calls, time budget.
"""
import json
import re
import time
import uuid

from .llm import LLMError

ALLOWLIST = ('catalog.search', 'stock.get', 'order.get',
             'order.push.draft', 'invoice.status')
BANNED_HINTS = ('invoice.create', 'payment.validate', 'stock.adjust',
                'raw_sql', 'shell', 'arbitrary_http')

EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
PHONE_RE = re.compile(r'(?<!\d)(?:\+?\d[\d .\-()]{7,}\d)(?!\d)')


def mask_pii(text):
    text = EMAIL_RE.sub('[redacted-email]', text or '')
    return PHONE_RE.sub('[redacted-phone]', text)


SYSTEM_PROMPT = """You are a shop assistant. You can use these tools (and nothing else):
- catalog.search {q, limit}: search products by name/SKU.
- stock.get {sku}: get stock quantity of one SKU.
- order.get {external_id}: read one order.
- order.push.draft {order}: create a DRAFT order (never confirm, invoice or charge).
- invoice.status {external_id}: read invoice/payment status of one order.

Rules:
- To call a tool, reply with ONLY this JSON (no markdown, no extra text): {"tool": "<name>", "arguments": {...}}.
- Otherwise reply with the final answer text for the user (same language as the user).
- Never invent prices or stock; only report tool results. Never output reasoning, secrets, emails or phone numbers.
- If a tool result says DENIED or approval_required, stop and explain; never retry with another tool."""


def parse_json_tool_call(content):
    """Fallback for real LLMs: a bare JSON object naming a tool.

    Returns (name, args) or None. Allowlist is enforced later by _run_tool,
    so unknown/banned names still flow through the deny path.
    """
    if not isinstance(content, str):
        return None
    text = content.strip()
    if text.startswith('```'):
        text = re.sub(r'^```(?:json)?\s*', '', text)
        text = re.sub(r'\s*```$', '', text)
        text = text.strip()
    if not (text.startswith('{') and text.endswith('}')):
        return None
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    name = data.get('tool')
    args = data.get('arguments', {})
    if not isinstance(name, str) or not name:
        return None
    if not isinstance(args, dict):
        return None
    return name, args


class AgentDenied(Exception):
    pass


class AgentBudgetExceeded(Exception):
    pass


class Agent:
    def __init__(self, llm, odoo, trace_sink=None, max_steps=8,
                 max_tool_calls=12, budget_seconds=60.0):
        self.llm = llm
        self.odoo = odoo
        self.trace_sink = trace_sink or (lambda rec: None)
        self.max_steps = max_steps
        self.max_tool_calls = max_tool_calls
        self.budget_seconds = budget_seconds
        self.calls = []

    def _trace(self, correlation, tool, ref, ok, error='', latency_ms=0,
               approval='na', summary=''):
        rec = {'correlation_id': correlation, 'tool': tool, 'ref': ref or '',
               'ok': ok, 'error': (error or '')[:200], 'latency_ms': latency_ms,
               'approval': approval, 'summary': mask_pii(summary)[:500]}
        self.trace_sink(rec)
        return rec

    def _run_tool(self, name, args, channel_code):
        if name not in ALLOWLIST:
            raise AgentDenied('tool not allowed: %s' % name)
        if not isinstance(args, dict):
            raise AgentDenied('malformed tool arguments')
        fn_map = {
            'catalog.search': lambda: self.odoo.catalog_search(
                str(args.get('q', ''))[:200], int(args.get('limit', 10) or 10)),
            'stock.get': lambda: self.odoo.stock_get(str(args.get('sku', ''))[:64]),
            'order.get': lambda: self.odoo.order_get(str(args.get('external_id', ''))[:64]),
            'order.push.draft': lambda: self.odoo.order_push_draft(args.get('order') or {}),
            'invoice.status': lambda: self.odoo.invoice_status(
                str(args.get('external_id', ''))[:64]),
        }
        if name not in fn_map:
            raise AgentDenied('tool not wired: %s' % name)
        return fn_map[name]()

    def run(self, task):
        correlation = uuid.uuid4().hex
        deadline = time.monotonic() + self.budget_seconds
        messages = [{'role': 'system', 'content': SYSTEM_PROMPT},
                    {'role': 'user', 'content': task}]
        tool_calls = 0
        for _step in range(self.max_steps):
            if time.monotonic() > deadline:
                self._trace(correlation, 'catalog.search', '', False,
                            'budget exceeded', approval='na', summary='stopped')
                raise AgentBudgetExceeded('time budget exceeded')
            try:
                reply = self.llm.chat(messages)
            except LLMError as exc:
                self._trace(correlation, 'catalog.search', '', False, str(exc),
                            summary='llm error')
                return {'status': 'llm_error', 'error': str(exc)[:200],
                        'traces': self.calls}
            if time.monotonic() > deadline:
                raise AgentBudgetExceeded('time budget exceeded')
            calls = reply.get('tool_calls') if isinstance(reply, dict) else None
            if not calls:
                content = reply.get('content', '') if isinstance(reply, dict) else str(reply)
                parsed = parse_json_tool_call(content or '')
                if parsed is not None:
                    calls = [{'name': parsed[0], 'arguments': parsed[1]}]
            if not calls:
                content = reply.get('content', '') if isinstance(reply, dict) else str(reply)
                return {'status': 'done', 'answer': content or '',
                        'traces': self.calls, 'correlation_id': correlation}
            for call in calls:
                tool_calls += 1
                if tool_calls > self.max_tool_calls:
                    raise AgentBudgetExceeded('tool call budget exceeded')
                name = call.get('name', '') if isinstance(call, dict) else ''
                args = call.get('arguments', {}) if isinstance(call, dict) else {}
                ref = str(args.get('sku') or args.get('external_id')
                            or args.get('q') or '')[:64] if isinstance(args, dict) else ''
                started = time.monotonic()
                try:
                    result = self._run_tool(name, args, self.odoo.channel_code)
                    latency = int((time.monotonic() - started) * 1000)
                    self.calls.append(self._trace(
                        correlation, name, ref, True, latency_ms=latency,
                        summary='args=%s result=%s' % (
                            mask_pii(str(args)[:300]),
                            mask_pii(str(result)[:300]))))
                    messages.append({'role': 'user',
                                     'content': 'Tool %s result: %s' % (
                                         name, mask_pii(str(result)[:2000]))})
                except AgentDenied as exc:
                    latency = int((time.monotonic() - started) * 1000)
                    self.calls.append(self._trace(
                        correlation, (name or 'unknown')[:64], ref, False,
                        str(exc), latency_ms=latency, summary='denied'))
                    messages.append({'role': 'user',
                                     'content': 'Tool %s DENIED: %s' % (name or 'denied', exc)})
                    return {'status': 'denied', 'error': str(exc)[:200],
                            'traces': self.calls, 'correlation_id': correlation}
                except Exception as exc:  # noqa: BLE001 - tool failure is data
                    latency = int((time.monotonic() - started) * 1000)
                    self.calls.append(self._trace(
                        correlation, name, ref, False, '%s: %s' % (
                            type(exc).__name__, str(exc)[:150]),
                        latency_ms=latency, summary='tool error'))
                    messages.append({'role': 'user',
                                     'content': 'Tool %s ERROR: %s' % (name, str(exc)[:300])})
        raise AgentBudgetExceeded('step budget exceeded')

    def run_stream(self, task):
        correlation = uuid.uuid4().hex
        deadline = time.monotonic() + self.budget_seconds
        messages = [{'role': 'system', 'content': SYSTEM_PROMPT},
                    {'role': 'user', 'content': task}]
        tool_calls = 0
        for _step in range(self.max_steps):
            if time.monotonic() > deadline:
                self._trace(correlation, 'catalog.search', '', False,
                            'budget exceeded', approval='na', summary='stopped')
                raise AgentBudgetExceeded('time budget exceeded')
            try:
                full = ''
                for delta in self.llm.chat_stream(messages):
                    if delta:
                        full += delta
                        yield {'type': 'token', 'text': delta,
                               'correlation_id': correlation}
            except LLMError as exc:
                self._trace(correlation, 'catalog.search', '', False, str(exc),
                            summary='llm error')
                yield {'type': 'error', 'error': str(exc)[:200],
                       'correlation_id': correlation}
                return {'status': 'llm_error', 'error': str(exc)[:200],
                        'traces': self.calls, 'correlation_id': correlation}
            if time.monotonic() > deadline:
                raise AgentBudgetExceeded('time budget exceeded')
            calls = None
            parsed = parse_json_tool_call(full or '')
            if parsed is not None:
                calls = [{'name': parsed[0], 'arguments': parsed[1]}]
            if not calls:
                yield {'type': 'done', 'answer': full or '',
                       'traces': self.calls, 'correlation_id': correlation}
                return {'status': 'done', 'answer': full or '',
                        'traces': self.calls, 'correlation_id': correlation}
            for call in calls:
                tool_calls += 1
                if tool_calls > self.max_tool_calls:
                    raise AgentBudgetExceeded('tool call budget exceeded')
                name = call.get('name', '') if isinstance(call, dict) else ''
                args = call.get('arguments', {}) if isinstance(call, dict) else {}
                ref = str(args.get('sku') or args.get('external_id')
                            or args.get('q') or '')[:64] if isinstance(args, dict) else ''
                yield {'type': 'tool', 'name': name, 'args': args,
                       'correlation_id': correlation}
                started = time.monotonic()
                try:
                    result = self._run_tool(name, args, self.odoo.channel_code)
                    latency = int((time.monotonic() - started) * 1000)
                    self.calls.append(self._trace(
                        correlation, name, ref, True, latency_ms=latency,
                        summary='args=%s result=%s' % (
                            mask_pii(str(args)[:300]),
                            mask_pii(str(result)[:300]))))
                    yield {'type': 'result', 'name': name, 'ok': True,
                           'summary': mask_pii(str(result)[:300]),
                           'correlation_id': correlation}
                    messages.append({'role': 'user',
                                     'content': 'Tool %s result: %s' % (
                                         name, mask_pii(str(result)[:2000]))})
                except AgentDenied as exc:
                    latency = int((time.monotonic() - started) * 1000)
                    self.calls.append(self._trace(
                        correlation, (name or 'unknown')[:64], ref, False,
                        str(exc), latency_ms=latency, summary='denied'))
                    messages.append({'role': 'user',
                                     'content': 'Tool %s DENIED: %s' % (name or 'denied', exc)})
                    yield {'type': 'denied', 'error': str(exc)[:200],
                           'correlation_id': correlation}
                    return {'status': 'denied', 'error': str(exc)[:200],
                            'traces': self.calls, 'correlation_id': correlation}
                except Exception as exc:  # noqa: BLE001 - tool failure is data
                    latency = int((time.monotonic() - started) * 1000)
                    self.calls.append(self._trace(
                        correlation, name, ref, False, '%s: %s' % (
                            type(exc).__name__, str(exc)[:150]),
                        latency_ms=latency, summary='tool error'))
                    yield {'type': 'result', 'name': name, 'ok': False,
                           'summary': 'tool error',
                           'correlation_id': correlation}
                    messages.append({'role': 'user',
                                     'content': 'Tool %s ERROR: %s' % (name, str(exc)[:300])})
        raise AgentBudgetExceeded('step budget exceeded')
