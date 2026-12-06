# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""[SPR-117.6] M5 Air oMLX REST API Alignment & Telemetry Characterization Tests.

Verifies:
1. M5-Local-oMLX control_api.py payload normalization (legacy thinking-suppression
   aliases & structured response_format map cleanly to reasoning_effort="minimal"
   while preserving explicit valid efforts).
2. Headroom lossy compression bypasses structured response_format payloads.
3. Completion telemetry captures TTFT, generation tok/s, and reasoning-vs-content ratio.
4. HomeLabAI loader.py sends reasoning_effort="minimal", repetition_penalty=1.0, and
   compress=False for structured OMLX requests, and preserves explicit caller effort.
5. CognitiveHub._dispatch_kender_triage() sends Tess-4.5 calibrated arguments
   (max_tokens=512, temperature=0.25, repetition_penalty=1.0, reasoning_effort="minimal").
"""

import importlib.util
import json
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

CONTROL_API_PATH = "/home/jallred/M5-Local-oMLX/control_api.py"


def _load_control_api():
    if not os.path.exists(CONTROL_API_PATH):
        pytest.skip(f"control_api.py not present at {CONTROL_API_PATH}")
    spec = importlib.util.spec_from_file_location("m5_control_api", CONTROL_API_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestControlApiNormalization:
    """Verify M5 Air control_api.py aligns legacy options with oMLX v0.8.5 / Tess-4.5."""

    def test_legacy_suppress_flags_map_to_minimal(self):
        mod = _load_control_api()
        for legacy in (
            {"think": False},
            {"enable_thinking": False},
            {"chat_template_kwargs": {"enable_thinking": False}},
            {"extra_body": {"enable_thinking": False}},
            {"extra_body": {"think": False}},
            {"reasoning_effort": "none"},
            {"reasoning_effort": "off"},
        ):
            out = mod.normalize_chat_payload(legacy)
            assert out["reasoning_effort"] == "minimal", (
                f"Expected legacy payload {legacy} to normalize to reasoning_effort='minimal'"
            )

    def test_structured_response_format_defaults_to_minimal(self):
        mod = _load_control_api()
        payload = {
            "model": "default",
            "messages": [{"role": "user", "content": "classify"}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "t"}},
        }
        out = mod.normalize_chat_payload(payload)
        assert out["reasoning_effort"] == "minimal"

    def test_explicit_valid_reasoning_effort_preserved(self):
        mod = _load_control_api()
        for level in ("minimal", "low", "medium", "high", "xhigh"):
            out = mod.normalize_chat_payload(
                {
                    "think": False,
                    "reasoning_effort": level,
                    "response_format": {"type": "json_schema"},
                }
            )
            assert out["reasoning_effort"] == level

    def test_plain_chat_without_flags_unchanged(self):
        mod = _load_control_api()
        payload = {"model": "default", "messages": [{"role": "user", "content": "hello"}]}
        out = mod.normalize_chat_payload(payload)
        assert "reasoning_effort" not in out

    def test_headroom_compress_skipped_for_response_format(self):
        mod = _load_control_api()
        msgs = [{"role": "user", "content": "A" * 5000}]
        assert mod.should_skip_headroom_compress({"response_format": {"type": "json_schema"}}, msgs) is True
        assert mod.should_skip_headroom_compress({"compress": False}, msgs) is True
        assert mod.should_skip_headroom_compress({"tools": [{"name": "x"}]}, msgs) is True
        assert mod.should_skip_headroom_compress({}, msgs) is False

    def test_record_completion_telemetry_metrics(self):
        mod = _load_control_api()
        body = {
            "usage": {
                "prompt_tokens": 820,
                "completion_tokens": 260,
                "completion_tokens_details": {"reasoning_tokens": 130},
                "time_to_first_token": 0.085,
                "generation_tokens_per_second": 34.56,
            }
        }
        snap = mod.record_completion_telemetry(body, elapsed_ms=9120.44)
        assert snap["wall_ms"] == 9120.4
        assert snap["ttft_ms"] == 85.0
        assert snap["gen_tok_s"] == 34.56
        assert snap["prompt_tokens"] == 820
        assert snap["completion_tokens"] == 260
        assert snap["reasoning_tokens"] == 130
        assert snap["reasoning_ratio"] == 0.5
        status = mod.get_current_status()
        assert status["default_reasoning_effort"] == "minimal"
        assert "minimal" in status["supported_reasoning_efforts"]
        assert status["last_telemetry"]["reasoning_tokens"] == 130


class TestHomeLabOmlxPayloadIntegration:
    """Verify HomeLabAI sends Tess-4.5 compatible payloads to M5 Air."""

    @pytest.mark.asyncio
    async def test_loader_omlx_structured_payload_defaults(self):
        from nodes.loader import BicameralNode

        node = BicameralNode("Thought", "Test prompt")
        node._engine_cache = {
            "url": "http://192.168.1.46:8002/v1/chat/completions",
            "model": "default",
            "type": "OMLX",
            "available": ["default"],
            "max_model_len": 262144,
            "host": "m5_air",
        }
        node._last_probe = 10**12

        captured = {}

        class _FakeStream:
            def __init__(self, lines):
                self._lines = iter(lines)

            def __aiter__(self):
                return self

            async def __anext__(self):
                try:
                    return next(self._lines)
                except StopIteration:
                    raise StopAsyncIteration

        class _FakeResponse:
            status = 200

            def __init__(self):
                chunk = {
                    "choices": [{"delta": {"content": '{"vibe":"HISTORICAL","domain":"work_history"}'}}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 20},
                }
                self.content = _FakeStream([
                    f"data: {json.dumps(chunk)}\n".encode(),
                    b"data: [DONE]\n",
                ])

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class _FakeSession:
            def post(self, url, json=None, timeout=None):
                captured["url"] = url
                captured["payload"] = json
                return _FakeResponse()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        schema = {"type": "json_schema", "json_schema": {"name": "triage", "schema": {"type": "object"}}}
        with patch("nodes.loader.aiohttp.ClientSession", return_value=_FakeSession()):
            out = ""
            async for tok in node.generate_response(
                "Tell me about my 2019 work",
                max_tokens=512,
                temperature=0.25,
                repetition_penalty=1.25,
                response_format=schema,
            ):
                out += tok

        assert "HISTORICAL" in out
        p = captured["payload"]
        assert p["reasoning_effort"] == "minimal"
        assert p["extra_body"]["reasoning_effort"] == "minimal"
        assert p["repetition_penalty"] == 1.0
        assert p["compress"] is False
        assert p["response_format"] == schema

    @pytest.mark.asyncio
    async def test_loader_omlx_respects_explicit_reasoning_effort(self):
        from nodes.loader import BicameralNode

        node = BicameralNode("Thought", "Test prompt")
        node._engine_cache = {
            "url": "http://192.168.1.46:8002/v1/chat/completions",
            "model": "default",
            "type": "OMLX",
            "available": ["default"],
            "max_model_len": 262144,
            "host": "m5_air",
        }
        node._last_probe = 10**12
        captured = {}

        class _FakeStream:
            def __init__(self, lines):
                self._lines = iter(lines)

            def __aiter__(self):
                return self

            async def __anext__(self):
                try:
                    return next(self._lines)
                except StopIteration:
                    raise StopAsyncIteration

        class _FakeResponse:
            status = 200

            def __init__(self):
                chunk = {"choices": [{"delta": {"content": "Deep analysis"}}]}
                self.content = _FakeStream([f"data: {json.dumps(chunk)}\n".encode(), b"data: [DONE]\n"])

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class _FakeSession:
            def post(self, url, json=None, timeout=None):
                captured["payload"] = json
                return _FakeResponse()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        with patch("nodes.loader.aiohttp.ClientSession", return_value=_FakeSession()):
            out = ""
            async for tok in node.generate_response(
                "Analyze deep architecture",
                reasoning_effort="high",
            ):
                out += tok

        assert "Deep analysis" in out
        assert captured["payload"]["reasoning_effort"] == "high"
        assert captured["payload"]["extra_body"]["reasoning_effort"] == "high"
        assert "compress" not in captured["payload"]

    @pytest.mark.asyncio
    async def test_dispatch_kender_triage_uses_calibrated_tess45_params(self):
        from logic.cognitive_hub import CognitiveHub

        hub = CognitiveHub.__new__(CognitiveHub)
        fake_res = MagicMock()
        fake_res.content = [MagicMock(text='{"vibe":"HISTORICAL","domain":"work_history"}')]
        fake_thought = MagicMock()
        fake_thought.call_tool = AsyncMock(return_value=fake_res)
        hub.residents = {"thought": fake_thought}
        hub.bridge_signal_clean = lambda s: s

        schema = {"type": "json_schema", "json_schema": {"name": "triage"}}
        out = await hub._dispatch_kender_triage("query", "ctx", schema, "req-117-6")

        assert "work_history" in out
        _, kwargs = fake_thought.call_tool.call_args
        args = kwargs["arguments"]
        assert args["max_tokens"] == 512
        assert args["temperature"] == 0.25
        assert args["repetition_penalty"] == 1.0
        assert args["reasoning_effort"] == "minimal"
        assert args["response_format"] == schema
