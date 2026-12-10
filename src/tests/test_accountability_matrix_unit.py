# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[FEAT-607 / LAB-110] Unit Test: Nightly Accountability Evaluator & Green Lie Sentry
Tests evaluate_nightly_accountability against mock pass/degraded/fail telemetries.
"""

from infra.nightly_forge import evaluate_nightly_accountability


def test_evaluate_nightly_accountability_pass():
    """Verify that a full 11-stage nominal telemetry payload returns PASS."""
    telemetry = {
        "gpu_power_clamped": True,
        "vram_quiesced": True,
        "lora_status": "COMPLETED",
        "adapters_trained": [
            "cli_voice_v1",
            "lab_history_v1",
            "triage_v1",
            "reviewer_v1",
        ],
        "re_ignited": True,
        "dream_telemetry": {
            "status": "PASS",
            "turns_synthesized": 3,
            "items_refined": 1,
        },
        "round_table_probe": {
            "status": "PASS",
            "greeting_latency_ms": 45.0,
            "circuit_latency_ms": 350.0,
            "critic_score": 0.95,
        },
    }

    digest = evaluate_nightly_accountability(telemetry, write_to_disk=False)
    assert digest["overall_status"] == "PASS"
    assert digest["passed_checks"] == digest["total_checks"]
    assert len(digest["discrepancies"]) == 0


def test_evaluate_nightly_accountability_writes_nightly_forge_digest_only(tmp_path, monkeypatch):
    """[Story 117.31B G1] Verify nightly forge digest is written atomically without temp file leakage."""
    from pathlib import Path
    import infra.nightly_forge as nf

    monkeypatch.setattr(nf, "LAB_ROOT", str(tmp_path))

    nominal_telemetry = {
        "gpu_power_clamped": True,
        "vram_quiesced": True,
        "lora_status": "COMPLETED",
        "adapters_trained": [
            "cli_voice_v1",
            "lab_history_v1",
            "triage_v1",
            "reviewer_v1",
        ],
        "re_ignited": True,
        "dream_telemetry": {
            "status": "PASS",
            "turns_synthesized": 3,
            "items_refined": 1,
        },
        "round_table_probe": {
            "status": "PASS",
            "greeting_latency_ms": 45.0,
            "circuit_latency_ms": 350.0,
            "critic_score": 0.95,
        },
    }

    evaluate_nightly_accountability(nominal_telemetry, write_to_disk=True)

    forge_digest = tmp_path / "Portfolio_Dev" / "field_notes" / "data" / "nightly_forge_digest.json"
    daily_digest = tmp_path / "Portfolio_Dev" / "field_notes" / "data" / "daily_accountability_digest.json"
    forge_digest_tmp = tmp_path / "Portfolio_Dev" / "field_notes" / "data" / "nightly_forge_digest.json.tmp"

    assert forge_digest.exists()
    assert not daily_digest.exists()
    assert not forge_digest_tmp.exists()


def test_ignition_update_status_file_atomic_replace(tmp_path, monkeypatch):
    """[Story 117.31B G4] Verify IgnitionManager.update_status_file writes atomically without temp file leakage."""
    import json
    from v5.ignition import manager as mgr_mod

    status_out = tmp_path / "status.json"
    monkeypatch.setattr(mgr_mod, "STATUS_JSON", str(status_out))

    mgr = mgr_mod.IgnitionManager()
    mgr.status.state = "OPERATIONAL"

    mgr.update_status_file()

    assert status_out.exists()
    data = json.loads(status_out.read_text())
    assert data["state"] == "OPERATIONAL"
    assert not (tmp_path / "status.json.tmp").exists()


def test_ignition_queue_watcher_truncation_reset_guard():
    """[Story 117.31B G5] Verify queue_watcher handles file truncation and has no bare except: pass."""
    import inspect
    from v5.ignition.manager import IgnitionManager

    src = inspect.getsource(IgnitionManager.queue_watcher)

    assert "if size < last_pos:" in src
    assert "last_pos = 0" in src
    assert "except Exception:\n                pass" not in src


def test_evaluate_nightly_accountability_zero_work_green_lie():
    """Verify BKM-062 Green Lie Detection: 0 dream turns and failed probe flags FAIL."""
    telemetry = {
        "gpu_power_clamped": True,
        "vram_quiesced": True,
        "lora_status": "COMPLETED",
        "adapters_trained": [
            "cli_voice_v1",
            "lab_history_v1",
            "triage_v1",
            "reviewer_v1",
        ],
        "re_ignited": True,
        "dream_telemetry": {
            "status": "PASS",
            "turns_synthesized": 0,
            "items_refined": 0,
        },  # Green Lie!
        "round_table_probe": {"status": "FAIL", "error": "Triage timeout"},
    }

    digest = evaluate_nightly_accountability(telemetry, write_to_disk=False)
    assert digest["overall_status"] == "FAIL"
    assert len(digest["discrepancies"]) >= 2
    assert any("Green Lie" in d for d in digest["discrepancies"])


def test_evaluate_nightly_accountability_empty_payload_fails_fast():
    """Verify BKM-062: Missing or empty telemetry dictionary fails all checks with FAIL status."""
    digest = evaluate_nightly_accountability({}, write_to_disk=False)
    assert digest["overall_status"] == "FAIL"
    assert digest["passed_checks"] == 0
    assert digest["total_checks"] == 6
    assert len(digest["discrepancies"]) >= 4


def test_evaluate_nightly_accountability_quiescent_saturation_pass():
    """[Story 106.3] Verify that a quiescent night on saturated fresh archives passes cleanly."""
    telemetry = {
        "gpu_power_clamped": True,
        "vram_quiesced": True,
        "lora_status": "COMPLETED",
        "adapters_trained": [
            "cli_voice_v1",
            "lab_history_v1",
            "triage_v1",
            "reviewer_v1",
        ],
        "re_ignited": True,
        "dream_telemetry": {
            "status": "SATURATED",
            "turns_synthesized": 0,
            "items_refined": 0,
            "archive_fresh": True,
        },
        "round_table_probe": {
            "status": "DECOUPLED",
        },
    }

    digest = evaluate_nightly_accountability(telemetry, write_to_disk=False)
    assert digest["overall_status"] == "PASS"
    assert digest["passed_checks"] == digest["total_checks"]
    assert len(digest["discrepancies"]) == 0


def test_internal_debate_save_to_ledger_includes_wywo_type(tmp_path, monkeypatch):
    """[Story 118.2] save_to_ledger stamps WYWO_MORNING_BRIEFING type into nightly_dialogue.json."""
    import asyncio
    import json
    import os

    from internal_debate import InternalDebate

    def _expanduser_to_tmp(path: str) -> str:
        return str(tmp_path) if path.startswith("~/") else path

    monkeypatch.setattr(os.path, "expanduser", _expanduser_to_tmp)

    debate = InternalDebate(None, None, None)
    asyncio.run(debate.save_to_ledger("test summary"))

    data = json.loads((tmp_path / "nightly_dialogue.json").read_text())
    assert data["type"] == "WYWO_MORNING_BRIEFING"


def test_refine_wisdom_is_m5_air_reachable_fast_fails(monkeypatch):
    """[Story 118.2] is_m5_air_reachable returns False on OSError, True on live connection."""
    import importlib.util
    import socket
    from pathlib import Path

    lab_root = Path(__file__).resolve().parents[3]
    refine_path = lab_root / "Portfolio_Dev" / "field_notes" / "refine_wisdom.py"
    spec = importlib.util.spec_from_file_location("refine_wisdom", str(refine_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    def _raise_oserror(*args, **kwargs):
        raise OSError("unreachable")

    monkeypatch.setattr(socket, "create_connection", _raise_oserror)
    assert mod.is_m5_air_reachable() is False

    class _FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: _FakeConn())
    assert mod.is_m5_air_reachable() is True


