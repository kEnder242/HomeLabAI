# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[Story 116.17 / FEAT-691] Format-Bleed Canary & Post-Delivery Reverse-Delta Wire Truth.

Verifies:
  1. Concurrent same-node stream isolation (stream_id-buffer isolation).
  2. hasattr(CognitiveHub, 'evaluate_grounding') is False (legacy method excised).
  3. Bleed detection flags format_bleed_detected / wire_delta_mismatch.
  4. Clean evaluate_wire_truth pass completes in < 5 ms.
  5. probe_deliberation_circuit wire-truth integration (pass with clean, fail with bleed/delta).
"""

import asyncio
import json
import os
import sys
import time
from unittest.mock import MagicMock

import pytest

# Ensure src is on path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from logic.cognitive_hub import CognitiveHub, evaluate_wire_truth


# ---------------------------------------------------------------------------
# FEAT-691 evaluate_wire_truth canary
# ---------------------------------------------------------------------------
class TestEvaluateWireTruth:
    """Post-delivery reverse-delta & format-bleed canary (no streaming delay)."""

    def test_clean_text_passes_and_is_fast(self):
        """Clean text: no bleed flags, completes in < 5 ms.
        Similar texts so SequenceMatcher ratio >= 0.98."""
        judge_input = "The firmware is v2.3"
        delivered = "The firmware is v2.3"
        start = time.perf_counter()
        result = evaluate_wire_truth(judge_input, delivered)
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        assert result["format_bleed_detected"] is False
        assert result["wire_delta_mismatch"] is False
        assert result["passed"] is True
        assert 0.0 <= result["sequence_ratio"] <= 1.0
        assert result["sequence_ratio"] >= 0.98, f"ratio {result['sequence_ratio']} < 0.98"
        assert elapsed_ms < 5.0, f"too slow: {elapsed_ms:.2f} ms"

    def test_bleed_detected_on_leaked_critic_json_keys(self):
        """Leaked critic JSON keys flag format_bleed_detected=True."""
        judge_input = "Review this output"
        delivered = 'Here is my take: {"score": 4, "reason": "looks ok"}'
        result = evaluate_wire_truth(judge_input, delivered)
        assert result["format_bleed_detected"] is True
        assert result["passed"] is False

    def test_bleed_detected_on_verdict_key(self):
        """Leaked 'verdict' critic key flags format_bleed_detected=True."""
        judge_input = "Review this output"
        delivered = 'Decision: {"verdict": "approved"}'
        result = evaluate_wire_truth(judge_input, delivered)
        assert result["format_bleed_detected"] is True
        assert result["passed"] is False

    def test_bleed_detected_on_raw_xml_tool_tags(self):
        """Raw XML tool tags flag format_bleed_detected=True."""
        judge_input = "Review this output"
        delivered = "Findings: well done </tool_call>"
        result = evaluate_wire_truth(judge_input, delivered)
        assert result["format_bleed_detected"] is True
        assert result["passed"] is False

    def test_wire_delta_mismatch_below_ratio(self):
        """SequenceMatcher ratio < 0.98 flags wire_delta_mismatch=True."""
        judge_input = "The firmware is v2.3"
        delivered = "Totally unrelated words about clouds"
        result = evaluate_wire_truth(judge_input, delivered)
        assert result["wire_delta_mismatch"] is True
        assert result["passed"] is False


# ---------------------------------------------------------------------------
# Legacy evaluate_grounding excision
# ---------------------------------------------------------------------------
class TestEvaluateGroundingExcision:
    """Legacy evaluate_grounding() must no longer exist on CognitiveHub."""

    def test_evaluate_grounding_is_excised(self):
        assert hasattr(CognitiveHub, "evaluate_grounding") is False


# ---------------------------------------------------------------------------
# Concurrent same-node stream isolation (stream_id buffer isolation)
# ---------------------------------------------------------------------------
def _make_hub():
    residents = {}
    broadcast_cb = lambda m: None  # sync no-op
    sensory = MagicMock()
    get_vram = MagicMock(return_value=True)
    trigger_morning = MagicMock()
    hub = CognitiveHub(
        residents=residents,
        broadcast_callback=broadcast_cb,
        sensory_manager=sensory,
        get_vram_status=get_vram,
        trigger_morning_briefing=trigger_morning,
    )
    hub.session_buffers = {}
    hub.current_interest = 0.0
    return hub


def _run_async(coro):
    """Run an async coroutine synchronously via a fresh event loop."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class TestStreamBufferIsolation:
    """[FEAT-691] Per-invocation stream_id isolates concurrent stream buffers."""

    def test_handle_stream_token_keys_include_stream_id(self):
        hub = _make_hub()
        hub.session_buffers = {}

        data_a = {
            "brain_source": "brain",
            "source": "brain",
            "brain": "alpha token",
            "request_id": "req-1",
            "stream_id": "stream-AAAA",
        }
        data_b = {
            "brain_source": "brain",
            "source": "brain",
            "brain": "beta token",
            "request_id": "req-1",
            "stream_id": "stream-BBBB",
        }

        # Pre-initialize buf_keys so handle_stream_token append works
        key_a = f"{data_a['request_id']}_{data_a['brain_source']}_{data_a['stream_id']}"
        key_b = f"{data_b['request_id']}_{data_b['brain_source']}_{data_b['stream_id']}"
        hub.session_buffers[key_a] = ""
        hub.session_buffers[key_b] = ""

        _run_async(hub.handle_stream_token(data_a))
        _run_async(hub.handle_stream_token(data_b))

        assert key_a in hub.session_buffers
        assert key_b in hub.session_buffers
        assert key_a != key_b
        assert hub.session_buffers[key_a] == "alpha token"
        assert hub.session_buffers[key_b] == "beta token"

    def test_handle_stream_token_fallback_without_stream_id(self):
        hub = _make_hub()
        hub.session_buffers = {}

        data_no_stream = {
            "brain_source": "brain",
            "source": "brain",
            "brain": "token no stream id",
            "request_id": "req-1",
        }
        key = f"{data_no_stream['request_id']}_{data_no_stream['brain_source']}"
        hub.session_buffers[key] = ""

        _run_async(hub.handle_stream_token(data_no_stream))

        assert key in hub.session_buffers
        assert hub.session_buffers[key] == "token no stream id"

    def test_concurrent_same_node_streams_isolate(self):
        hub = _make_hub()
        hub.session_buffers = {}

        # Pre-initialize the two buffer keys for the concurrent stream_ids
        key_one = "req-concurrent_brain_stream-CCCC"
        key_two = "req-concurrent_brain_stream-DDDD"
        hub.session_buffers[key_one] = ""
        hub.session_buffers[key_two] = ""

        async def push(token_text, stream_id):
            await hub.handle_stream_token(
                {
                    "brain_source": "brain",
                    "source": "brain",
                    "brain": token_text,
                    "request_id": "req-concurrent",
                    "stream_id": stream_id,
                }
            )

        async def main():
            await asyncio.gather(
                push("concurrent token one", "stream-CCCC"),
                push("concurrent token two", "stream-DDDD"),
            )

        _run_async(main())

        assert key_one in hub.session_buffers
        assert key_two in hub.session_buffers
        assert key_one != key_two
        assert hub.session_buffers[key_one] == "concurrent token one"
        assert hub.session_buffers[key_two] == "concurrent token two"


