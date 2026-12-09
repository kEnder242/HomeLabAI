# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
# [FEAT-619 / BKM-066] Unit Tests for Standalone Morning Accountability Watchdog
import json
import os
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from infra.standalone_accountability_watchdog import (
    audit_and_emit_digest,
    check_arc_b580_rebar,
    check_foyer_and_vram,
    check_gpu_power_clamp,
    check_lora_training,
    check_nightly_forge_liveness,
    check_sanitization_tripwire,
    check_stale_locks,
    check_subconscious_dreaming,
    load_thresholds,
)


def test_gpu_power_clamp_check():
    """Test GPU power clamp validation logic with updated thresholds."""
    thresholds = load_thresholds()
    # Verify config loaded correctly
    assert thresholds["power_clamp_watts"] == 250
    assert thresholds["gpu_power_clamp"]["target_watts"] == 250.0
    assert thresholds["gpu_power_clamp"]["max_watts"] == 260.0

    with patch("subprocess.run") as mock_run:
        # Case 1: At threshold 250W -> should pass (val <= max_watts where max_watts=260.0)
        mock_run.return_value = MagicMock(returncode=0, stdout="250.0\n")
        res = check_gpu_power_clamp()
        assert res["passed"] is True
        assert res["val"] == 250.0

        # Case 2: Exceeds max 275W -> should fail (val > max_watts where max_watts=260.0)
        mock_run.return_value = MagicMock(returncode=0, stdout="275.0\n")
        res = check_gpu_power_clamp()
        assert res["passed"] is False
        assert res["val"] == 275.0

        # Case 3: Below threshold 240W -> should pass
        mock_run.return_value = MagicMock(returncode=0, stdout="240.0\n")
        res = check_gpu_power_clamp()
        assert res["passed"] is True

    # Case 4: Verify watchdog no longer writes watchdog_status.json
    watchdog_path = Path("/home/jallred/Dev_Lab/Portfolio_Dev/field_notes/data/watchdog_status.json")
    # Clean up any pre-existing stale file before test
    if watchdog_path.exists():
        watchdog_path.unlink()
    with patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0, stdout="250.0\n")
        with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR"):
            res = check_gpu_power_clamp()
            assert res["passed"] is True
    assert not watchdog_path.exists(), "watchdog_status.json should not be written by check_gpu_power_clamp"


def test_stale_locks_detection(tmp_path):
    """Test detection of stale lock files."""
    lock_file = tmp_path / "nightly_forge.lock"
    lock_file.write_text("12345")

    # Set old timestamp (>30m ago)
    old_time = 1000000.0
    os.utime(lock_file, (old_time, old_time))

    with patch("infra.standalone_accountability_watchdog.FORGE_LOCK", lock_file):
        with patch("infra.standalone_accountability_watchdog.MAINTENANCE_LOCK", tmp_path / "m.lock"):
            with patch("infra.standalone_accountability_watchdog.LORA_LOCK", tmp_path / "l.lock"):
                res = check_stale_locks()
                assert res["passed"] is False
                assert "nightly_forge.lock" in res["detail"]


def test_nightly_forge_liveness_missing(tmp_path):
    """Test detection of missing nightly forge state file."""
    fake_state = tmp_path / "non_existent_state.json"
    with patch("infra.standalone_accountability_watchdog.NIGHTLY_FORGE_STATE", fake_state):
        res = check_nightly_forge_liveness()
        assert res["passed"] is False
        assert res["status"] == "MISSING"


