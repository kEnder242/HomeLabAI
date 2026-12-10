# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import pytest
import asyncio
import json
import tempfile
import os
import sys
from pathlib import Path
from unittest.mock import patch

# Add src to path for imports
sys.path.insert(0, str(Path(__file__).parent / "HomeLabAI" / "src"))

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

# Import the router module
import v5.foyer.router as router_mod
from v5.foyer.router import FoyerRouter


class _R:
    """Dummy class for binding handler methods."""
    pass


@pytest.fixture
def mock_feedback_ledger_path():
    """Create a temporary ledger file for testing."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
        tmp_ledger_path = f.name
    
    yield tmp_ledger_path
    
    # Clean up
    if os.path.exists(tmp_ledger_path):
        os.unlink(tmp_ledger_path)


@pytest.fixture
def mock_negative_exemplars_path():
    """Create a temporary negative exemplars JSON path."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        tmp_path = f.name
    os.unlink(tmp_path)
    yield tmp_path
    if os.path.exists(tmp_path):
        os.unlink(tmp_path)


@pytest.fixture
def feedback_handler():
    """Create a feedback handler for testing."""
    dummy_obj = _R()
    handler = FoyerRouter.handle_feedback.__get__(dummy_obj, FoyerRouter)
    return handler


@pytest.fixture
def test_app(feedback_handler, mock_feedback_ledger_path, mock_negative_exemplars_path):
    """Create a test app with the feedback handler."""
    # Monkey patch the FEEDBACK_LEDGER_PATH
    original_path = router_mod.FEEDBACK_LEDGER_PATH
    router_mod.FEEDBACK_LEDGER_PATH = mock_feedback_ledger_path
    import logic.cognitive_hub as logic_hub
    original_exemplars_path = logic_hub.NEGATIVE_EXEMPLARS_PATH
    logic_hub.NEGATIVE_EXEMPLARS_PATH = mock_negative_exemplars_path
    
    try:
        # Create a minimal aiohttp app with just the feedback handler
        app = web.Application()
        app.router.add_post("/feedback", feedback_handler)
        
        yield app
    finally:
        # Restore the original path
        router_mod.FEEDBACK_LEDGER_PATH = original_path
        logic_hub.NEGATIVE_EXEMPLARS_PATH = original_exemplars_path


@pytest.mark.asyncio
async def test_upvote_appends_ledger(test_app, mock_feedback_ledger_path):
    """Test that upvote appends to ledger correctly."""
    # Create test client
    async with TestClient(TestServer(test_app)) as client:
        # Make a POST request with upvote data
        response = await client.post(
            "/feedback",
            json={
                "rating": "UP",
                "query": "q1",
                "request_id": "r1",
                "response": "ok"
            }
        )
        
        # Verify response
        assert response.status == 200
        data = await response.json()
        assert data["status"] == "success"
        assert data["rating"] == "UP"
        assert "latency_ms" in data
        assert data["latency_ms"] < 10  # Should be fast
        
        # Verify ledger file was created and contains the data
        with open(mock_feedback_ledger_path, 'r') as f:
            lines = f.readlines()
            assert len(lines) == 1
            record = json.loads(lines[0])
            assert record["rating"] == "UP"
            assert record["query"] == "q1"
            assert record["request_id"] == "r1"
            assert record["source"] == "UI"


@pytest.mark.asyncio
async def test_downvote_appends_ledger_and_foil(test_app, mock_feedback_ledger_path):
    """Test that downvote appends both main record and memory_foil record."""
    # Create test client
    async with TestClient(TestServer(test_app)) as client:
        # Make a POST request with downvote data
        response = await client.post(
            "/feedback",
            json={
                "rating": "DOWN",
                "query": "q2",
                "request_id": "r2",
                "response": "not good",
                "note": "bad response"
            }
        )
        
        # Verify response
        assert response.status == 200
        data = await response.json()
        assert data["status"] == "success"
        assert data["rating"] == "DOWN"
        
        # Verify ledger file contains 2 lines: main record + memory_foil
        with open(mock_feedback_ledger_path, 'r') as f:
            lines = f.readlines()
            assert len(lines) == 2
            
            # First line should be the main record
            main_record = json.loads(lines[0])
            assert main_record["rating"] == "DOWN"
            assert main_record["query"] == "q2"
            assert main_record["request_id"] == "r2"
            assert main_record["source"] == "UI"
            assert main_record["user_note"] == "bad response"
            
            # Second line should be the memory_foil record
            foil_record = json.loads(lines[1])
            assert foil_record["type"] == "memory_foil"
            assert foil_record["request_id"] == "r2"
            assert foil_record["query"] == "q2"
            assert foil_record["note"] == "bad response"


