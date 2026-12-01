# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import os
import subprocess
import sys

import pytest
import requests


def _find_repo_root(start_dir: str) -> str:
    """Walk up from start_dir until a directory containing a .git entry is found."""
    current = os.path.abspath(start_dir)
    while True:
        if os.path.exists(os.path.join(current, ".git")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return os.path.abspath(start_dir)
        current = parent


REPO_ROOT = _find_repo_root(os.path.dirname(__file__))


_SRC_ROOT = os.path.join(REPO_ROOT, "src")
if _SRC_ROOT not in sys.path:
    sys.path.insert(0, _SRC_ROOT)
from infra.lab_dirty_state import evaluate_commit_drift


def get_bytecode_status(
    repo_root: str | None = None,
) -> tuple[str | None, str | None, bool | None, list[str]]:
    """[FEAT-524] Core evaluator for local Git HEAD vs served Lab Attendant boot commit + dirty tree check."""
    root = repo_root or REPO_ROOT
    local_commit: str | None = None
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short=7", "HEAD"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            local_commit = result.stdout.strip()
    except Exception:
        local_commit = None

    dirty_files: list[str] = []
    try:
        diff_res = subprocess.run(
            ["git", "status", "--porcelain", "src/"],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if diff_res.returncode == 0 and diff_res.stdout.strip():
            raw_dirty = [line.strip() for line in diff_res.stdout.strip().split("\n") if line.strip()]
            # Focus on daemon resident python files; exclude test harness files
            dirty_files = [
                f for f in raw_dirty
                if not ("/tests/" in f or "src/tests" in f or "probe_" in f or "watchdog" in f)
                and any(pkg in f for pkg in ("src/v5/", "src/logic/", "src/nodes/", "src/infra/", "src/lab_attendant.py"))
            ]
    except Exception:
        pass

    served_commit: str | None = None
    is_vocal_status: bool | None = None
    try:
        response = requests.get("http://127.0.0.1:8765/status?timeout=60", timeout=60)
        if response.status_code == 200:
            data = response.json()
            served_commit = data.get("boot_commit")
            is_vocal_status = data.get("vocal", False)
        else:
            ver_resp = requests.get("http://127.0.0.1:8765/version", timeout=2)
            if ver_resp.status_code == 200:
                served_commit = ver_resp.json().get("boot_commit")
    except Exception:
        served_commit = None

    return local_commit, served_commit, is_vocal_status, dirty_files


def assert_live_bytecode(repo_root: str | None = None, enforce_vocal: bool = False, allow_dirty: bool = False):
    """[FEAT-524] Standalone / Pytest callable gate enforcing fresh bytecode and clean src/ before live runs."""
    local_commit, served_commit, is_vocal_status, dirty_files = get_bytecode_status(repo_root)

    if not served_commit:
        err = (
            "LIVE INTEGRITY VIOLATION: Lab attendant is unreachable on port 8765.\n"
            "Live certification requires an active, running lab attendant service."
        )
        if "pytest" in sys.modules:
            pytest.fail(err)
        else:
            _print_warning_box(
                f"[ERROR] SERVER UNREACHABLE\nLocal: {local_commit}\nServed: unknown"
            )
            raise RuntimeError(err)

    if local_commit and served_commit:
        drift = evaluate_commit_drift(repo_root or REPO_ROOT, served_commit, local_commit)
        if drift["stale"] and not drift["passive_only"]:
            err = (
                f"LIVE INTEGRITY VIOLATION: Stale bytecode detected on port 8765!\n"
                f"Local Git Commit:   {local_commit}\n"
                f"Served Boot Commit: {served_commit}\n"
                f"The live server must match current git HEAD before live certification.\n"
                f"Action required: 'sudo systemctl restart lab-attendant.service'"
            )
            if "pytest" in sys.modules:
                pytest.fail(err)
            else:
                _print_warning_box(
                    f"[ERROR] STALE BYTECODE\nLocal:  {local_commit}\nServed: {served_commit}"
                )
                raise RuntimeError(err)

    if not allow_dirty and dirty_files:
        err = (
            f"LIVE INTEGRITY VIOLATION: Lab working tree is DIRTY in src/!\n"
            f"Modified files ({len(dirty_files)}):\n  " + "\n  ".join(dirty_files[:10]) + "\n"
            f"The live server is running pre-edit bytecode. Testing dirty code against stale server memory is strictly forbidden [BKM-024].\n"
            f"Action required: Commit changes or discard them, then run 'sudo systemctl restart lab-attendant.service'."
        )
        if "pytest" in sys.modules:
            pytest.fail(err)
        else:
            _print_warning_box(
                f"[ERROR] DIRTY WORKING TREE IN src/\n{len(dirty_files)} uncommitted files"
            )
            raise RuntimeError(err)

    if enforce_vocal and not is_vocal_status:
        err = "LIVE INTEGRITY VIOLATION: Lab is not in a vocal state (vocal=False)."
        if "pytest" in sys.modules:
            pytest.fail(err)
        else:
            _print_warning_box(
                "[ERROR] LAB NOT VOCAL\nDaemon is running but vocal=False"
            )
            raise RuntimeError(err)

    return True


PENDING_RESET_PATH = (
    "/home/jallred/Dev_Lab/Portfolio_Dev/field_notes/data/pending_reset.json"
)


def get_pending_reset_info() -> dict:
    """[FEAT-537] Reads pending reset action and quiet window state."""
    import json

    if os.path.exists(PENDING_RESET_PATH):
        try:
            with open(PENDING_RESET_PATH, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "pending_action": "NONE",
        "action_level": 0,
        "timer_expiry_ts": 0,
        "reasons": [],
    }


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    """Pytest session start hook to verify boot commit consistency.

    Computes local git commit and fetches served commit from lab-attendant.
    Prints actionable SOFT_RELOAD / DEEP_RESET warnings if mismatch detected.
    """
    local_commit, served_commit, is_vocal_status, dirty_files = get_bytecode_status()

    # Generate appropriate output
    global _LOCAL_COMMIT, _SERVED_COMMIT, _IS_VOCAL_STATUS
    _LOCAL_COMMIT = local_commit
    _SERVED_COMMIT = served_commit
    _IS_VOCAL_STATUS = is_vocal_status

    if local_commit and served_commit:
        vocal_tag = f" | vocal={is_vocal_status}" if is_vocal_status is not None else ""
        if local_commit == served_commit:
            print(f"✅ boot commit OK: {local_commit}{vocal_tag}")
        else:
            pending = get_pending_reset_info()
            action = pending.get("pending_action", "SOFT_RELOAD")
            if action == "NONE":
                action = "SOFT_RELOAD"

            reasons = pending.get("reasons", [])
            reason_str = f"\nTrigger: {reasons[0]}" if reasons else ""

            _print_warning_box(
                f"[WARN] STALE BYTECODE ({action})\nLocal:   {local_commit}\nServed:  {served_commit}{vocal_tag}{reason_str}"
            )
    elif local_commit:
        _print_warning_box(
            f"[WARN] SERVER UNREACHABLE\nLocal:  {local_commit}\nServed: unknown"
        )
    elif served_commit:
        _print_warning_box(
            f"[WARN] GIT UNAVAILABLE\nLocal:  unknown\nServed: {served_commit}"
        )
    else:
        print("[WARN] Could not determine boot commit (git/service unavailable)")


_LOCAL_COMMIT: str | None = None
_SERVED_COMMIT: str | None = None
_IS_VOCAL_STATUS: bool | None = None


@pytest.fixture(autouse=True)
def live_bytecode_gate(request):
    """[FEAT-524] LIVE IS GOD Invariant Gate.
    Automatically aborts any test marked with @pytest.mark.live if the served
    lab attendant process on port 8765 is running stale bytecode or is unreachable.
    """
    if request.node.get_closest_marker("live"):
        assert_live_bytecode()


def is_vocal(status_url: str = "http://127.0.0.1:8765/status") -> bool:
    """Direct, single-property source of truth for lab vocality."""
    try:
        resp = requests.get(status_url, timeout=2)
        return resp.status_code == 200 and resp.json().get("vocal", False) is True
    except Exception:
        return False


@pytest.fixture(scope="session")
def live_vocal():
    """Pytest fixture ensuring the lab attendant is reachable, vocal is True,
    and running fresh bytecode matching local git HEAD.
    Fails the test session explicitly if dormant, offline, or running stale bytecode.
    """
    if _LOCAL_COMMIT and _SERVED_COMMIT and _LOCAL_COMMIT != _SERVED_COMMIT:
        pytest.fail(
            f"LIVE INTEGRITY VIOLATION (BKM-024): Stale bytecode served on port 8765!\n"
            f"Local Git HEAD:    {_LOCAL_COMMIT}\n"
            f"Served Boot Commit: {_SERVED_COMMIT}\n"
            f"Action required: Restart the Foyer daemon or execute 'sudo systemctl restart lab-attendant.service'"
        )

    try:
        resp = requests.get("http://127.0.0.1:8765/status?timeout=60", timeout=60)
        if resp.status_code != 200:
            pytest.fail(
                f"Lab Attendant status endpoint returned HTTP {resp.status_code}"
            )
        data = resp.json()
        if not data.get("vocal", False):
            pytest.fail(
                f"Lab is not in vocal state (state={data.get('state')}, vocal={data.get('vocal')})"
            )
        return data
    except requests.exceptions.RequestException as e:
        pytest.fail(f"Lab Attendant unreachable on port 8765: {e}")


def _print_warning_box(message: str):
    """Print ASCII box with warning message."""
    lines = message.split("\n")
    max_len = max(len(line) for line in lines)
    border = "=" * (max_len + 4)
    print(border)
    for line in lines:
        print(f"| {line.ljust(max_len)} |")
    print(border)


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Prints a clear live verification reminder at the very end of every test run."""
    global _LOCAL_COMMIT, _SERVED_COMMIT
    if _LOCAL_COMMIT and _SERVED_COMMIT:
        if _LOCAL_COMMIT != _SERVED_COMMIT:
            import time

            pending = get_pending_reset_info()
            action = pending.get("pending_action", "SOFT_RELOAD")
            if action == "NONE":
                action = "SOFT_RELOAD"
            expiry = pending.get("timer_expiry_ts", 0)
            now = time.time()
            rem = f" ({int((expiry - now)/60)}m quiet window)" if expiry > now else ""
            reasons = pending.get("reasons", [])
            reasons_str = f"\nTriggered by: {', '.join(reasons[:2])}" if reasons else ""

            if action == "DEEP_RESET":
                fix_msg = "Core architecture changed. OS process bounce required (or wait for auto-reboot)."
            else:
                fix_msg = "Resident modules changed. Fast hot-reload available via POST /reload_residents (VRAM preserved)."

            terminalreporter.section(
                "⚠️ LIVE LAB SYNCHRONIZATION NOTICE (BKM-024)", sep="=", yellow=True
            )
            terminalreporter.write_line(
                f"STALE BYTECODE DETECTED [{action}{rem}]: Local HEAD ({_LOCAL_COMMIT}) != Served ({_SERVED_COMMIT})\n"
                f"Prescription: {fix_msg}{reasons_str}\n"
                "Fast unit tests/mocks verified isolated logic, but final task certification requires\n"
                "verifying against the active running daemon (matching Git HEAD) and live endpoints."
            )
        else:
            terminalreporter.write_line(
                f"🎯 Live Lab Synchronized: Boot commit {_SERVED_COMMIT} matches Local HEAD."
            )
    elif _LOCAL_COMMIT and not _SERVED_COMMIT:
        terminalreporter.section(
            "ℹ️ OFFLINE TEST RUN NOTICE (BKM-024)", sep="=", yellow=True
        )
        terminalreporter.write_line(
            "Lab server on port 8765 is offline. Fast mocks passed, but final live certification is pending."
        )
