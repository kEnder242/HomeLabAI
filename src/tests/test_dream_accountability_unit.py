# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[FEAT-607 / LAB-110] Unit Test: Dream Cycle Telemetry & Accountability Verification
Tests that DreamManager emits structured non-zero telemetry, handles cabinet fallback,
and adheres to BKM-062 Zero-Work Exit Invariant.
"""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from dream_cycle import DreamManager
from nodes.pinky_critic_persona import parse_critic_payload


@pytest.fixture
def mock_archive():
    archive = AsyncMock()
    return archive


@pytest.mark.asyncio
async def test_dream_cycle_stream_synthesis(mock_archive):
    """Verify standard dream cycle with chaotic memories produces PASS telemetry."""
    # Mock stream dump with 3 memories
    stream_resp = MagicMock()
    stream_resp.content = [
        MagicMock(
            text=json.dumps(
                {
                    "documents": ["Memory 1", "Memory 2", "Memory 3"],
                    "ids": ["mem_1", "mem_2", "mem_3"],
                }
            )
        )
    ]
    mock_archive.call_tool.side_effect = [
        stream_resp,  # get_stream_dump
        MagicMock(),  # dream
    ]

    manager = DreamManager(mock_archive)
    # Monkey-patch remote_brain_think to return fast summary
    import dream_cycle

    orig_think = dream_cycle.remote_brain_think
    dream_cycle.remote_brain_think = AsyncMock(
        return_value="Synthesized Diamond Wisdom"
    )

    try:
        telemetry = await manager.run_cycle()
        assert telemetry is not None
        assert telemetry["status"] == "PASS"
        assert telemetry["turns_synthesized"] == 3
        assert telemetry["items_refined"] == 0
        assert telemetry["duration_seconds"] >= 0.0
        assert "timestamp" in telemetry
    finally:
        dream_cycle.remote_brain_think = orig_think


@pytest.mark.asyncio
async def test_dream_cycle_zero_work_fails(mock_archive):
    """Verify BKM-062 Zero-Work Exit Rule: zero turns and zero refinements must NOT be PASS."""
    # Mock empty stream and cabinet with no files
    stream_resp = MagicMock()
    stream_resp.content = [MagicMock(text=json.dumps({"documents": [], "ids": []}))]
    cab_resp = MagicMock()
    cab_resp.content = [MagicMock(text=json.dumps([]))]

    mock_archive.call_tool.side_effect = [
        stream_resp,  # get_stream_dump
        cab_resp,  # list_cabinet
    ]

    manager = DreamManager(mock_archive)
    telemetry = await manager.run_cycle()
    assert telemetry is not None
    assert telemetry["status"] in ("FAIL", "DEGRADED")
    assert telemetry["turns_synthesized"] == 0
    assert telemetry["items_refined"] == 0
    assert telemetry["error"] is not None


class TestCriticEngineErrorGuard:
    """[FEAT-035] Critic aborts with score=0 on upstream engine failures."""

    def test_engine_error_prefixes_and_warmup_stub_yield_zero_slop(self) -> None:
        """ENGINE_ERROR_PREFIXES and the warmup stub marker abort with score 0 + slop_found."""
        inputs = [
            "Error: vLLM candidate engine crashed during critic call",
            "Error: All candidate engines are unavailable right now",
            "Server disconnected mid-inference for critic turn",
            "The local engine is warming its anchors right now.",
        ]
        for text in inputs:
            result = parse_critic_payload(text)
            assert result.score == 0, f"score must be 0 for input {text!r}"
            assert result.slop_found is True, f"slop_found must be True for input {text!r}"
            assert result.cartoon_retort == "[ENGINE_ERROR] Critic aborted due to upstream inference failure"


@pytest.mark.asyncio
async def test_concurrent_remote_brain_think_serializes_strictly() -> None:
    """Concurrent remote_brain_think() calls serialize strictly (max overlap == 1)."""
    import asyncio

    import dream_cycle

    state = {"current": 0, "max_overlap": 0}

    class _FakeResponse:
        def __init__(self, status: int, payload: dict):
            self.status = status
            self._payload = payload

        async def json(self) -> dict:
            return self._payload

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _FakeClientSession:
        def __init__(self) -> None:
            state["current"] += 1
            state["max_overlap"] = max(state["max_overlap"], state["current"])

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            state["current"] -= 1
            return False

        def post(self, *args, **kwargs):
            return _FakeResponse(200, {"status": "QUEUED", "id": "intent-1"})

        def get(self, *args, **kwargs):
            return _FakeResponse(200, {"round_table_active": False})

    original = dream_cycle.aiohttp.ClientSession
    dream_cycle.aiohttp.ClientSession = _FakeClientSession
    try:
        results = await asyncio.gather(
            dream_cycle.remote_brain_think("p1", "c1", wait_for_idle=True, poll_interval_s=0.001, max_wait_s=1.0),
            dream_cycle.remote_brain_think("p2", "c2", wait_for_idle=True, poll_interval_s=0.001, max_wait_s=1.0),
            dream_cycle.remote_brain_think("p3", "c3", wait_for_idle=True, poll_interval_s=0.001, max_wait_s=1.0),
        )
    finally:
        dream_cycle.aiohttp.ClientSession = original

    assert all(r == "Intent intent-1 queued for synthesis." for r in results)
    assert state["max_overlap"] == 1


def test_parse_critic_payload_none_returns_blank_fallback() -> None:
    """parse_critic_payload(None) returns the safe blank fallback."""
    result = parse_critic_payload(None)
    assert result.cartoon_retort == "Narf! The critic drew a blank."
    assert result.critique_suggestions == []


def test_parse_critic_payload_non_json_prose_keeps_case3_fallback() -> None:
    """Normal non-JSON prose falls through to the Case 3 fallback."""
    result = parse_critic_payload("This is just normal prose criticism without JSON.")
    assert result.cartoon_retort == "This is just normal prose criticism without JSON."
    assert result.critique_suggestions == ["LLM returned unstructured payload."]


@pytest.mark.asyncio
async def test_wait_for_foyer_turn_idle_tracks_intent_id() -> None:
    """[SPR-116.16] _wait_for_foyer_turn_idle waits while intent_id is pending/active then returns immediately."""
    import dream_cycle

    responses = [
        {"round_table_active": True, "pending_intent_ids": ["req-42"], "active_turn_ids": []},
        {"round_table_active": True, "pending_intent_ids": [], "active_turn_ids": ["req-42"]},
        {"round_table_active": False, "pending_intent_ids": [], "active_turn_ids": []},
    ]
    calls = {"n": 0}

    class _FakeResp:
        def __init__(self, payload: dict):
            self.status = 200
            self._payload = payload

        async def json(self) -> dict:
            return self._payload

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _FakeSession:
        def get(self, *args, **kwargs):
            idx = min(calls["n"], len(responses) - 1)
            calls["n"] += 1
            return _FakeResp(responses[idx])

    ok = await dream_cycle._wait_for_foyer_turn_idle(
        _FakeSession(), poll_interval_s=0.001, max_wait_s=1.0, intent_id="req-42"
    )
    assert ok is True
    assert calls["n"] == 3
