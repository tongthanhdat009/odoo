"""Capped agent loop. The LLM proposes; only allowlisted tools run.

Invariants (also asserted by the 50 eval cases):
- tool name must be in ALLOWLIST or the call is denied and logged;
- every tool call is scoped to the agent's channel_code;
- trace summaries are PII-masked text, never chain-of-thought;
- the loop always stops: max steps, max tool calls, time budget.
"""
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
        messages = [{'role': 'user', 'content': task}]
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
                return {'status': 'done', 'answer': content,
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
                    messages.append({'role': 'tool', 'name': name,
                                     'content': mask_pii(str(result)[:2000])})
                except AgentDenied as exc:
                    latency = int((time.monotonic() - started) * 1000)
                    self.calls.append(self._trace(
                        correlation, (name or 'unknown')[:64], ref, False,
                        str(exc), latency_ms=latency, summary='denied'))
                    messages.append({'role': 'tool', 'name': name or 'denied',
                                     'content': 'DENIED: %s' % exc})
                    return {'status': 'denied', 'error': str(exc)[:200],
                            'traces': self.calls, 'correlation_id': correlation}
                except Exception as exc:  # noqa: BLE001 - tool failure is data
                    latency = int((time.monotonic() - started) * 1000)
                    self.calls.append(self._trace(
                        correlation, name, ref, False, '%s: %s' % (
                            type(exc).__name__, str(exc)[:150]),
                        latency_ms=latency, summary='tool error'))
                    messages.append({'role': 'tool', 'name': name,
                                     'content': 'ERROR: %s' % str(exc)[:300]})
        raise AgentBudgetExceeded('step budget exceeded')
