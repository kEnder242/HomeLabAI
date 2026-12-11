# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import json
import os
import tempfile
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from infra.cumulative_telemetry import log_telemetry_event


def test_log_telemetry_event_ground_truth(monkeypatch):
    """Verify log_telemetry_event accurately records physical tokens and calculated throughput."""
    with tempfile.TemporaryDirectory() as tmpdir:
        stream_path = os.path.join(tmpdir, "live_usage_stream.jsonl")
        cumulative_path = os.path.join(tmpdir, "cumulative_tokens.json")
        monkeypatch.setattr("infra.cumulative_telemetry.DATA_DIR", tmpdir)
        monkeypatch.setattr("infra.cumulative_telemetry.STREAM_JSONL_PATH", stream_path)
        monkeypatch.setattr("infra.cumulative_telemetry.CUMULATIVE_JSON_PATH", cumulative_path)

        # Emit an event with 120 tokens over 2.5 seconds (48.0 tok/s)
        log_telemetry_event(
            source="Web Intercom (Pinky (Response))",
            task_title="Mice Turn: Pinky (Response)",
            seat="Linux 2080ti",
            provider="VLLM",
            model="Llama-3.2-3B-AWQ",
            tokens_generated=120,
            duration_seconds=2.5,
            raw_throughput_tok_s=48.0,
        )

        assert os.path.exists(stream_path)
        with open(stream_path, "r", encoding="utf-8") as f:
            lines = [json.loads(l) for l in f if l.strip()]

        assert len(lines) == 1
        rec = lines[0]
        assert rec["seat"] == "Linux 2080ti"
        assert rec["tokens_generated"] == 120
        assert rec["duration_seconds"] == 2.5
        assert rec["throughput_tok_s"] == 48.0
        assert rec["throughput_tok_s"] != 35.0
        assert rec["tier"] == "sovereign_local"


@pytest.mark.asyncio
async def test_router_handle_telemetry_ingest_wiring(tmp_path, monkeypatch):
    """Verify router.handle_telemetry_ingest parses real loader tokens and duration, invoking log_telemetry_event."""
    from infra.telemetry_collector import TelemetryCollector
    from v5.foyer.router import FoyerRouter

    router = FoyerRouter()
    hermetic_collector = TelemetryCollector(ledger_path=str(tmp_path / "telemetry_ledger.jsonl"))
    monkeypatch.setattr(hermetic_collector, "_fetch_raw", lambda: "")
    router.cognitive._tel_collector = hermetic_collector
    mock_request = MagicMock()
    mock_request.json = AsyncMock(return_value={
        "node": "pinky",
        "request_id": "test_req_123",
        "ttft_ms": 250.0,
        "total_tokens": 150,
        "duration_s": 3.0,
        "engine_type": "VLLM",
        "model": "Llama-3.2-3B-AWQ",
    })

    logged_events = []
    def fake_log_telemetry_event(**kwargs):
        logged_events.append(kwargs)

    monkeypatch.setattr("infra.cumulative_telemetry.log_telemetry_event", fake_log_telemetry_event)

    resp = await router.handle_telemetry_ingest(mock_request)
    assert resp.status == 200
    assert len(logged_events) == 1
    ev = logged_events[0]
    assert ev["tokens_generated"] == 150
    assert ev["duration_seconds"] == 3.0
    assert ev["wall_throughput_tok_s"] == 50.0
    assert ev["raw_throughput_tok_s"] == 54.55
    assert ev["seat"] == "Hybrid GPU (2080 Ti + Arc B580)"
    assert ev["source"] == "Web Intercom (Pinky (Response))"


