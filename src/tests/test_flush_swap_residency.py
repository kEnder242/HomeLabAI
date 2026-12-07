# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""[FEAT-665 / BKM-062] Anti-green-lie tests for nightly_forge.flush_swap_residency()."""

import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import infra.nightly_forge as nf


def test_flush_swap_residency_injects_user_dbus_env_and_verifies_pid_change(monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    monkeypatch.setattr(os, "getuid", lambda: 1000)

    calls = []
    pids = iter(["3442", "9876"])

    def _fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs.get("env", {})))
        if "show" in cmd:
            return SimpleNamespace(returncode=0, stdout=next(pids) + "\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(nf.subprocess, "run", _fake_run)
    monkeypatch.setattr(nf, "write_step_log", MagicMock())
    monkeypatch.setattr(nf.requests, "get", lambda url, timeout=2: SimpleNamespace(status_code=200))

    assert nf.flush_swap_residency() is True
    restart_call = [c for c in calls if "restart" in c[0]][0]
    assert restart_call[1]["XDG_RUNTIME_DIR"] == "/run/user/1000"
    assert restart_call[1]["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/1000/bus"


def test_flush_swap_residency_fails_loudly_on_nonzero_systemctl(monkeypatch):
    def _fake_run(cmd, **kwargs):
        if "show" in cmd:
            return SimpleNamespace(returncode=1, stdout="", stderr="Failed to connect to bus: No medium found")
        return SimpleNamespace(returncode=1, stdout="", stderr="Failed to connect to bus: No medium found")

    step_log = MagicMock()
    monkeypatch.setattr(nf.subprocess, "run", _fake_run)
    monkeypatch.setattr(nf, "write_step_log", step_log)

    assert nf.flush_swap_residency() is False
    step_log.assert_called_once()
    assert step_log.call_args[0][0] == "HEADROOM_SWAP_FLUSH_FAILED"


def test_flush_swap_residency_fails_loudly_if_pid_unchanged(monkeypatch):
    def _fake_run(cmd, **kwargs):
        if "show" in cmd:
            return SimpleNamespace(returncode=0, stdout="3442\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    step_log = MagicMock()
    monkeypatch.setattr(nf.subprocess, "run", _fake_run)
    monkeypatch.setattr(nf, "write_step_log", step_log)

    assert nf.flush_swap_residency() is False
    assert step_log.call_args[0][0] == "HEADROOM_SWAP_FLUSH_FAILED"