def test_audit_and_emit_digest(tmp_path):
    """Test full decoupled audit digest compilation and emission."""
    out_dir = tmp_path / "field_notes" / "data"

    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", out_dir), \
         patch("infra.standalone_accountability_watchdog.check_gpu_power_clamp", return_value={"name": "GPU", "passed": True, "detail": "OK"}), \
         patch("infra.standalone_accountability_watchdog.check_foyer_and_vram", return_value={"name": "Foyer", "passed": True, "detail": "OK"}), \
         patch("infra.standalone_accountability_watchdog.check_stale_locks", return_value={"name": "Locks", "passed": True, "detail": "OK"}), \
         patch("infra.standalone_accountability_watchdog.check_nightly_forge_liveness", return_value={"name": "Forge", "passed": True, "detail": "OK"}), \
         patch("infra.standalone_accountability_watchdog.check_lora_training", return_value={"name": "LoRA", "passed": True, "detail": "OK"}), \
         patch("infra.standalone_accountability_watchdog.check_subconscious_dreaming", return_value={"name": "Dreams", "passed": True, "detail": "OK"}), \
         patch("infra.standalone_accountability_watchdog.check_morning_round_table", return_value={"name": "Probe", "passed": True, "detail": "OK"}), \
         patch("infra.standalone_accountability_watchdog.check_swap_pressure", return_value={"name": "Swap", "passed": True, "detail": "OK", "swap_utilization_pct": 10.0, "swap_peak_mb": 100.0, "swap_current_mb": 10.0}), \
         patch("infra.standalone_accountability_watchdog.check_arc_b580_rebar", return_value={"name": "ReBAR", "passed": True, "detail": "BAR2=16.0 GiB", "bar2_mb": 16384.0}), \
         patch("infra.standalone_accountability_watchdog.check_sanitization_tripwire", return_value={"name": "Sanitization", "passed": True, "detail": "OK"}):

        digest = audit_and_emit_digest(run_live_probe=False)
        assert digest["overall_status"] == "PASS"
        assert digest["passed_checks"] == 10
        # [Story 971] Single canonical home: digest AND ledger live only under field_notes/data
        assert (out_dir / "daily_accountability_digest.json").exists()
        assert (out_dir / "accountability_ledger.jsonl").exists()
        ledger_entry = json.loads((out_dir / "accountability_ledger.jsonl").read_text().strip())
        assert ledger_entry["overall_status"] == "PASS"
        assert ledger_entry["passed_checks"] == 10 and ledger_entry["total_checks"] == 10
        assert ledger_entry["discrepancies"] == []
        assert not (tmp_path / "www_deploy").exists()


def test_swap_telemetry(tmp_path):
    """[Story 101.12 / LAB-110] Test cgroup swap telemetry reading, fallback, and >80% threshold logic."""
    from infra.standalone_accountability_watchdog import check_swap_pressure

    # Case 1: Valid cgroup v2 paths
    peak_file = tmp_path / "memory.swap.peak"
    curr_file = tmp_path / "memory.swap.current"
    max_file = tmp_path / "memory.swap.max"

    peak_file.write_text("104857600\n")  # 100 MB in KB
    curr_file.write_text("52428800\n")   # 50 MB in KB
    max_file.write_text("209715200\n")   # 200 MB in KB (25% utilization)

    with patch("infra.standalone_accountability_watchdog.CGROUP_SWAP_PEAK", peak_file), \
         patch("infra.standalone_accountability_watchdog.CGROUP_SWAP_CURRENT", curr_file), \
         patch("infra.standalone_accountability_watchdog.CGROUP_SWAP_MAX", max_file):
        res = check_swap_pressure()
        assert res["passed"] is True
        assert res["swap_peak_mb"] == 102400.0
        assert res["swap_current_mb"] == 51200.0
        assert res["swap_utilization_pct"] == 25.0

    # Case 2: Fallback to /proc/meminfo
    meminfo_file = tmp_path / "meminfo"
    meminfo_file.write_text("SwapTotal:       1048576 kB\nSwapFree:         524288 kB\n")

    with patch("infra.standalone_accountability_watchdog.CGROUP_SWAP_PEAK", tmp_path / "missing_peak"), \
         patch("infra.standalone_accountability_watchdog.PROC_MEMINFO", meminfo_file):
        res = check_swap_pressure()
        assert res["passed"] is True
        assert res["swap_current_mb"] == 512.0
        assert res["swap_utilization_pct"] == 50.0

    # Case 3: High swap pressure (>80%) triggers warning in digest
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path / "fn_data"), \
             patch("infra.standalone_accountability_watchdog.check_gpu_power_clamp", return_value={"name": "GPU", "passed": True, "detail": "OK"}), \
             patch("infra.standalone_accountability_watchdog.check_foyer_and_vram", return_value={"name": "Foyer", "passed": True, "detail": "OK"}), \
             patch("infra.standalone_accountability_watchdog.check_stale_locks", return_value={"name": "Locks", "passed": True, "detail": "OK"}), \
             patch("infra.standalone_accountability_watchdog.check_nightly_forge_liveness", return_value={"name": "Forge", "passed": True, "detail": "OK"}), \
             patch("infra.standalone_accountability_watchdog.check_lora_training", return_value={"name": "LoRA", "passed": True, "detail": "OK"}), \
             patch("infra.standalone_accountability_watchdog.check_subconscious_dreaming", return_value={"name": "Dreams", "passed": True, "detail": "OK"}), \
             patch("infra.standalone_accountability_watchdog.check_morning_round_table", return_value={"name": "Probe", "passed": True, "detail": "OK"}), \
             patch("infra.standalone_accountability_watchdog.check_swap_pressure", return_value={"name": "Swap", "passed": True, "detail": "High swap", "swap_utilization_pct": 85.0, "swap_peak_mb": 900.0, "swap_current_mb": 850.0}), \
             patch("infra.standalone_accountability_watchdog.check_arc_b580_rebar", return_value={"name": "ReBAR", "passed": True, "detail": "BAR2=16.0 GiB", "bar2_mb": 16384.0}), \
             patch("infra.standalone_accountability_watchdog.check_sanitization_tripwire", return_value={"name": "Sanitization", "passed": True, "detail": "OK"}), \
             patch("infra.standalone_accountability_watchdog.logger.warning") as mock_warn:
        digest = audit_and_emit_digest(run_live_probe=False)
        assert digest["overall_status"] == "PASS"
        assert digest["passed_checks"] == 10
        assert mock_warn.called
        assert "Swap utilization at %.1f%%" in mock_warn.call_args[0][0]
        assert mock_warn.call_args[0][1] == 85.0


