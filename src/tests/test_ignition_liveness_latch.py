# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""[Story 116.1] Two-Way Liveness Probe & Watchdog Truth Gate.

Tests for engine :8088 liveness debounce/latch and Foyer green-lie detection.
Run with: pytest --noconftest src/tests/test_ignition_liveness_latch.py
"""

import asyncio
import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

# Ensure src is importable when PYTHONPATH is not set externally
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SRC = os.path.join(_REPO_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from infra.standalone_accountability_watchdog import check_foyer_and_vram
from v5.common.types import LabStatus
from v5.ignition.manager import IgnitionManager


class TestOperationalEngineLivenessLatch:
    """Tests for the OPERATIONAL state liveness debounce and DEGRADED transition."""

    @pytest.fixture
    def manager(self):
        """Create an IgnitionManager with OPERATIONAL status for liveness testing."""
        status = LabStatus()
        status.state = "OPERATIONAL"
        status.engine_up = True
        status.vocal = True
        mgr = IgnitionManager(status=status)
        mgr.recovery_in_progress = False
        return mgr

    def test_single_and_double_failed_probes_do_not_degrade(self, manager):
        """Single and double failed probes do NOT flip OPERATIONAL -> DEGRADED (debounce guard)."""
        manager.check_operational_engine_liveness = MagicMock(return_value=False)
        with patch("asyncio.create_task") as mock_create_task, \
             patch("os.path.exists", return_value=False):
            asyncio.run(manager.handle_operational_liveness_tick())
            assert manager.status.state == "OPERATIONAL"
            assert manager.status.engine_up is True
            assert manager.status.vocal is True
            assert manager._consecutive_engine_misses == 1
            mock_create_task.assert_not_called()

            asyncio.run(manager.handle_operational_liveness_tick())
            assert manager.status.state == "OPERATIONAL"
            assert manager.status.engine_up is True
            assert manager.status.vocal is True
            assert manager._consecutive_engine_misses == 2
            mock_create_task.assert_not_called()

    def test_three_failed_probes_degrade_and_trigger_recovery(self, manager):
        """3 consecutive failed probes flip state to DEGRADED and trigger ZOMBIE_8088_RECOVERY."""
        manager.check_operational_engine_liveness = MagicMock(return_value=False)
        scheduled = []
        with patch("asyncio.create_task", side_effect=lambda coro: scheduled.append(coro)), \
             patch("os.path.exists", return_value=False):
            for _ in range(3):
                asyncio.run(manager.handle_operational_liveness_tick())
        assert manager.status.state == "DEGRADED"
        assert manager.status.engine_up is False
        assert manager.status.vocal is False
        assert manager._consecutive_engine_misses == 0  # reset after tripping
        assert len(scheduled) == 1

    def test_three_failed_probes_suppressed_when_maintenance_lock(self, manager):
        """ZOMBIE_8088_RECOVERY suppressed when maintenance.lock exists."""
        manager.check_operational_engine_liveness = MagicMock(return_value=False)
        scheduled = []
        with patch("asyncio.create_task", side_effect=lambda coro: scheduled.append(coro)), \
             patch("os.path.exists", return_value=True):  # maintenance.lock present
            for _ in range(3):
                asyncio.run(manager.handle_operational_liveness_tick())
        assert manager.status.state == "DEGRADED"
        assert len(scheduled) == 0  # no recovery scheduled

    def test_successful_probe_resets_misses(self, manager):
        """A successful probe resets _consecutive_engine_misses to 0."""
        manager._consecutive_engine_misses = 3
        manager.check_operational_engine_liveness = MagicMock(return_value=True)
        asyncio.run(manager.handle_operational_liveness_tick())
        assert manager._consecutive_engine_misses == 0
        assert manager.status.state == "OPERATIONAL"

    def test_pid_reuse_unrelated_cmdline_not_live_when_http_fails(self):
        """PID reuse (unrelated cmdline) does not count as live vLLM when HTTP fails."""
        pid_file = "/tmp/vllm.pid"
        try:
            with open(pid_file, "w") as f:
                f.write(str(os.getpid()))
            mgr = IgnitionManager(status=LabStatus())
            # HTTP probe fails
            with patch("urllib.request.urlopen", side_effect=ConnectionRefusedError("refused")), \
                 patch("psutil.Process") as mock_process:
                mock_process.return_value.cmdline.return_value = ["/usr/bin/some-other-process", "--foo"]
                result = mgr.check_operational_engine_liveness()
            assert result is False
        finally:
            if os.path.exists(pid_file):
                os.remove(pid_file)


class TestWatchdogGreenLieDetection:
    """Tests for the Foyer green-lie gate in check_foyer_and_vram()."""

    def test_watchdog_green_lie_detected(self):
        """GREEN LIE DETECTED when Foyer says engine_up=True but :8088 fails 3 attempts."""
        foyer_body = json.dumps({
            "status": "OPERATIONAL", "state": "OPERATIONAL", "engine_up": True
        }).encode()
        foyer_resp = MagicMock()
        foyer_resp.status = 200
        foyer_resp.__enter__.return_value = foyer_resp
        foyer_resp.read.return_value = foyer_body

        with patch("urllib.request.urlopen", return_value=foyer_resp), \
             patch("infra.standalone_accountability_watchdog.probe_local_engine_8088",
                   return_value=(False, "conn refused")):
            result = check_foyer_and_vram()
        assert result["passed"] is False
        assert "GREEN LIE DETECTED" in result["detail"]

    def test_watchdog_passes_when_both_succeed(self):
        """Watchdog passes when Foyer engine_up=True and local :8088 probe succeeds."""
        foyer_body = json.dumps({
            "status": "OPERATIONAL", "state": "OPERATIONAL", "engine_up": True
        }).encode()
        foyer_resp = MagicMock()
        foyer_resp.status = 200
        foyer_resp.__enter__.return_value = foyer_resp
        foyer_resp.read.return_value = foyer_body

        with patch("urllib.request.urlopen", return_value=foyer_resp), \
             patch("infra.standalone_accountability_watchdog.probe_local_engine_8088",
                   return_value=(True, ":8088/v1/models HTTP 200")):
            result = check_foyer_and_vram()
        assert result["passed"] is True
        assert "UP (local :8088 verified)" in result["detail"]


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--noconftest"])