# ---------------------------------------------------------------------------
# probe_deliberation_circuit wire-truth integration tests
# ---------------------------------------------------------------------------
class TestProbeWireTruthIntegration:
    """Verify probe_deliberation_circuit wire-truth behavior:
    - PASSES when judge_score >= 0.70 with clean delivered text
      (even when topic != judge_critique)
    - FAILS when bleed or wire_delta_mismatch is flagged.
    """

    @staticmethod
    def _make_mock_session(event_id="test-event-123"):
        """Create a mock aiohttp session for /inject endpoint."""

        class MockResponse:
            status = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def json(self):
                return {"id": event_id}

        class MockSession:
            def post(self, url, **kwargs):
                return MockResponse()

        return MockSession()

    @staticmethod
    def _write_stage_ledger(path, entries):
        with open(path, "w") as f:
            for e in entries:
                f.write(json.dumps(e) + "\n")

    @staticmethod
    def _write_judge_backpressure(path, entries):
        with open(path, "w") as f:
            for e in entries:
                f.write(json.dumps(e) + "\n")

    @staticmethod
    def _setup_monkeypatches(monkeypatch, tmp_path):
        """Redirect module-level constants to temp files."""
        import infra.probe_round_table_accountability as probe_mod

        stage_ledger = tmp_path / "stage_ledger.jsonl"
        judge_backpressure = tmp_path / "judge_backpressure.jsonl"

        monkeypatch.setattr(probe_mod, "STAGE_LEDGER_PATH", str(stage_ledger))
        monkeypatch.setattr(probe_mod, "JUDGE_BACKPRESSURE_PATH", str(judge_backpressure))

        # Redirect journal ledger by setting HOME to tmp_path
        monkeypatch.setenv("HOME", str(tmp_path))

        return stage_ledger, judge_backpressure

    def test_probe_passes_with_clean_wire_truth(self, monkeypatch, tmp_path):
        """probe_deliberation_circuit PASSES when judge_score >= 0.70
        and wire_truth is clean (even when topic != judge_critique)."""
        event_id = "test-event-clean"
        self._setup_monkeypatches(monkeypatch, tmp_path)

        import infra.probe_round_table_accountability as probe_mod

        stage_ledger = probe_mod.STAGE_LEDGER_PATH
        judge_backpressure = probe_mod.JUDGE_BACKPRESSURE_PATH

        # Stage ledger: triage COMPLETED + clean wire_truth entry
        self._write_stage_ledger(stage_ledger, [
            {
                "stage": "triage",
                "status": "COMPLETED",
                "detail": "triage_complete",
                "event_id": event_id,
                "request_id": event_id,
            },
            {
                "event_id": event_id,
                "stage": "wire_truth",
                "status": "COMPLETED",
                "wire_truth": {
                    "format_bleed_detected": False,
                    "wire_delta_mismatch": False,
                    "sequence_ratio": 0.99,
                    "passed": True,
                },
            },
        ])

        # Judge backpressure: Pinky sovereign judge with score >= 0.70
        self._write_judge_backpressure(judge_backpressure, [
            {
                "request_id": event_id,
                "source": "Pinky (Response)",
                "score": 0.85,
                "critique": "VERIFIED",
            },
        ])

        session = self._make_mock_session(event_id)
        result = _run_async(
            probe_mod.probe_deliberation_circuit(
                session, "http://fake", topic="some random topic", max_wait_seconds=1.0
            )
        )

        assert result["status"] == "PASS"
        assert result["critic_score"] == 0.85
        assert result["sovereign_quorum"] is True
        assert result["event_id"] == event_id

    def test_probe_fails_on_wire_delta_mismatch(self, monkeypatch, tmp_path):
        """probe_deliberation_circuit FAILS when wire_delta_mismatch is flagged."""
        event_id = "test-event-delta"
        self._setup_monkeypatches(monkeypatch, tmp_path)

        import infra.probe_round_table_accountability as probe_mod

        stage_ledger = probe_mod.STAGE_LEDGER_PATH
        judge_backpressure = probe_mod.JUDGE_BACKPRESSURE_PATH

        # Stage ledger: triage COMPLETED + wire_truth with delta mismatch
        self._write_stage_ledger(stage_ledger, [
            {
                "stage": "triage",
                "status": "COMPLETED",
                "detail": "triage_complete",
                "event_id": event_id,
                "request_id": event_id,
            },
            {
                "event_id": event_id,
                "stage": "wire_truth",
                "status": "COMPLETED",
                "wire_truth": {
                    "format_bleed_detected": False,
                    "wire_delta_mismatch": True,
                    "sequence_ratio": 0.45,
                    "passed": False,
                },
            },
        ])

        # Judge backpressure: Pinky sovereign judge with score >= 0.70
        self._write_judge_backpressure(judge_backpressure, [
            {
                "request_id": event_id,
                "source": "Pinky (Response)",
                "score": 0.85,
                "critique": "VERIFIED",
            },
        ])

        session = self._make_mock_session(event_id)
        result = _run_async(
            probe_mod.probe_deliberation_circuit(
                session, "http://fake", topic="some random topic", max_wait_seconds=1.0
            )
        )

        assert result["status"] == "FAIL"
        assert result["critic_score"] == 0.85
        assert "wire truth canary failed" in result["error"]
        assert "delta=True" in result["error"]

    def test_probe_fails_on_format_bleed(self, monkeypatch, tmp_path):
        """probe_deliberation_circuit FAILS when format_bleed_detected is flagged."""
        event_id = "test-event-bleed"
        self._setup_monkeypatches(monkeypatch, tmp_path)

        import infra.probe_round_table_accountability as probe_mod

        stage_ledger = probe_mod.STAGE_LEDGER_PATH
        judge_backpressure = probe_mod.JUDGE_BACKPRESSURE_PATH

        # Stage ledger: triage COMPLETED + wire_truth with format bleed
        self._write_stage_ledger(stage_ledger, [
            {
                "stage": "triage",
                "status": "COMPLETED",
                "detail": "triage_complete",
                "event_id": event_id,
                "request_id": event_id,
            },
            {
                "event_id": event_id,
                "stage": "wire_truth",
                "status": "COMPLETED",
                "wire_truth": {
                    "format_bleed_detected": True,
                    "wire_delta_mismatch": False,
                    "sequence_ratio": 0.95,
                    "passed": False,
                },
            },
        ])

        # Judge backpressure: Pinky sovereign judge with score >= 0.70
        self._write_judge_backpressure(judge_backpressure, [
            {
                "request_id": event_id,
                "source": "Pinky (Response)",
                "score": 0.85,
                "critique": "VERIFIED",
            },
        ])

        session = self._make_mock_session(event_id)
        result = _run_async(
            probe_mod.probe_deliberation_circuit(
                session, "http://fake", topic="some random topic", max_wait_seconds=1.0
            )
        )

        assert result["status"] == "FAIL"
        assert result["critic_score"] == 0.85
        assert "wire truth canary failed" in result["error"]
        assert "bleed=True" in result["error"]


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-v"]))