def test_subconscious_dreaming_freshness(tmp_path):
    """[Story 117.31 / SPR_117_0 G2] Dual-file dreaming contract: BOTH a fresh valid
    nightly_dialogue.json (WYWO_MORNING_BRIEFING, not aborted) AND non-empty gems required."""
    dialogue_path = tmp_path / "nightly_dialogue.json"
    gems_path = tmp_path / "latest_synthesis_gems.json"

    def write_fresh_dialogue():
        dialogue_path.write_text(json.dumps({
            "type": "WYWO_MORNING_BRIEFING",
            "loop_id": "LOOP-006",
            "message": "all quiet",
        }))

    # Case 1: Fresh valid dialogue + non-empty gems -> pass
    write_fresh_dialogue()
    gems_path.write_text(json.dumps({"gems": [{"id": "g1"}, {"id": "g2"}]}))
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path):
        res = check_subconscious_dreaming()
        assert res["passed"] is True
        assert res["count"] == 2

    # Case 2: Stale dialogue (>24.5h) + fresh gems -> fail, STALE detail
    write_fresh_dialogue()
    old = time.time() - int(25 * 3600)  # 25h ago
    os.utime(dialogue_path, (old, old))
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path):
        res = check_subconscious_dreaming()
        assert res["passed"] is False
        assert "STALE" in res["detail"]

    # Case 3: Fresh dialogue + empty gems -> fail, Gems empty
    write_fresh_dialogue()
    gems_path.write_text(json.dumps({"gems": []}))
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path):
        res = check_subconscious_dreaming()
        assert res["passed"] is False
        assert "Gems empty" in res["detail"]
        assert res["count"] == 0


def test_sanitization_tripwire(tmp_path):
    import datetime
    from infra.standalone_accountability_watchdog import check_sanitization_tripwire
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path):
        res = check_sanitization_tripwire()
        assert res["passed"] is True

    ledger = tmp_path / "sanitization_escape_ledger.jsonl"
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    ledger.write_text(
        json.dumps({"timestamp": now_iso, "loop_id": "LOOP-006", "matched_rules": ["rule_password_prompt"]}) + "\n"
    )
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path):
        res = check_sanitization_tripwire()
        assert res["passed"] is False
        assert len(res["escaped_entries"]) == 1
        assert res["escaped_entries"][0]["field"] == "UNKNOWN"
        assert res["escaped_entries"][0]["matched_rules"] == ["rule_password_prompt"]


def test_arc_b580_rebar_check(tmp_path):
    """[LAB-120 / SPR-116.15] Verify 16 GiB BAR2 passes and 256 MiB Small BAR fails loudly."""
    res_file = tmp_path / "resource"

    # Case 1: Full 16 GiB ReBAR (0xc00000000 .. 0xfffffffff)
    res_file.write_text(
        "0x00000000ec000000 0x00000000ecffffff 0x0000000000140204\n"
        "0x0000000000000000 0x0000000000000000 0x0000000000000000\n"
        "0x0000000c00000000 0x0000000fffffffff 0x000000000014220c\n"
    )
    with patch("infra.standalone_accountability_watchdog.ARC_B580_PCI_RESOURCE", res_file):
        res = check_arc_b580_rebar()
        assert res["passed"] is True
        assert res["bar2_mb"] == 16384.0
        assert "16.0 GiB" in res["detail"]

    # Case 2: Small BAR regression (256 MiB: 0xd0000000 .. 0xdfffffff)
    res_file.write_text(
        "0x00000000ec000000 0x00000000ecffffff 0x0000000000140204\n"
        "0x0000000000000000 0x0000000000000000 0x0000000000000000\n"
        "0x00000000d0000000 0x00000000dfffffff 0x000000000014220c\n"
    )
    with patch("infra.standalone_accountability_watchdog.ARC_B580_PCI_RESOURCE", res_file):
        res = check_arc_b580_rebar()
        assert res["passed"] is False
        assert res["bar2_mb"] == 256.0
        assert "SMALL BAR DETECTED" in res["detail"]