@pytest.mark.asyncio
async def test_invalid_rating_rejected(test_app):
    """Test that invalid rating is rejected with 400 error."""
    # Create test client
    async with TestClient(TestServer(test_app)) as client:
        # Make a POST request with invalid rating
        response = await client.post(
            "/feedback",
            json={
                "rating": "MAYBE",
                "query": "q3",
                "request_id": "r3",
                "response": "test"
            }
        )
        
        # Verify response
        assert response.status == 400
        data = await response.json()
        assert data["status"] == "ERROR"
        assert "rating' must be UP or DOWN" in data["message"]


@pytest.mark.asyncio
async def test_feedback_invokes_archive_node_purge_and_promote(test_app, monkeypatch):
    """[FEAT-633/634] Verify that feedback endpoint triggers archive node hooks."""
    purge_called = []
    promote_called = []

    def mock_purge(q, r_id):
        purge_called.append((q, r_id))
        return True

    def mock_promote(q, resp, r_id):
        promote_called.append((q, resp, r_id))
        return {"promoted": True}

    import nodes.archive_node
    monkeypatch.setattr(nodes.archive_node, "purge_candidate_exemplar", mock_purge)
    monkeypatch.setattr(nodes.archive_node, "evaluate_rdna_promotion_candidate", mock_promote)

    async with TestClient(TestServer(test_app)) as client:
        # Test UP
        resp_up = await client.post("/feedback", json={"rating": "UP", "query": "q_up", "request_id": "r_up", "response": "resp_ok"})
        assert resp_up.status == 200
        assert len(promote_called) == 1
        assert promote_called[0][0] == "q_up"

        # Test DOWN
        resp_down = await client.post("/feedback", json={"rating": "DOWN", "query": "q_down", "request_id": "r_down", "response": "resp_bad"})
        assert resp_down.status == 200
        assert len(purge_called) == 1
        assert purge_called[0][0] == "q_down"


@pytest.mark.asyncio
async def test_downvote_isolates_exemplars_and_prevents_cross_turn_artifact_leak(test_app, feedback_handler, mock_negative_exemplars_path):
    """[Story 118.7] DOWN feedback for unknown/older request_id must not bleed turn artifacts."""
    from logic.cognitive_hub import CognitiveHub

    hub = CognitiveHub.__new__(CognitiveHub)
    feedback_handler.__self__.cognitive = hub

    hub.cache_turn_artifacts('UI_older', {
        'request_id': 'UI_older', 'query': 'old q', 'vibe': 'TECHNICAL',
        'candidate_count': 2, 'kept_ids': [], 'drop_ids': [1, 2]
    })
    hub.cache_turn_artifacts('UI_newer', {
        'request_id': 'UI_newer', 'query': 'new q', 'vibe': 'WYWO',
        'candidate_count': 3, 'kept_ids': [1, 2, 3], 'drop_ids': []
    })

    async with TestClient(TestServer(test_app)) as client:
        for rid in ('UI_unmatched', 'UI_older'):
            resp = await client.post('/feedback', json={
                "rating": "DOWN", "query": f"q_{rid}", "request_id": rid,
                "response": "bad"
            })
            assert resp.status == 200

    with open(mock_negative_exemplars_path, 'r') as f:
        data = json.load(f)
    exemplars = data.get('exemplars', [])
    assert len(exemplars) == 2
    by_rid = {e.get('request_id'): e for e in exemplars}
    assert 'UI_unmatched' in by_rid
    assert by_rid['UI_unmatched'].get('step_artifacts') == {}
    assert 'UI_older' in by_rid
    assert by_rid['UI_older'].get('step_artifacts', {}).get('request_id') == 'UI_older'
    assert by_rid['UI_older'].get('defect_stage') == 'STAGE_3_FALSE_DROP'


def test_cleanup_probe_exemplar_removes_only_matching_probe_row(tmp_path):
    """[Story 118.7] cleanup_probe_exemplar removes only the matching probe row."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "test_live_handover_e2e",
        str(Path(__file__).parent.parent / "debug" / "test_live_handover_e2e.py")
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    cleanup_probe_exemplar = mod.cleanup_probe_exemplar

    p = tmp_path / "negative_exemplars.json"
    payload = {
        "exemplars": [
            {"request_id": "UI_abc", "ts": 100.0, "defect_stage": "STAGE_3_FALSE_DROP"},
            {"request_id": "live-cert-108", "ts": 150.0, "defect_stage": "STAGE_5_VOICE_DRIFT"},
            {"request_id": "live-cert-108", "ts": 200.0, "defect_stage": "STAGE_5_VOICE_DRIFT"},
        ]
    }
    p.write_text(json.dumps(payload), encoding="utf-8")

    assert cleanup_probe_exemplar(str(p), "live-cert-108", stamped_ts=200.0) is True

    with open(p, "r", encoding="utf-8") as f:
        after = json.load(f)
    rids = [(e.get("request_id"), e.get("ts")) for e in after["exemplars"]]
    assert ("UI_abc", 100.0) in rids
    assert ("live-cert-108", 150.0) in rids
    assert ("live-cert-108", 200.0) not in rids
    assert len(after["exemplars"]) == 2