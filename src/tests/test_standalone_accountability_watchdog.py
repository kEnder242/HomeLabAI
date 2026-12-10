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


# --- Sprint 118.0 (Story 118.1) Scheduled Maintenance Window & Oracle Polish Tests ---

def test_maintenance_window_active_future_expired_and_malformed():
    """[Story 118.1] get_active_maintenance_window handles active, future, expired, naive, inverted & malformed safely."""
    import datetime
    from infra.standalone_accountability_watchdog import get_active_maintenance_window

    now = datetime.datetime(2026, 12, 15, 12, 0, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-8)))

    active_cfg = {
        "maintenance_window": {
            "starts_at": "2026-12-13T18:00:00-08:00",
            "ends_at": "2027-01-02T23:59:59-08:00",
            "reason": "Holiday Travel",
            "expected_offline_nodes": ["M5_AIR", "KENDER"],
            "suppress_checks": ["Synthetic Morning Round Table Probe"],
        }
    }
    res_active = get_active_maintenance_window(cfg=active_cfg, now=now)
    assert res_active is not None
    assert res_active["reason"] == "Holiday Travel"

    # Future window -> None
    future_now = datetime.datetime(2026, 12, 10, 9, 0, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-8)))
    assert get_active_maintenance_window(cfg=active_cfg, now=future_now) is None

    # Expired window -> None
    expired_now = datetime.datetime(2027, 1, 3, 0, 0, 1, tzinfo=datetime.timezone(datetime.timedelta(hours=-8)))
    assert get_active_maintenance_window(cfg=active_cfg, now=expired_now) is None

    # Inverted window (ends <= starts) -> None
    inverted_cfg = {
        "maintenance_window": {
            "starts_at": "2026-12-20T00:00:00-08:00",
            "ends_at": "2026-12-15T00:00:00-08:00",
        }
    }
    assert get_active_maintenance_window(cfg=inverted_cfg, now=now) is None

    # Malformed timestamp -> fail-safe None (never raises)
    bad_cfg = {
        "maintenance_window": {
            "starts_at": "not-an-iso-timestamp",
            "ends_at": "2027-01-02T23:59:59-08:00",
        }
    }
    assert get_active_maintenance_window(cfg=bad_cfg, now=now) is None

    # Naive timestamps parsed in local tz without TypeError
    naive_cfg = {
        "maintenance_window": {
            "starts_at": "2026-12-13T18:00:00",
            "ends_at": "2027-01-02T23:59:59",
            "reason": "Naive Window",
        }
    }
    res_naive = get_active_maintenance_window(cfg=naive_cfg, now=datetime.datetime(2026, 12, 15, 12, 0, 0))
    assert res_naive is not None
    assert res_naive["reason"] == "Naive Window"