def test_ignition_server_start_silicon_rebar_no_green_lie():
    """[LAB-120 / SPR-116.15] IgnitionManager flips OPERATIONAL -> DEGRADED on Small BAR."""
    from v5.ignition.manager import IgnitionManager

    mgr = IgnitionManager()
    mgr.status.state = "OPERATIONAL"
    with patch(
        "infra.standalone_accountability_watchdog.check_arc_b580_rebar",
        return_value={"name": "ReBAR", "passed": False, "detail": "SMALL BAR DETECTED: BAR2=256 MiB", "bar2_mb": 256.0},
    ), patch("os.path.exists", return_value=False), patch.object(mgr, "record_pager") as mock_pager:
        out = mgr.verify_silicon_rebar_and_initrd()
        assert out["silicon_health"] == "DEGRADED"
        assert mgr.status.state == "DEGRADED"
        assert len(mgr.silicon_warnings) == 1
        assert mock_pager.called

    # Nominal 16 GiB keeps OPERATIONAL
    mgr2 = IgnitionManager()
    mgr2.status.state = "OPERATIONAL"
    with patch(
        "infra.standalone_accountability_watchdog.check_arc_b580_rebar",
        return_value={"name": "ReBAR", "passed": True, "detail": "BAR2=16.0 GiB", "bar2_mb": 16384.0},
    ), patch("os.path.exists", return_value=False):
        out2 = mgr2.verify_silicon_rebar_and_initrd()
        assert out2["silicon_health"] == "NOMINAL"
        assert mgr2.status.state == "OPERATIONAL"
        assert mgr2.silicon_warnings == []
        d2 = mgr2.status.to_dict()
        assert d2["silicon_health"] == "NOMINAL"
        assert d2["arc_rebar_gb"] == 16.0
        assert d2["vitals"]["silicon_health"] == "NOMINAL"


def test_ignition_update_status_never_publishes_silicon_unknown(tmp_path):
    """[SPR-116.16] update_status_file auto-populates silicon_health if still UNKNOWN."""
    from v5.ignition import manager as mgr_mod

    status_out = tmp_path / "status.json"
    mgr = mgr_mod.IgnitionManager()
    mgr.status.state = "OPERATIONAL"
    assert mgr.silicon_health == "UNKNOWN"

    with patch.object(mgr_mod, "STATUS_JSON", str(status_out)), patch(
        "infra.standalone_accountability_watchdog.check_arc_b580_rebar",
        return_value={"name": "ReBAR", "passed": True, "detail": "BAR2=16.0 GiB", "bar2_mb": 16384.0},
    ), patch("os.path.exists", return_value=False):
        mgr.update_status_file()

    written = json.loads(status_out.read_text())
    assert written["silicon_health"] == "NOMINAL"
    assert written["arc_rebar_gb"] == 16.0
    assert written["vitals"]["silicon_health"] == "NOMINAL"


def test_morning_probe_parses_stdout_json_on_nonzero_exit():
    """Exit 1 with JSON on stdout and empty stderr surfaces real probe detail, never 'empty output'."""
    from types import SimpleNamespace
    from infra import standalone_accountability_watchdog as wd

    payload = json.dumps({
        "status": "DEGRADED",
        "critic_score": 0.0,
        "sovereign_quorum": False,
        "greeting_latency_ms": 1450,
        "error": "No sovereign quorum: Deep Thought skipped after empty CHUNK-1",
    })
    fake_proc = SimpleNamespace(returncode=1, stdout=payload, stderr="")

    with patch.object(wd.subprocess, "run", return_value=fake_proc), patch.object(
        wd, "load_mo_expectation", return_value=None
    ):
        res = wd.check_morning_round_table(run_live=True)

    assert res["passed"] is False
    assert "empty output" not in res["detail"]
    assert "Status: DEGRADED" in res["detail"]
    assert "sovereign_quorum=False" in res["detail"]
    assert "Deep Thought skipped" in res["detail"]


def test_morning_probe_nonzero_exit_falls_back_to_stdout_when_not_json():
    """Non-JSON exit 1 with empty stderr falls back to stdout text instead of 'empty output'."""
    from types import SimpleNamespace
    from infra import standalone_accountability_watchdog as wd

    fake_proc = SimpleNamespace(returncode=1, stdout="FATAL: WebSocket handshake refused on :8765", stderr="")

    with patch.object(wd.subprocess, "run", return_value=fake_proc):
        res = wd.check_morning_round_table(run_live=True)

    assert res["passed"] is False
    assert "WebSocket handshake refused" in res["detail"]
    assert "empty output" not in res["detail"]