class TestEntailmentAuditWireTruthApplesToApples:
    """[FEAT-691] Regression: Pinky's reaction to Deep Thought's synthesis must NOT
    false-trigger wire_delta_mismatch, while genuine wire bleed still hard-fails."""

    def test_execute_dispatch_returns_sanitized_wire_text(self):
        hub = _make_hub()
        sent = []

        async def _capture(msg):
            sent.append(msg)

        hub.broadcast = _capture
        wire_text = _run_async(
            hub.execute_dispatch("GPU 0 is healthy at 33°C.", "Pinky (Coherence Critic)", final=True)
        )
        assert wire_text == "GPU 0 is healthy at 33°C."
        assert sent[-1]["brain"] == wire_text

    def test_distinct_pinky_reaction_does_not_false_flag_delta(self, tmp_path, monkeypatch):
        """When Pinky reacts in her own words to Deep Thought's synthesis,
        wire_truth compares chat_delivery vs dispatched wire text (not strategic_response)."""
        import builtins

        hub = _make_hub()
        hub.residents["pinky"] = MagicMock()
        wire_frames = []

        async def _capture(msg):
            wire_frames.append(msg)

        hub.broadcast = _capture

        async def _fake_stream(*args, **kwargs):
            yield '{"score": 4, "slop_found": false, "reasoning": "grounded", "cartoon_retort": "Narf! GPU 0 looks cool and happy at 33C, Brain!"}'

        hub._process_node_stream = _fake_stream
        hub.turn_thought_trace = {}

        real_open = builtins.open
        tmp_ledger = tmp_path / "foyer_stage_ledger.jsonl"

        def _redirect_open(path, *args, **kwargs):
            if str(path).endswith("foyer_stage_ledger.jsonl"):
                return real_open(tmp_ledger, *args, **kwargs)
            return real_open(path, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", _redirect_open)

        _run_async(
            hub.step_entailment_audit(
                "Check GPU thermals",
                "Deep Thought",
                "Formal Deep Thought architectural synthesis: RTX 2080 Ti telemetry confirms 33C die temperature and 81% VRAM residency under BKM-035.",
                "GPU 0 33C VRAM 81%",
                0.8,
                request_id="req-wt-clean",
            )
        )

        wt_frames = [f for f in wire_frames if f.get("brain_source") == "System (Wire Truth)"]
        assert len(wt_frames) == 1
        wt = wt_frames[0]["wire_truth"]
        assert wt["format_bleed_detected"] is False
        assert wt["wire_delta_mismatch"] is False
        assert wt["passed"] is True
        assert wt["sequence_ratio"] >= 0.98

    def test_leaked_json_in_pinky_delivery_still_flags_bleed(self, tmp_path, monkeypatch):
        """Genuine format bleed on the dispatched chat wire still fails the canary."""
        import builtins

        hub = _make_hub()
        hub.residents["pinky"] = MagicMock()
        wire_frames = []

        async def _capture(msg):
            wire_frames.append(msg)

        hub.broadcast = _capture

        async def _fake_stream(*args, **kwargs):
            yield '{"score": 4, "slop_found": false, "reasoning": "ok", "cartoon_retort": "Look Brain: {\\"score\\": 4, \\"verdict\\": \\"ok\\"}"}'

        hub._process_node_stream = _fake_stream
        hub.turn_thought_trace = {}

        real_open = builtins.open
        tmp_ledger = tmp_path / "foyer_stage_ledger.jsonl"

        def _redirect_open(path, *args, **kwargs):
            if str(path).endswith("foyer_stage_ledger.jsonl"):
                return real_open(tmp_ledger, *args, **kwargs)
            return real_open(path, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", _redirect_open)

        _run_async(
            hub.step_entailment_audit(
                "Check GPU thermals",
                "Deep Thought",
                "Deep Thought formal synthesis.",
                "GPU 0 33C",
                0.8,
                request_id="req-wt-bleed",
            )
        )

        wt_frames = [f for f in wire_frames if f.get("brain_source") == "System (Wire Truth)"]
        assert len(wt_frames) == 1
        wt = wt_frames[0]["wire_truth"]
        assert wt["format_bleed_detected"] is True
        assert wt["passed"] is False