def test_probe_remote_quorum_only_detection_and_pinning():
    """[Story 118.1 / Oracle R6] Pin probe_round_table_accountability.py:442 fallback string & strict quorum gate."""
    import infra.standalone_accountability_watchdog as wd

    # Case 1: Exact probe L442 fallback error + healthy foyer ("OPERATIONAL" & "WAKING") -> remote_quorum_only=True
    for foyer_state in ("OPERATIONAL", "WAKING"):
        payload = {
            "status": "DEGRADED",
            "critic_score": 0.0,
            "sovereign_quorum": False,
            "foyer_state": foyer_state,
            "greeting_latency_ms": 42,
            "error": "Triage succeeded, but no genuine online judicial score was recorded",
        }
        mock_proc = MagicMock(returncode=2, stdout=json.dumps(payload), stderr="")
        with patch("infra.standalone_accountability_watchdog.subprocess.run", return_value=mock_proc), \
             patch("infra.standalone_accountability_watchdog.load_mo_expectation", return_value=None):
            res = wd.check_morning_round_table(run_live=True)
        assert res["passed"] is False
        assert res["remote_quorum_only"] is True

    # Case 2: Foyer OFFLINE -> NOT remote_quorum_only (must stay loud!)
    payload_foyer_down = {
        "status": "DEGRADED",
        "critic_score": 0.0,
        "sovereign_quorum": False,
        "foyer_state": "OFFLINE",
        "error": "Triage succeeded, but no genuine online judicial score was recorded",
    }
    mock_proc_down = MagicMock(returncode=1, stdout=json.dumps(payload_foyer_down), stderr="")
    with patch("infra.standalone_accountability_watchdog.subprocess.run", return_value=mock_proc_down), \
         patch("infra.standalone_accountability_watchdog.load_mo_expectation", return_value=None):
        res_down = wd.check_morning_round_table(run_live=True)
    assert res_down["passed"] is False
    assert res_down["remote_quorum_only"] is False

    # Case 3: Sovereign quorum OK but low critic score -> NOT remote_quorum_only
    payload_low_score = {
        "status": "DEGRADED",
        "critic_score": 0.35,
        "sovereign_quorum": True,
        "foyer_state": "OPERATIONAL",
        "error": "Critic below threshold",
    }
    mock_proc_low = MagicMock(returncode=2, stdout=json.dumps(payload_low_score), stderr="")
    with patch("infra.standalone_accountability_watchdog.subprocess.run", return_value=mock_proc_low), \
         patch("infra.standalone_accountability_watchdog.load_mo_expectation", return_value=None):
        res_low = wd.check_morning_round_table(run_live=True)
    assert res_low["passed"] is False
    assert res_low["remote_quorum_only"] is False


def test_audit_active_maintenance_suppresses_remote_quorum_probe_only(tmp_path):
    """[Story 118.1] Active window + remote_quorum_only probe fail -> overall_status=MAINTENANCE, zero pager, ledger logged."""
    import infra.standalone_accountability_watchdog as wd

    active_mw = {
        "starts_at": "2026-12-13T18:00:00-08:00",
        "ends_at": "2027-01-02T23:59:59-08:00",
        "reason": "Holiday Travel",
        "expected_offline_nodes": ["M5_AIR", "KENDER"],
        "suppress_checks": ["Synthetic Morning Round Table Probe"],
    }
    ok = lambda name: {"name": name, "passed": True, "detail": "OK"}
    probe_fail = {
        "name": "Synthetic Morning Round Table Probe",
        "passed": False,
        "detail": "Status: DEGRADED, Critic Score: 0.00 (exit 2; sovereign_quorum=False; Triage succeeded, but no genuine online judicial score was recorded)",
        "critic_score": 0.0,
        "remote_quorum_only": True,
    }
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path), \
         patch("infra.standalone_accountability_watchdog.get_active_maintenance_window", return_value=active_mw), \
         patch("infra.standalone_accountability_watchdog.check_gpu_power_clamp", return_value=ok("GPU")), \
         patch("infra.standalone_accountability_watchdog.check_foyer_and_vram", return_value=ok("Foyer")), \
         patch("infra.standalone_accountability_watchdog.check_stale_locks", return_value=ok("Locks")), \
         patch("infra.standalone_accountability_watchdog.check_nightly_forge_liveness", return_value={**ok("Forge"), "status": "COMPLETED"}), \
         patch("infra.standalone_accountability_watchdog.check_lora_training", return_value=ok("LoRA")), \
         patch("infra.standalone_accountability_watchdog.check_subconscious_dreaming", return_value=ok("Dream")), \
         patch("infra.standalone_accountability_watchdog.check_sanitization_tripwire", return_value=ok("Sanit")), \
         patch("infra.standalone_accountability_watchdog.check_morning_round_table", return_value=probe_fail), \
         patch("infra.standalone_accountability_watchdog.check_swap_pressure", return_value={**ok("Swap"), "swap_utilization_pct": 12.0}), \
         patch("infra.standalone_accountability_watchdog.check_arc_b580_rebar", return_value=ok("ReBAR")), \
         patch("infra.standalone_accountability_watchdog.trigger_pager") as mock_pager:
        digest = wd.audit_and_emit_digest(run_live_probe=True)

    assert digest["overall_status"] == "MAINTENANCE"
    assert digest["passed_checks"] == 9
    assert digest["total_checks"] == 10
    assert digest["discrepancies"] == []
    assert len(digest["suppressed_discrepancies"]) == 1
    assert "[MAINTENANCE SUPPRESSED]" in digest["suppressed_discrepancies"][0]
    assert digest["maintenance_window"]["reason"] == "Holiday Travel"
    mock_pager.assert_not_called()

    # Verify accountability_ledger.jsonl carries maintenance metadata (Oracle R5)
    ledger_lines = (tmp_path / wd.LEDGER_FILE).read_text(encoding="utf-8").strip().splitlines()
    assert len(ledger_lines) == 1
    ledger_entry = json.loads(ledger_lines[0])
    assert ledger_entry["overall_status"] == "MAINTENANCE"
    assert len(ledger_entry["suppressed_discrepancies"]) == 1
    assert ledger_entry["maintenance_window"]["reason"] == "Holiday Travel"