def test_telemetry_sample_prompt_tokens_ledger_roundtrip(tmp_path):
    """Verify TelemetrySample persists prompt_tokens to JSONL and defaults cleanly to 0."""
    from infra.telemetry_collector import TelemetryCollector, TelemetrySample

    ledger_path = tmp_path / "telemetry_ledger.jsonl"
    collector = TelemetryCollector(ledger_path=str(ledger_path))

    s_with = TelemetrySample(
        node="brain",
        request_id="req-pt-1",
        ttft_ms=420.5,
        prompt_tokens=1420,
        total_tokens=180,
        duration_s=3.6,
        gpu_power_w=90.0,
        engine_type="VLLM",
        model="MiniCPM5-15B-A2.5B",
    )
    s_with.enrich_economics()
    collector.write_ledger(s_with)

    s_legacy = TelemetrySample(node="pinky", request_id="req-pt-0", total_tokens=50)
    collector.write_ledger(s_legacy)

    rows = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(rows) == 2
    assert rows[0]["prompt_tokens"] == 1420
    assert rows[0]["total_tokens"] == 180
    assert rows[1]["prompt_tokens"] == 0


@pytest.mark.asyncio
async def test_router_and_hub_plumb_prompt_tokens_to_ledger(tmp_path, monkeypatch):
    """Verify both router.handle_telemetry_ingest and CognitiveHub._collect_telemetry persist prompt_tokens."""
    from infra.telemetry_collector import TelemetryCollector
    from logic.cognitive_hub import CognitiveHub
    from v5.foyer.router import FoyerRouter

    ledger_path = tmp_path / "telemetry_ledger.jsonl"
    collector = TelemetryCollector(ledger_path=str(ledger_path))
    monkeypatch.setattr(collector, "_fetch_raw", lambda: "")
    monkeypatch.setattr("infra.cumulative_telemetry.log_telemetry_event", lambda **kw: None)

    # 1. CognitiveHub._collect_telemetry path
    hub = CognitiveHub.__new__(CognitiveHub)
    hub._tel_collector = collector
    hub._collect_telemetry({
        "node": "brain",
        "request_id": "hub-req-1",
        "ttft_ms": 310.0,
        "prompt_tokens": 2048,
        "total_tokens": 96,
        "duration_s": 2.4,
        "engine_type": "VLLM",
        "model": "MiniCPM5-15B-A2.5B",
    })

    # 2. FoyerRouter.handle_telemetry_ingest path
    router = FoyerRouter()
    router.cognitive = hub
    mock_req = MagicMock()
    mock_req.json = AsyncMock(return_value={
        "node": "pinky",
        "request_id": "router-req-2",
        "ttft_ms": 180.0,
        "prompt_tokens": 768,
        "total_tokens": 64,
        "duration_s": 1.6,
        "engine_type": "VLLM",
        "model": "MiniCPM5-15B-A2.5B",
    })
    resp = await router.handle_telemetry_ingest(mock_req)
    assert resp.status == 200

    rows = [json.loads(line) for line in ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert [r["prompt_tokens"] for r in rows] == [2048, 768]
    assert [r["total_tokens"] for r in rows] == [96, 64]


def test_loader_emit_telemetry_includes_prompt_tokens(monkeypatch):
    """Verify BicameralNode._emit_telemetry includes prompt_tokens in callback and HTTP payload."""
    from nodes.loader import BicameralNode

    node = BicameralNode.__new__(BicameralNode)
    node.name = "Brain"
    received = []
    node._on_telemetry = lambda ev: received.append(ev)
    monkeypatch.setattr(node, "append_to_tool_log", lambda *a, **k: None)

    posted = []
    class _FakeThread:
        def __init__(self, target=None, daemon=True):
            self._target = target
        def start(self):
            if self._target:
                self._target()

    monkeypatch.setattr("threading.Thread", _FakeThread)
    monkeypatch.setattr("requests.post", lambda url, json=None, timeout=1.0: posted.append((url, json)))

    node._emit_telemetry(
        request_id="req-emit-1",
        ttft_ms=512.34,
        total_tokens=110,
        duration_s=2.2,
        engine_type="VLLM",
        model="MiniCPM5-15B-A2.5B",
        prompt_tokens=1850,
    )
    assert len(received) == 1
    assert received[0]["prompt_tokens"] == 1850
    assert len(posted) == 1
    assert posted[0][1]["prompt_tokens"] == 1850