def test_dreaming_aborted_nightly_dialogue_must_fail(tmp_path):
    """[Story 117.31 / SPR_117_0 G2] A fresh but ABORT-stamped nightly_dialogue.json MUST fail."""
    dialogue_path = tmp_path / "nightly_dialogue.json"
    gems_path = tmp_path / "latest_synthesis_gems.json"
    dialogue_path.write_text(json.dumps({
        "type": "WYWO_MORNING_BRIEFING",
        "status": "ABORT",
        "message": "ABORT: silicon rebar refused",
    }))
    gems_path.write_text(json.dumps({"gems": [{"id": "g1"}]}))
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path):
        res = check_subconscious_dreaming()
    assert res["passed"] is False
    assert "ABORTED" in res["detail"]


def test_forge_pre_0200_completion_must_fail(tmp_path):
    """[Story 117.31 / SPR_117_0 G3] A COMPLETED forge run whose last_completed_timestamp
    predates the most recent local 02:00 MUST be flagged STALE (pre-02:00)."""
    forge_state = tmp_path / "nightly_forge_state.json"
    stale_ts = time.time() - 30 * 3600  # 30h ago: predates most recent 02:00 in any timezone
    forge_state.write_text(json.dumps({
        "status": "COMPLETED",
        "winner_pid": os.getpid(),
        "last_completed_timestamp": stale_ts,
    }))
    with patch("infra.standalone_accountability_watchdog.NIGHTLY_FORGE_STATE", forge_state):
        res = check_nightly_forge_liveness()
    assert res["passed"] is False
    assert "STALE (pre-02:00)" in res["detail"]


def test_swap_over_80pct_must_fail(tmp_path):
    """[Story 117.31 / SPR_117_0 G6] Swap utilization >80% MUST fail with HIGH SWAP detail."""
    from infra.standalone_accountability_watchdog import check_swap_pressure
    peak_file = tmp_path / "memory.swap.peak"
    curr_file = tmp_path / "memory.swap.current"
    max_file = tmp_path / "memory.swap.max"
    peak_file.write_text("104857600\n")   # 100 MB
    curr_file.write_text("85196800\n")    # 85 MB -> 85% utilization
    max_file.write_text("104857600\n")    # 100 MB
    with patch("infra.standalone_accountability_watchdog.CGROUP_SWAP_PEAK", peak_file), \
         patch("infra.standalone_accountability_watchdog.CGROUP_SWAP_CURRENT", curr_file), \
         patch("infra.standalone_accountability_watchdog.CGROUP_SWAP_MAX", max_file):
        res = check_swap_pressure()
    assert res["passed"] is False
    assert "HIGH SWAP" in res["detail"]
    assert res["swap_utilization_pct"] > 80.0


def test_malformed_sanitization_ledger_must_fail(tmp_path):
    """[Story 117.31 / SPR_117_0 G7] A malformed JSON line in the escape ledger MUST fail."""
    from infra.standalone_accountability_watchdog import check_sanitization_tripwire
    ledger = tmp_path / "sanitization_escape_ledger.jsonl"
    valid = json.dumps({"timestamp": "2020-01-01T00:00:00Z", "field": "x", "matched_rules": []})
    ledger.write_text(valid + "\n{not valid json\n")
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path):
        res = check_sanitization_tripwire()
    assert res["passed"] is False
    assert "Corrupted entry in sanitization_escape_ledger.jsonl" in res["detail"]


def test_stale_enabled_lora_must_fail(tmp_path):
    """[Story 117.31 / SPR_117_0] An enabled LoRA run whose completion is >=25h old MUST fail."""
    lora_state = tmp_path / "nightly_lora_training_state.json"
    infra_cfg = tmp_path / "infrastructure.json"
    infra_cfg.write_text(json.dumps({"forge": {"lora_training_enabled": True}}))
    lora_state.write_text(json.dumps({
        "status": "COMPLETED",
        "last_completed_timestamp": time.time() - 30 * 3600,  # 30h ago
    }))
    with patch("infra.standalone_accountability_watchdog.NIGHTLY_LORA_STATE", lora_state), \
         patch("infra.standalone_accountability_watchdog.CONFIG_DIR", tmp_path):
        res = check_lora_training()
    assert res["passed"] is False
    assert "STALE" in res["detail"]