def test_audit_active_maintenance_never_suppresses_z87_failures(tmp_path):
    """[Story 118.1 / Oracle R2] Unsuppressed z87 failure MUST stay DEGRADED/FAIL and page even during active maintenance."""
    import infra.standalone_accountability_watchdog as wd

    # Even if an operator puts a local z87 check name into suppress_checks, strict allowlist ignores it!
    active_mw = {
        "starts_at": "2026-12-13T18:00:00-08:00",
        "ends_at": "2027-01-02T23:59:59-08:00",
        "reason": "Holiday Travel",
        "expected_offline_nodes": ["M5_AIR", "KENDER"],
        "suppress_checks": [
            "Synthetic Morning Round Table Probe",
            "Subconscious Dreaming (Nightly Dialogue & Gems)",
        ],
    }
    ok = lambda name: {"name": name, "passed": True, "detail": "OK"}
    probe_fail = {
        "name": "Synthetic Morning Round Table Probe",
        "passed": False,
        "detail": "Status: DEGRADED (sovereign_quorum=False)",
        "critic_score": 0.0,
        "remote_quorum_only": True,
    }
    dream_fail = {
        "name": "Subconscious Dreaming (Nightly Dialogue & Gems)",
        "passed": False,
        "detail": "Nightly dialogue was ABORTED",
    }
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path), \
         patch("infra.standalone_accountability_watchdog.get_active_maintenance_window", return_value=active_mw), \
         patch("infra.standalone_accountability_watchdog.check_gpu_power_clamp", return_value=ok("GPU")), \
         patch("infra.standalone_accountability_watchdog.check_foyer_and_vram", return_value=ok("Foyer")), \
         patch("infra.standalone_accountability_watchdog.check_stale_locks", return_value=ok("Locks")), \
         patch("infra.standalone_accountability_watchdog.check_nightly_forge_liveness", return_value={**ok("Forge"), "status": "COMPLETED"}), \
         patch("infra.standalone_accountability_watchdog.check_lora_training", return_value=ok("LoRA")), \
         patch("infra.standalone_accountability_watchdog.check_subconscious_dreaming", return_value=dream_fail), \
         patch("infra.standalone_accountability_watchdog.check_sanitization_tripwire", return_value=ok("Sanit")), \
         patch("infra.standalone_accountability_watchdog.check_morning_round_table", return_value=probe_fail), \
         patch("infra.standalone_accountability_watchdog.check_swap_pressure", return_value={**ok("Swap"), "swap_utilization_pct": None}), \
         patch("infra.standalone_accountability_watchdog.check_arc_b580_rebar", return_value=ok("ReBAR")), \
         patch("infra.standalone_accountability_watchdog.trigger_pager") as mock_pager:
        digest = wd.audit_and_emit_digest(run_live_probe=True)

    # Also verifies swap_utilization_pct=None doesn't crash audit_and_emit_digest!
    assert digest["overall_status"] == "DEGRADED"
    assert "Nightly dialogue was ABORTED" in digest["discrepancies"]
    assert len(digest["suppressed_discrepancies"]) == 1
    mock_pager.assert_called_once()


