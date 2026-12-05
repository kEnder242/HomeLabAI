# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[FEAT-607 / LAB-110] Unit Test: Dream Cycle Telemetry & Accountability Verification
Tests that DreamManager emits structured non-zero telemetry, handles cabinet fallback,
and adheres to BKM-062 Zero-Work Exit Invariant.
"""

import json
import os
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
    assert telemetry["status"] in ("FAIL", "DEGRADED", "SATURATED")
    assert telemetry["turns_synthesized"] == 0
    assert telemetry["items_refined"] == 0
    if telemetry["status"] == "SATURATED":
        assert telemetry["archive_fresh"] is True
        assert telemetry["error"] is None
    else:
        assert telemetry["error"] is not None


@pytest.mark.asyncio
async def test_dream_cycle_zero_work_stale_archive_fails(mock_archive, monkeypatch):
    """BL-116.4: A genuinely stale archive (missing latest_synthesis_gems.json) must FAIL, not SATURATED."""
    orig_exists = os.path.exists

    def fake_exists(path):
        if str(path).endswith("latest_synthesis_gems.json"):
            return False
        return orig_exists(path)

    monkeypatch.setattr(os.path, "exists", fake_exists)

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
    assert telemetry["status"] == "FAIL"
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


# [FEAT-127.1 / Story 116.18] Per-batch dedup + atomic write-back
@pytest.mark.asyncio
async def test_dream_cycle_batch_dedup_and_writeback(tmp_path, monkeypatch):
    """Three consecutive refinement dreams dedup a 3-item batch, then saturate."""
    sector_file = tmp_path / "sector.json"
    items = [
        {"id": "it1", "summary": "Alpha gem summary number one", "impact_level": 3, "refinement_level": 0, "rank": 4},
        {"id": "it2", "summary": "Bravo gem summary number two", "impact_level": 3, "refinement_level": 0, "rank": 4},
        {"id": "it3", "summary": "Charlie gem summary number three", "impact_level": 3, "refinement_level": 0, "rank": 4},
    ]
    items[0]["summary"] = "Alpha gem summary number one"
    sector_file.write_text(json.dumps(items, indent=2))

    list_tables_resp = MagicMock()
    list_tables_resp.content = [MagicMock(text=json.dumps(["sector.json"]))]
    read_doc_resp = MagicMock()
    read_doc_resp.content = [MagicMock(text=sector_file.read_text())]
    archive = MagicMock()
    archive.call_tool = AsyncMock(
        side_effect=lambda name, arguments=None: (
            list_tables_resp
            if name == "list_archive_tables"
            else (read_doc_resp if name == "read_document" else MagicMock())
        )
    )

    import dream_cycle

    refined = ("Refined " + "x" * 70)
    orig_think = dream_cycle.remote_brain_think
    dream_cycle.remote_brain_think = AsyncMock(return_value=refined)
    try:
        manager = DreamManager(archive, archive_dirs=[str(tmp_path)])
        r1 = await manager.run_refinement_dream()
        r2 = await manager.run_refinement_dream()
        r3 = await manager.run_refinement_dream()
        r4 = await manager.run_refinement_dream()
        assert r1 is True
        assert r2 is True
        assert r3 is True
        assert r4 is False
        assert len(manager.seen_keys) == 3
        on_disk = json.loads(sector_file.read_text())
        assert len(on_disk) == 3
        for it in on_disk:
            assert it["refinement_level"] == 1
            assert it["passes"] == 1
            assert it["last_dreamed_at"] is not None
            assert it.get("refined_summary") == refined.strip()
            assert "id" in it and "summary" in it  # original keys preserved
    finally:
        dream_cycle.remote_brain_think = orig_think


# [FEAT-127.1 / Story 116.18] Failed inference returns False + no write-back
@pytest.mark.asyncio
async def test_dream_cycle_failed_inference_returns_false(tmp_path, monkeypatch):
    """A 'Synthesis Error' payload must return False and leave the archive untouched."""
    sector_file = tmp_path / "sector.json"
    items = [
        {"id": "it1", "summary": "Alpha gem summary number one", "impact_level": 3, "refinement_level": 0, "rank": 4},
    ]
    sector_file.write_text(json.dumps(items, indent=2))
    before_text = sector_file.read_text()

    list_tables_resp = MagicMock()
    list_tables_resp.content = [MagicMock(text=json.dumps(["sector.json"]))]
    read_doc_resp = MagicMock()
    read_doc_resp.content = [MagicMock(text=before_text)]
    archive = MagicMock()
    archive.call_tool = AsyncMock(
        side_effect=lambda name, arguments=None: (
            list_tables_resp
            if name == "list_archive_tables"
            else (read_doc_resp if name == "read_document" else MagicMock())
        )
    )

    import dream_cycle

    orig_think = dream_cycle.remote_brain_think
    dream_cycle.remote_brain_think = AsyncMock(return_value="Synthesis Error: timeout")
    try:
        manager = DreamManager(archive, archive_dirs=[str(tmp_path)])
        assert await manager.run_refinement_dream() is False
        assert sector_file.read_text() == before_text  # unmodified
    finally:
        dream_cycle.remote_brain_think = orig_think
