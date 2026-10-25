"""Live LLM check against the 9router OpenAI-compatible endpoint.

Skipped unless LIVE_LLM=1. Uses the model under test; asserts a real
completion comes back. Records evidence, never gates the default suite.
"""
import os

import pytest

from ai_gateway.llm import LLMClient

pytestmark = pytest.mark.skipif(os.environ.get('LIVE_LLM') != '1',
                                reason='needs LIVE_LLM=1 + router credentials')


def test_live_chat():
    client = LLMClient(timeout=60.0)
    assert client.base_url and client.api_key and client.model, \
        'set LLM_BASE_URL, LLM_API_KEY, LLM_MODEL'
    reply = client.chat([{'role': 'user', 'content': 'reply with exactly: alive'}],
                        max_tokens=20)
    content = (reply.get('content') or '')
    assert content.strip(), reply
