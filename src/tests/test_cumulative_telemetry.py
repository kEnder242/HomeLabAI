# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import json

from infra import cumulative_telemetry


def _read_last_record(path):
    with open(path, "r", encoding="utf-8") as f:
        lines = [l for l in f.read().splitlines() if l.strip()]
    return json.loads(lines[-1])


def test_log_telemetry_event_accepts_ttft_decode_wall_kwargs(tmp_path, monkeypatch):
    stream = tmp_path / "live_usage_stream.jsonl"
    cum = tmp_path / "cumulative_tokens.json"
    monkeypatch.setattr(cumulative_telemetry, "STREAM_JSONL_PATH", str(stream))
    monkeypatch.setattr(cumulative_telemetry, "CUMULATIVE_JSON_PATH", str(cum))

    cumulative_telemetry.log_telemetry_event(
        source="Test",
        task_title="Test Task",
        seat="Apple M5 Air",
        provider="mlx",
        model="test-model",
        tokens_generated=100,
        duration_seconds=10.0,
        ttft_ms=500.0,
        decode_duration_s=9.5,
        wall_throughput_tok_s=10.5,
    )

    record = _read_last_record(str(stream))
    assert "ttft_ms" in record
    assert "ttft_s" in record
    assert "decode_duration_s" in record
    assert "decode_tok_s" in record
    assert "wall_throughput_tok_s" in record
    assert record["ttft_ms"] == 500.0
    assert record["ttft_s"] == round(max(0.0, 500.0 / 1000.0), 4)
    assert record["decode_duration_s"] == 9.5
    assert record["wall_throughput_tok_s"] == 10.5


def test_ttft_s_floor_and_wall_throughput_fallback(tmp_path, monkeypatch):
    stream = tmp_path / "live_usage_stream.jsonl"
    cum = tmp_path / "cumulative_tokens.json"
    monkeypatch.setattr(cumulative_telemetry, "STREAM_JSONL_PATH", str(stream))
    monkeypatch.setattr(cumulative_telemetry, "CUMULATIVE_JSON_PATH", str(cum))

    cumulative_telemetry.log_telemetry_event(
        source="Test",
        task_title="Test Task",
        seat="Apple M5 Air",
        provider="mlx",
        model="test-model",
        tokens_generated=100,
        duration_seconds=10.0,
        ttft_ms=-100.0,
        wall_throughput_tok_s=None,
    )

    record = _read_last_record(str(stream))
    assert record["ttft_s"] == 0.0
    assert record["wall_throughput_tok_s"] == record["workflow_velocity_tok_s"]
