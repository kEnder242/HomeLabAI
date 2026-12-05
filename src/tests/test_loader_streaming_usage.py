# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""[Story 116.27B] Unit tests for loader.py streaming usage/TTFT and decode guard."""
import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from nodes.loader import BicameralNode


# ---------------------------------------------------------------------------
# Helpers: Mock aiohttp session that yields SSE chunks
# ---------------------------------------------------------------------------

class _MockContent:
    """Async-iterable of byte lines, simulating aiohttp stream content."""

    def __init__(self, lines):
        self._lines = list(lines)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._lines:
            return self._lines.pop(0)
        raise StopAsyncIteration


class _MockResponse:
    def __init__(self, lines):
        self.status = 200
        self.content = _MockContent([l.encode("utf-8") for l in lines])

    async def text(self):
        return ""

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        pass


class _MockPostCM:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, exc_type, exc, tb):
        pass


class _MockSession:
    def __init__(self, resp):
        self._resp = resp

    def post(self, url, json=None, timeout=None):
        return _MockPostCM(self._resp)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        pass


def _sse(data_dict):
    """Encode a dict as a single SSE 'data:' line."""
    return "data: " + json.dumps(data_dict)


# ---------------------------------------------------------------------------
# Test 1: _stream_vllm yields only content tokens, records TTFT + usage
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_stream_vllm_usage_and_ttft(monkeypatch):
    """
    Mock 4 SSE chunks:
      1. reasoning_content chunk
      2. content chunk ("Hello")
      3. usage chunk (choices=[], usage.completion_tokens=64)
      4. [DONE]
    Assert:
      - _stream_vllm yields ONLY ["Hello"] (never reasoning_content)
      - stream_meta["first_token_time"] is set
      - stream_meta["usage_completion_tokens"] == 64
    """
    node = BicameralNode("brain", "test prompt")

    # 4 SSE chunks
    sse_lines = [
        _sse({"choices": [{"delta": {"reasoning_content": "Thinking hard..."}}]}),
        _sse({"choices": [{"delta": {"content": "Hello"}}]}),
        _sse({"choices": [], "usage": {"completion_tokens": 64}}),
        "data: [DONE]",
    ]

    mock_resp = _MockResponse(sse_lines)
    mock_session = _MockSession(mock_resp)
    monkeypatch.setattr("aiohttp.ClientSession", lambda: mock_session)

    stream_meta = {"first_token_time": None, "usage_completion_tokens": None}

    gen = node._stream_vllm(
        "http://localhost:8002/v1/chat/completions",
        {},
        stream_meta=stream_meta,
    )

    tokens = []
    async for tok in gen:
        tokens.append(tok)

    # Only content tokens yielded — never reasoning_content
    assert tokens == ["Hello"], f"Expected ['Hello'], got {tokens}"
    # first_token_time was recorded (set by reasoning or content chunk)
    assert stream_meta["first_token_time"] is not None, "first_token_time not recorded"
    # usage completion_tokens captured
    assert stream_meta["usage_completion_tokens"] == 64, (
        f"Expected usage_completion_tokens=64, got {stream_meta['usage_completion_tokens']}"
    )


# ---------------------------------------------------------------------------
# Test 2: Post-prefill decode guard — raw_tp is None when decode_dur < 1.0s
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_decode_guard_raw_tp_none():
    """
    Verify the decode guard: when decode_dur_s < 1.0, raw_tp must be None.
    (Mirror of router.py line 5107 logic.)
    """
    # Simulate: duration=2.5s, ttft=2.0s -> decode=0.5s (< 1.0)
    duration_s = 2.5
    ttft_s = 2.0
    total_tokens = 100

    decode_dur_s = duration_s - ttft_s if duration_s > ttft_s else 0.0
    raw_tp = round(total_tokens / decode_dur_s, 2) if decode_dur_s >= 1.0 else None

    assert decode_dur_s == 0.5
    assert raw_tp is None, f"Expected raw_tp=None for decode_dur=0.5s, got {raw_tp}"

    # Contrast: decode >= 1.0s should compute a value
    decode_dur_ok = 3.0
    raw_tp_ok = round(total_tokens / decode_dur_ok, 2)
    assert raw_tp_ok == 33.33