def test_dreaming_narrowed_abort_scan_avoids_unrelated_keys(tmp_path):
    """[Story 118.1 / Dropped C1] Unrelated JSON metadata containing 'abort' passes; 'ABORT' in content fails."""
    dialogue_path = tmp_path / "nightly_dialogue.json"
    gems_path = tmp_path / "latest_synthesis_gems.json"
    gems_path.write_text(json.dumps({"gems": [{"id": "g1"}]}))

    # Benign occurrence of 'abort' in unrelated metadata field -> PASS
    dialogue_path.write_text(json.dumps({
        "type": "WYWO_MORNING_BRIEFING",
        "topic": "Hardware stability review",
        "content": "All local silicon checks completed cleanly.",
        "debug_notes": "Confirmed we did not abort the pipeline.",
    }))
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path):
        res_pass = check_subconscious_dreaming()
    assert res_pass["passed"] is True

    # Real ABORT in content field -> FAIL
    dialogue_path.write_text(json.dumps({
        "type": "WYWO_MORNING_BRIEFING",
        "topic": "Hardware stability review",
        "content": "ABORT: silicon offline",
    }))
    with patch("infra.standalone_accountability_watchdog.OUTPUT_DIR", tmp_path):
        res_fail = check_subconscious_dreaming()
    assert res_fail["passed"] is False
    assert "ABORTED" in res_fail["detail"]


def test_maintenance_window_cli_helpers_roundtrip(tmp_path):
    """[Story 118.1] set_maintenance_window, describe_maintenance_window, clear_maintenance_window atomic roundtrip."""
    import datetime
    import pytest
    from infra.standalone_accountability_watchdog import (
        set_maintenance_window,
        describe_maintenance_window,
        clear_maintenance_window,
    )

    cfg_path = tmp_path / "lab_accountability_thresholds.json"
    cfg_path.write_text(json.dumps({"power_clamp_watts": 250}))

    # Set future window explicitly
    mw = set_maintenance_window(
        starts_at="2026-12-13T18:00:00-08:00",
        ends_at="2027-01-02T23:59:59-08:00",
        reason="Holiday Travel",
        nodes=["M5_AIR", "KENDER"],
        thresholds_path=cfg_path,
    )
    assert mw["reason"] == "Holiday Travel"
    saved = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert saved["power_clamp_watts"] == 250  # Existing keys preserved

    before = datetime.datetime(2026, 12, 10, 10, 0, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-8)))
    during = datetime.datetime(2026, 12, 20, 10, 0, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-8)))
    after = datetime.datetime(2027, 1, 5, 10, 0, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=-8)))
    assert describe_maintenance_window(cfg=saved, now=before)["state"] == "SCHEDULED"
    assert describe_maintenance_window(cfg=saved, now=during)["state"] == "ACTIVE"
    assert describe_maintenance_window(cfg=saved, now=after)["state"] == "EXPIRED"

    # Set via --days relative to now
    mw_days = set_maintenance_window(days=2.0, reason="Short trip", thresholds_path=cfg_path)
    saved_days = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert describe_maintenance_window(cfg=saved_days)["state"] == "ACTIVE"
    assert mw_days["reason"] == "Short trip"

    # Reject inverted window
    with pytest.raises(ValueError):
        set_maintenance_window(
            starts_at="2026-12-20T00:00:00-08:00",
            ends_at="2026-12-19T00:00:00-08:00",
            thresholds_path=cfg_path,
        )

    # Clear back to INACTIVE
    clear_maintenance_window(thresholds_path=cfg_path)
    cleared = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert describe_maintenance_window(cfg=cleared)["state"] == "INACTIVE"




