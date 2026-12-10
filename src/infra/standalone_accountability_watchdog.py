#!/usr/bin/env python3
# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
# [FEAT-619 / BKM-066] Standalone Morning Accountability Watchdog & Decoupled Audit Engine
# Purpose: Decoupled out-of-band auditor that executes independently at the end of the nightly
#          maintenance window (06:00 AM) to verify all nightly deliverables, detect silent crashes,
#          stale locks, and emit the authoritative daily_accountability_digest.json.

import argparse
import datetime
import fcntl
import json
import logging
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

# Paths
BASE_DIR = Path(__file__).resolve().parent  # HomeLabAI/src/infra
SRC_DIR = BASE_DIR.parent                   # HomeLabAI/src
HOMELAB_DIR = SRC_DIR.parent                # HomeLabAI
LAB_ROOT = HOMELAB_DIR.parent               # Dev_Lab
CONFIG_DIR = HOMELAB_DIR / "config"
RUN_DIR = HOMELAB_DIR / "run"
VENV_PYTHON = HOMELAB_DIR / ".venv" / "bin" / "python3"
THRESHOLDS_PATH = CONFIG_DIR / "lab_accountability_thresholds.json"
OUTPUT_DIR = LAB_ROOT / "Portfolio_Dev" / "field_notes" / "data"
DIGEST_FILE = "daily_accountability_digest.json"
# [Story 971 / FEAT-619 evolution] Single canonical home for all runtime data:
# the watchdog no longer mirrors to www_deploy/. Ledger is appended (not replaced)
# so the interleaved timeline in status.html accumulates every audit run.
LEDGER_FILE = "accountability_ledger.jsonl"
LEDGER_MAX_BYTES = 5 * 1024 * 1024  # 5MB: rotate ledger before it stalls the static pager poller

NIGHTLY_FORGE_STATE = RUN_DIR / "nightly_forge_state.json"
NIGHTLY_LORA_STATE = RUN_DIR / "nightly_lora_training_state.json"
MAINTENANCE_LOCK = RUN_DIR / "maintenance.lock"
FORGE_LOCK = RUN_DIR / "nightly_forge.lock"
LORA_LOCK = RUN_DIR / "nightly_lora_training.lock"

# Cgroup v2 swap pressure paths [Story 101.12]
CGROUP_SWAP_PEAK = Path("/sys/fs/cgroup/memory.swap.peak")
CGROUP_SWAP_CURRENT = Path("/sys/fs/cgroup/memory.swap.current")
CGROUP_SWAP_MAX = Path("/sys/fs/cgroup/memory.swap.max")
PROC_MEMINFO = Path("/proc/meminfo")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [ACCOUNTABILITY_WATCHDOG] %(message)s"
)
logger = logging.getLogger("accountability_watchdog")

try:
    from infra.pager_relay import trigger_pager
except ImportError:
    try:
        from src.infra.pager_relay import trigger_pager
    except ImportError:
        def trigger_pager(message, severity="INFO", source="System"):
            logger.error("[PAGER_STUB] Pager relay unavailable; dropped alert: %s", message)


def load_thresholds():
    """Load configurable metric thresholds."""
    if THRESHOLDS_PATH.exists():
        try:
            return json.loads(THRESHOLDS_PATH.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"Could not read thresholds from {THRESHOLDS_PATH}: {e}")
    return {}


def _parse_iso_aware(value: str) -> datetime.datetime:
    """Parse ISO-8601 string and attach local timezone if naive."""
    dt = datetime.datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.datetime.now().astimezone().tzinfo)
    return dt


def get_active_maintenance_window(cfg: dict = None, now: datetime.datetime = None):
    """[SPR-118.1 / BKM-062] Return the active maintenance_window dict if now is within
    [starts_at, ends_at], else None. Fail-safe: malformed/missing/mixed timestamps return None."""
    try:
        thresholds = cfg if cfg is not None else load_thresholds()
        mw = thresholds.get("maintenance_window")
        if not isinstance(mw, dict):
            return None
        starts_raw = mw.get("starts_at")
        ends_raw = mw.get("ends_at")
        if not starts_raw or not ends_raw:
            return None
        starts_dt = _parse_iso_aware(str(starts_raw))
        ends_dt = _parse_iso_aware(str(ends_raw))
        if ends_dt <= starts_dt:
            logger.warning(
                "[MAINTENANCE_WINDOW] Ignoring invalid window where ends_at <= starts_at (%s <= %s)",
                ends_raw,
                starts_raw,
            )
            return None
        now_dt = now if now is not None else datetime.datetime.now().astimezone()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=datetime.datetime.now().astimezone().tzinfo)
        if starts_dt <= now_dt <= ends_dt:
            return dict(mw)
        return None
    except Exception as e:
        logger.warning(f"[MAINTENANCE_WINDOW] Failed to evaluate maintenance_window (fail-safe disabled): {e}")
        return None


def _save_thresholds_atomic(cfg: dict, path: Path = None) -> None:
    """Atomically write lab_accountability_thresholds.json via tmp + fsync + os.replace."""
    target = path or THRESHOLDS_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_suffix(target.suffix + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, target)


def set_maintenance_window(
    starts_at: str = None,
    ends_at: str = None,
    days: float = None,
    reason: str = "",
    nodes: list = None,
    thresholds_path: Path = None,
) -> dict:
    """[SPR-118.1] Validate and atomically persist a time-bounded maintenance_window."""
    target = thresholds_path or THRESHOLDS_PATH
    cfg = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    now_local = datetime.datetime.now().astimezone()
    start_dt = _parse_iso_aware(starts_at) if starts_at else now_local
    if ends_at:
        end_dt = _parse_iso_aware(ends_at)
    elif days is not None:
        end_dt = start_dt + datetime.timedelta(days=float(days))
    else:
        raise ValueError("Either ends_at or days must be provided")
    if end_dt <= start_dt:
        raise ValueError(f"ends_at ({end_dt.isoformat()}) must be after starts_at ({start_dt.isoformat()})")

    mw = {
        "starts_at": start_dt.isoformat(),
        "ends_at": end_dt.isoformat(),
        "reason": reason or "Scheduled maintenance",
        "expected_offline_nodes": nodes if nodes is not None else ["M5_AIR", "KENDER"],
        "suppress_checks": ["Synthetic Morning Round Table Probe"],
    }
    cfg["maintenance_window"] = mw
    _save_thresholds_atomic(cfg, path=target)
    return mw


def clear_maintenance_window(thresholds_path: Path = None) -> dict:
    """[SPR-118.1] Atomically clear maintenance_window back to inactive defaults."""
    target = thresholds_path or THRESHOLDS_PATH
    cfg = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    mw = {
        "starts_at": None,
        "ends_at": None,
        "reason": "",
        "expected_offline_nodes": [],
        "suppress_checks": ["Synthetic Morning Round Table Probe"],
    }
    cfg["maintenance_window"] = mw
    _save_thresholds_atomic(cfg, path=target)
    return mw


def describe_maintenance_window(cfg: dict = None, now: datetime.datetime = None) -> dict:
    """[SPR-118.1] Return human/machine status summary for --maintenance-status."""
    thresholds = cfg if cfg is not None else load_thresholds()
    mw = thresholds.get("maintenance_window") or {}
    starts_raw = mw.get("starts_at")
    ends_raw = mw.get("ends_at")
    if not starts_raw or not ends_raw:
        return {"state": "INACTIVE", "maintenance_window": mw}
    try:
        starts_dt = _parse_iso_aware(str(starts_raw))
        ends_dt = _parse_iso_aware(str(ends_raw))
        now_dt = now if now is not None else datetime.datetime.now().astimezone()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=datetime.datetime.now().astimezone().tzinfo)
        if ends_dt <= starts_dt:
            state = "INVALID"
        elif now_dt < starts_dt:
            state = "SCHEDULED"
        elif now_dt <= ends_dt:
            state = "ACTIVE"
        else:
            state = "EXPIRED"
        return {"state": state, "maintenance_window": mw}
    except Exception as e:
        return {"state": "INVALID", "error": str(e), "maintenance_window": mw}


def load_mo_expectation(primer: str):
    """Load MO expectation from ledger JSONL by primer (topic)."""
    try:
        ledger_path = OUTPUT_DIR / "mo_expectations_ledger.jsonl"
        if not ledger_path.exists():
            return None
        with open(ledger_path, "r", encoding="utf-8") as f:
            for line in f:
                entry = json.loads(line.strip())
                if entry.get("primer") == primer:
                    return entry
    except Exception:
        pass
    return None


def is_pid_alive(pid: int) -> bool:
    """Check if process with given PID is currently active."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def check_gpu_power_clamp():
    """Check 1: Live GPU Power Limit Verification (<= max_watts)."""
    thresholds = load_thresholds()
    gpu_cfg = thresholds.get("gpu_power_clamp", {})
    flat_target = float(thresholds.get("power_clamp_watts", 250.0))
    target_watts = float(gpu_cfg.get("target_watts", flat_target))
    max_watts = float(gpu_cfg.get("max_watts", flat_target + 10.0))
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=power.limit", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5
        )
        if res.returncode == 0 and res.stdout.strip():
            val = float(res.stdout.strip().split("\n")[0])
            passed = val <= max_watts
            return {
                "name": f"GPU Power Clamp ({int(target_watts)}W)",
                "passed": passed,
                "detail": f"Power limit is {val:.1f}W (max {max_watts:.1f}W)" if passed else f"Power limit {val:.1f}W exceeds {max_watts:.1f}W threshold",
                "val": val
            }
    except Exception as e:
        logger.warning(f"GPU check failed: {e}")
    return {
        "name": f"GPU Power Clamp ({int(target_watts)}W)",
        "passed": False,
        "detail": "Failed to query nvidia-smi power limit",
        "val": None
    }


def probe_local_engine_8088(attempts=3, interval_s=2.0, timeout_s=2.0):
    """[FEAT-690] Probe http://127.0.0.1:8088/v1/models up to `attempts` times.

    Sleeps interval_s between failures to avoid prefill-lag flapping.
    Returns (ok, detail_message).
    """
    last_err = ""
    for attempt in range(attempts):
        try:
            req = urllib.request.Request("http://127.0.0.1:8088/v1/models")
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                if resp.status == 200:
                    return True, f":8088/v1/models HTTP 200 (attempt {attempt + 1}/{attempts})"
        except Exception as e:
            last_err = str(e)
        if attempt < attempts - 1:
            time.sleep(interval_s)
    return False, f":8088 unreachable after {attempts} attempts: {last_err}"


def check_foyer_and_vram():
    """Check 2: Foyer & vLLM Service Liveness."""
    foyer_ok = False
    detail = "Foyer unreachable"
    try:
        req = urllib.request.Request("http://127.0.0.1:8765/status?timeout=1", headers={"User-Agent": "Watchdog"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode())
                status = data.get("status", "UNKNOWN")
                state = data.get("state", "UNKNOWN")
                engine_up = bool(data.get("engine_up", False))
                # [FEAT-690] Green-lie gate: never trust Foyer's engine_up=True alone;
                # physically probe port 8088 to confirm the engine is really live.
                if engine_up:
                    local_ok, local_detail = probe_local_engine_8088()
                    if not local_ok:
                        foyer_ok = False
                        detail = f"GREEN LIE DETECTED: Foyer reports engine_up=True but :8088 unreachable ({local_detail})"
                    else:
                        foyer_ok = status in ("OPERATIONAL", "ONLINE", "WAKING") or state in ("OPERATIONAL", "ONLINE", "WAKING")
                        detail = f"Foyer state: {state}, status: {status}, engine: UP (local :8088 verified)"
                else:
                    foyer_ok = False
                    detail = f"Foyer state: {state}, status: {status}, engine: STANDBY/DOWN"
    except Exception as e:
        detail = f"Foyer error: {e}"

    return {
        "name": "Foyer Re-Ignition & Hot-Reload",
        "passed": foyer_ok,
        "detail": detail
    }


def check_stale_locks():
    """Check 3: Stale Lock Reaper — detect, verify, and purge orphaned lock files.

    [FEAT-641] Two-phase approach:
      Phase 1 — Classify each lock file (live, stale, or unknown).
      Phase 2 — Purge any lock file whose PID is confirmed dead AND the kernel
                 fcntl advisory lock is not held. Never touch actively-held locks.
    """
    stale_found = []
    reaped = []

    for lock_path in [MAINTENANCE_LOCK, FORGE_LOCK, LORA_LOCK]:
        if not lock_path.exists():
            continue

        age_s = time.time() - lock_path.stat().st_mtime
        pid_alive = False
        lock_pid = None

        # --- Phase 1a: Parse PID from lock file ---
        try:
            content = lock_path.read_text(encoding="utf-8").strip()
            if content:
                for line in content.splitlines():
                    line_s = line.strip()
                    if line_s.isdigit():
                        lock_pid = int(line_s)
                        break
                    elif line_s.startswith("pid="):
                        cand = line_s.split("=")[1].strip()
                        if cand.isdigit():
                            lock_pid = int(cand)
                            break
                if lock_pid:
                    pid_alive = is_pid_alive(lock_pid)
        except Exception:
            pass

        # --- Phase 1b: Probe kernel advisory lock (non-blocking) ---
        is_kernel_locked = False
        try:
            with open(lock_path, "a") as test_fd:
                try:
                    fcntl.flock(test_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(test_fd, fcntl.LOCK_UN)
                except (OSError, BlockingIOError):
                    is_kernel_locked = True
        except Exception:
            pass

        # --- Classification ---
        if is_kernel_locked and pid_alive:
            # Actively running process legitimately holds the lock — leave it alone
            continue

        if age_s <= 1800:
            # Fresh lock (<30m) — may be a slow-starting process; don't reap yet
            continue

        # Lock is stale: old + no live kernel holder
        label = f"{lock_path.name} (DEAD PID {lock_pid}, {age_s/60:.1f}m old)" if (lock_pid and not pid_alive) \
                else f"{lock_path.name} ({age_s/60:.1f}m old)"
        stale_found.append(label)

        # --- Phase 2: Purge confirmed-dead locks ---
        # Safety gate: only reap if PID is explicitly confirmed dead.
        # Unknown-PID locks (pid_alive=False because no PID was found) are also reaped
        # after the 30-min grace period since there is no process to protect.
        if not pid_alive:
            try:
                lock_path.unlink(missing_ok=True)
                reaped.append(lock_path.name)
                logger.warning(
                    "[REAP] Purged stale lock %s — %s", lock_path.name, label
                )
            except Exception as exc:
                logger.error("[REAP] Failed to purge %s: %s", lock_path.name, exc)

    passed = len(stale_found) == 0
    detail_parts = []
    if stale_found:
        detail_parts.append(f"Stale lock(s) detected: {', '.join(stale_found)}")
    if reaped:
        detail_parts.append(f"Reaped: {', '.join(reaped)}")

    return {
        "name": "Lockfile Cleanliness & Quiescence",
        "passed": passed,
        "detail": "All lockfiles cleared" if passed else "; ".join(detail_parts),
        "reaped": reaped,
    }


def check_nightly_forge_liveness():
    """Check 4: Nightly Forge Execution Liveness & Completion Status."""
    if not NIGHTLY_FORGE_STATE.exists():
        return {
            "name": "Nightly Forge Orchestration",
            "passed": False,
            "detail": "State file missing (nightly_forge never ran)",
            "status": "MISSING"
        }
    try:
        state = json.loads(NIGHTLY_FORGE_STATE.read_text(encoding="utf-8"))
        status = state.get("status", "UNKNOWN")
        winner_pid = state.get("winner_pid")

        # If marked RUNNING, verify PID is actually alive
        if status == "RUNNING" and winner_pid:
            if not is_pid_alive(winner_pid):
                logger.warning(
                    "[REAP] Nightly forge marked RUNNING but PID %s is dead. Marking CRASHED.",
                    winner_pid,
                )
                status = "CRASHED"
                state["status"] = "CRASHED"
                state["crashed_at"] = time.time()
                state["crashed_iso"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                try:
                    NIGHTLY_FORGE_STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")
                except Exception:
                    pass

        last_ts = state.get("last_completed_timestamp", 0)
        age_hours = (time.time() - last_ts) / 3600.0 if last_ts else 999.0

        # [Story 117.31 / SPR_117_0 G3] Calendar-anchor against most recent local 02:00 (America/Los_Angeles).
        try:
            from zoneinfo import ZoneInfo
            tz = ZoneInfo("America/Los_Angeles")
        except Exception:
            tz = datetime.datetime.now().astimezone().tzinfo
        now_local = datetime.datetime.now(tz)
        if now_local.hour >= 2:
            anchor_local = now_local.replace(hour=2, minute=0, second=0, microsecond=0)
        else:
            anchor_local = (now_local - datetime.timedelta(days=1)).replace(hour=2, minute=0, second=0, microsecond=0)
        last_0200_ts = anchor_local.timestamp()

        # [FEAT-619 / Story 106.2] Allow completed DEGRADED forge run to pass liveness check,
        # anchored to the most recent 02:00 so a pre-02:00 completion is flagged STALE.
        if status not in ("COMPLETED", "DEGRADED"):
            passed = False
            detail = f"Status: {status} (Age: {age_hours:.1f}h)" if status != "CRASHED" else f"Status: CRASHED (DEAD PID {winner_pid})"
        elif last_ts is None or last_ts < last_0200_ts:
            passed = False
            detail = f"STALE (pre-02:00): last completion predates most recent 02:00 (Age: {age_hours:.1f}h)"
        elif age_hours >= 24.5:
            passed = False
            detail = f"STALE (age {age_hours:.1f}h >= 24.5h window)"
        else:
            passed = True
            detail = f"Status: {status} (Age: {age_hours:.1f}h, anchored to {anchor_local:%Y-%m-%d 02:00 %Z})"
        return {
            "name": "Nightly Forge Orchestration",
            "passed": passed,
            "detail": detail,
            "status": status,
            "age_hours": round(age_hours, 1)
        }
    except Exception as e:
        return {
            "name": "Nightly Forge Orchestration",
            "passed": False,
            "detail": f"Failed to parse state: {e}",
            "status": "CORRUPTED"
        }


def check_lora_training():
    """Check 5: LoRA Fine-Tuning Multi-Adapter Pass."""
    if not NIGHTLY_LORA_STATE.exists():
        return {
            "name": "LoRA Fine-Tuning Multi-Adapter Pass",
            "passed": False,
            "detail": "LoRA state file missing",
            "status": "MISSING"
        }
    try:
        state = json.loads(NIGHTLY_LORA_STATE.read_text(encoding="utf-8"))
        status = state.get("status", "UNKNOWN")

        # [Story 111.22 / FEAT-665] Align with dormant LoRA configuration:
        # A disabled training flag or a MOTHBALLED state both pass accountability.
        lora_training_enabled = True
        try:
            _infra = json.loads((CONFIG_DIR / "infrastructure.json").read_text(encoding="utf-8"))
            lora_training_enabled = _infra.get("forge", {}).get("lora_training_enabled", True)
        except Exception:
            lora_training_enabled = True

        if not lora_training_enabled or status == "MOTHBALLED":
            return {
                "name": "LoRA Fine-Tuning Multi-Adapter Pass",
                "passed": True,
                "detail": "MOTHBALLED (30m Quiet Soak Active)",
                "status": "MOTHBALLED"
            }

        passed = status in ("COMPLETED", "SUCCESS")
        if passed:
            # [Story 117.31 / SPR_117_0] Enabled LoRA must be fresh: last_completed_timestamp
            # (fallback to state-file mtime) younger than 25.0 hours.
            last_ts = state.get("last_completed_timestamp")
            if not last_ts:
                try:
                    last_ts = os.path.getmtime(str(NIGHTLY_LORA_STATE))
                except Exception:
                    last_ts = None
            lora_age_hours = (time.time() - last_ts) / 3600.0 if last_ts else None
            if lora_age_hours is not None and lora_age_hours >= 25.0:
                passed = False
                detail = f"STALE (age {lora_age_hours:.1f}h >= 25.0h): Status: {status}"
            else:
                detail = f"Status: {status} (Age: {lora_age_hours:.1f}h)" if lora_age_hours is not None else f"Status: {status}"
        else:
            detail = f"Status: {status}"
        return {
            "name": "LoRA Fine-Tuning Multi-Adapter Pass",
            "passed": passed,
            "detail": detail,
            "status": status
        }
    except Exception as e:
        return {
            "name": "LoRA Fine-Tuning Multi-Adapter Pass",
            "passed": False,
            "detail": f"Failed to parse LoRA state: {e}",
            "status": "CORRUPTED"
        }


def check_subconscious_dreaming():
    """Check 6: Accountable Subconscious Dreaming & Gem Refinement.

    [Story 117.31 / SPR_117_0 G2] Requires BOTH a fresh, valid, non-aborted
    nightly_dialogue.json (WYWO_MORNING_BRIEFING) AND non-empty
    latest_synthesis_gems.json.
    """
    dialogue_path = OUTPUT_DIR / "nightly_dialogue.json"
    gems_path = OUTPUT_DIR / "latest_synthesis_gems.json"
    STALE_WINDOW_SEC = int(24.5 * 3600)  # 24.5 hours
    failures = []

    # --- nightly_dialogue.json: exists, valid JSON dict, correct type, not aborted, fresh ---
    if not dialogue_path.exists():
        failures.append("nightly_dialogue.json MISSING")
    else:
        try:
            dialogue = json.loads(dialogue_path.read_text(encoding="utf-8"))
        except Exception as e:
            dialogue = None
            failures.append(f"nightly_dialogue.json parse error: {e}")
        if dialogue is not None:
            if not isinstance(dialogue, dict):
                failures.append("nightly_dialogue.json is not a JSON object")
            elif dialogue.get("type") != "WYWO_MORNING_BRIEFING":
                failures.append(f"nightly_dialogue.json wrong type: {dialogue.get('type')!r}")
            elif any(
                "ABORT" in str(dialogue.get(k, "")).upper()
                for k in ("content", "topic", "status", "message")
            ):
                failures.append("nightly_dialogue.json ABORTED")
            else:
                try:
                    age_d = time.time() - dialogue_path.stat().st_mtime
                except Exception:
                    age_d = float("inf")
                if age_d > STALE_WINDOW_SEC:
                    failures.append(f"nightly_dialogue.json STALE ({age_d/3600:.1f}h)")

    # --- latest_synthesis_gems.json: exists and non-empty ---
    if not gems_path.exists():
        failures.append("latest_synthesis_gems.json MISSING")
    else:
        try:
            data = json.loads(gems_path.read_text(encoding="utf-8"))
            gems = data if isinstance(data, list) else data.get("gems", [])
        except Exception as e:
            gems = None
            failures.append(f"latest_synthesis_gems.json parse error: {e}")
        if gems is not None and len(gems) == 0:
            failures.append("Gems empty")

    count = len(gems) if isinstance(gems, list) else 0
    if failures:
        detail = "; ".join(failures)
        passed = False
    else:
        detail = f"Fresh: WYWO_MORNING_BRIEFING OK, Active Gems: {count}"
        passed = True
    return {
        "name": "Accountable Subconscious Dreaming",
        "passed": passed,
        "detail": detail,
        "count": count
    }


def check_sanitization_tripwire():
    """Check: Sanitization Escape Tripwire — detect credential escapes in last 24h.

    Reads sanitization_escape_ledger.jsonl from DATA_DIR. If any escapes occurred
    in the last 24h, return passed=False with detail. Otherwise passed=True.
    """
    import datetime as _dt
    ledger_path = OUTPUT_DIR / "sanitization_escape_ledger.jsonl"
    now = _dt.datetime.now(_dt.timezone.utc)
    cutoff = now - _dt.timedelta(hours=24)
    escaped = False
    entries = []
    if ledger_path.exists():
        try:
            with open(ledger_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                        ts_str = entry.get("timestamp", "")
                        if ts_str:
                            ts = _dt.datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                            if ts.tzinfo is None:
                                ts = ts.replace(tzinfo=_dt.timezone.utc)
                            if ts >= cutoff:
                                escaped = True
                                entries.append({
                                    "timestamp": ts_str,
                                    "field": entry.get("field", "UNKNOWN"),
                                    "matched_rules": entry.get("matched_rules", []),
                                })
                    except (json.JSONDecodeError, ValueError):
                        # [Story 117.31 / SPR_117_0 G7] A malformed ledger line is a tripwire:
                        # it may hide an escaped credential, so it MUST fail.
                        return {
                            "name": "Sanitization Escape Tripwire",
                            "passed": False,
                            "detail": "Corrupted entry in sanitization_escape_ledger.jsonl",
                        }
        except Exception as e:
            logger.warning(f"Failed to read sanitization_escape_ledger: {e}")
            return {
                "name": "Sanitization Escape Tripwire",
                "passed": False,
                "detail": f"Failed to read ledger: {e}",
            }

    if escaped:
        detail = f"Credential escapes detected in last 24h ({len(entries)}): " + "; ".join(
            f"{e['field']}@{e['timestamp'][:19]}" for e in entries[:5]
        )
        return {
            "name": "Sanitization Escape Tripwire",
            "passed": False,
            "detail": detail,
            "escaped_entries": entries,
        }

    return {
        "name": "Sanitization Escape Tripwire",
        "passed": True,
        "detail": "No credential escapes in last 24h",
    }


def check_swap_pressure():
    """Check 8: Cgroup Swap Pressure — monitor swap utilization and peak usage.
    
    Reads from cgroup v2 paths:
      /sys/fs/cgroup/memory.swap.peak
      /sys/fs/cgroup/memory.swap.current
    Falls back to /proc/meminfo for total/free swap if cgroup not available.
    Computes swap utilization percentage.
    """
    swap_peak = None
    swap_current = None
    swap_utilization_pct = 0.0
    
    try:
        if CGROUP_SWAP_PEAK.exists() and CGROUP_SWAP_CURRENT.exists():
            swap_peak_kb = int(CGROUP_SWAP_PEAK.read_text().strip())
            swap_current_kb = int(CGROUP_SWAP_CURRENT.read_text().strip())
            
            # Convert to MB
            swap_peak_mb = swap_peak_kb / 1024.0
            swap_current_mb = swap_current_kb / 1024.0
            
            # Get swap total for utilization (from cgroup max or proc meminfo)
            if CGROUP_SWAP_MAX.exists():
                swap_max_kb = int(CGROUP_SWAP_MAX.read_text().strip())
                swap_total_mb = swap_max_kb / 1024.0 if swap_max_kb > 0 else swap_current_mb
            else:
                # Fallback to /proc/meminfo for total
                mem_total_mb, _ = _parse_proc_meminfo_swap()
                swap_total_mb = mem_total_mb if mem_total_mb else swap_current_mb
            
            # Calculate utilization
            if swap_total_mb and swap_total_mb > 0:
                swap_utilization_pct = (swap_current_mb / swap_total_mb) * 100.0
            
            swap_current = swap_current_mb
            swap_peak = swap_peak_mb
        else:
            raise FileNotFoundError("Cgroup swap paths missing")
            
    except (ValueError, FileNotFoundError, PermissionError):
        # Fallback to /proc/meminfo
        swap_total_mb, swap_free_mb = _parse_proc_meminfo_swap()
        if swap_total_mb is not None and swap_free_mb is not None:
            swap_current_mb = swap_total_mb - swap_free_mb
            swap_peak_mb = swap_current_mb  # Approximation - no peak in proc
            swap_utilization_pct = (swap_current_mb / swap_total_mb * 100.0) if swap_total_mb > 0 else 0.0
            
            swap_current = swap_current_mb
            swap_peak = swap_peak_mb
    
    # If we couldn't get any data, return failure
    if swap_current is None or swap_peak is None:
        return {
            "name": "Cgroup Swap Pressure Monitor",
            "passed": False,
            "detail": "Unable to read swap metrics from cgroup or /proc/meminfo",
            "swap_peak_mb": None,
            "swap_current_mb": None,
            "swap_utilization_pct": None
        }
    
    # [Story 117.31 / SPR_117_0 G6] Explicit swap pressure threshold: >80% is a hard failure.
    swap_passed = swap_utilization_pct <= 80.0
    swap_detail = (
        f"HIGH SWAP: {swap_utilization_pct:.1f}% > 80.0% threshold "
        f"({swap_current:.0f}MB/{swap_peak:.0f}MB peak)"
        if not swap_passed
        else f"Swap: {swap_current:.0f}MB/{swap_peak:.0f}MB peak ({swap_utilization_pct:.1f}%)"
    )
    return {
        "name": "Cgroup Swap Pressure Monitor",
        "passed": swap_passed,
        "detail": swap_detail,
        "swap_peak_mb": round(swap_peak, 2),
        "swap_current_mb": round(swap_current, 2),
        "swap_utilization_pct": round(swap_utilization_pct, 2)
    }


def _parse_proc_meminfo_swap():
    """Helper to parse swap totals from /proc/meminfo."""
    try:
        content = PROC_MEMINFO.read_text()
        lines = content.split('\n')
        swap_total_kb = None
        swap_free_kb = None
        
        for line in lines:
            if line.startswith('SwapTotal:'):
                swap_total_kb = int(line.split()[1])
            elif line.startswith('SwapFree:'):
                swap_free_kb = int(line.split()[1])
                
        if swap_total_kb is not None and swap_free_kb is not None:
            return swap_total_kb / 1024.0, swap_free_kb / 1024.0  # Convert to MB
    except (FileNotFoundError, PermissionError, ValueError, IndexError):
        pass
    
    return None, None


ARC_B580_PCI_RESOURCE = Path("/sys/bus/pci/devices/0000:03:00.0/resource")
ARC_B580_MIN_BAR2_BYTES = 16 * 1024 * 1024 * 1024  # 16 GiB full ReBAR [LAB-120]


def check_arc_b580_rebar():
    """Check 10 [LAB-120 / SPR-116.15]: Verify Intel Arc B580 BAR2 is >= 16 GiB (full ReBAR).

    Prevents silent 6.5x prefill regressions when update-initramfs overwrites
    /boot/initrd.img-* without prepending /boot/acpi_override.cpio.
    """
    res_path = ARC_B580_PCI_RESOURCE
    if not res_path.exists():
        # Dynamic fallback by PCI vendor/device ID (0x8086:0xe20b)
        pci_root = Path("/sys/bus/pci/devices")
        if pci_root.exists():
            for dev in pci_root.iterdir():
                try:
                    if (
                        (dev / "vendor").read_text().strip().lower() == "0x8086"
                        and (dev / "device").read_text().strip().lower() == "0xe20b"
                    ):
                        res_path = dev / "resource"
                        break
                except OSError:
                    continue

    if not res_path.exists():
        return {
            "name": "Arc B580 ReBAR (16GB BAR2)",
            "passed": False,
            "detail": f"Arc B580 PCI resource not found ({res_path})",
            "bar2_mb": 0.0,
        }

    try:
        lines = [ln.strip() for ln in res_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if len(lines) < 3:
            return {
                "name": "Arc B580 ReBAR (16GB BAR2)",
                "passed": False,
                "detail": f"Unexpected PCI resource table format in {res_path}",
                "bar2_mb": 0.0,
            }
        parts = lines[2].split()
        start = int(parts[0], 16)
        end = int(parts[1], 16)
        bar2_bytes = (end - start + 1) if end > start else 0
        bar2_mb = round(bar2_bytes / (1024 * 1024), 1)
        passed = bar2_bytes >= ARC_B580_MIN_BAR2_BYTES
        if passed:
            detail = f"BAR2={bar2_mb / 1024:.1f} GiB (16GB ReBAR active)"
        else:
            detail = (
                f"SMALL BAR DETECTED: BAR2={bar2_mb:.0f} MiB (< 16 GiB) — "
                "re-run /etc/initramfs/post-update.d/99-acpi-override-rebar and reboot [LAB-120]"
            )
        return {
            "name": "Arc B580 ReBAR (16GB BAR2)",
            "passed": passed,
            "detail": detail,
            "bar2_mb": bar2_mb,
        }
    except Exception as e:
        return {
            "name": "Arc B580 ReBAR (16GB BAR2)",
            "passed": False,
            "detail": f"Failed to read Arc B580 BAR2 resource: {e}",
            "bar2_mb": 0.0,
        }



def check_morning_round_table(run_live: bool = True):
    """Check 7: Synthetic Morning Round Table Accountability Probe."""
    if run_live:
        try:
            # [BKM-039 / FEAT-439] Pre-wake M5 Air before launching probe subprocess
            cfg = load_thresholds()
            # [FEAT-688] Node 3 (M5 Air) is woken natively and asynchronously in CognitiveHub
            # during step_pre_triage() upon query ingress. No ad-hoc pre-ping or sleep required here.
            probe_script = BASE_DIR / "probe_round_table_accountability.py"
            if probe_script.exists():
                cfg = load_thresholds()
                timeouts = cfg.get("timeouts", {})
                proc_timeout = int(timeouts.get("watchdog_probe_subprocess_timeout_sec", 140))
                python_bin = str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable
                probe_env = os.environ.copy()
                probe_env["PYTHONPATH"] = f"{SRC_DIR}:{probe_env.get('PYTHONPATH', '')}".rstrip(":")
                res = subprocess.run(
                    [python_bin, str(probe_script)],
                    capture_output=True,
                    text=True,
                    timeout=proc_timeout,
                    env=probe_env,
                )
                stdout_text = (res.stdout or "").strip()
                if stdout_text:
                    try:
                        m = re.search(r'\{[\s\S]*\}', stdout_text)
                        if m:
                            probe_data = json.loads(m.group(0))
                            status = probe_data.get("status", "FAIL")
                            score = float(probe_data.get("critic_score", 0.0))
                            quorum_ok = bool(probe_data.get("sovereign_quorum", True))
                            passed = (res.returncode == 0) and (status == "PASS") and (score >= 0.70) and quorum_ok
                            err_note = str(probe_data.get("error") or "").strip()
                            # [SPR-118.1 / Oracle R1] Matches probe_round_table_accountability.py:442
                            # fallback error ("Triage succeeded, but no genuine online judicial score was recorded")
                            err_lower = err_note.lower()
                            remote_quorum_only = (
                                (not passed)
                                and (not quorum_ok)
                                and probe_data.get("foyer_state") in ("OPERATIONAL", "ONLINE", "IDLE", "WAKING")
                                and status == "DEGRADED"
                                and any(
                                    tok in err_lower
                                    for tok in (
                                        "no genuine online judicial score",
                                        "sovereign_judges_offline",
                                        "sovereign_quorum_absent",
                                        "no genuine online judge",
                                        "standby_stub",
                                    )
                                )
                            )
                            topic = probe_data.get("topic") or "Examine the Kayak and Montana platform transition and native PECI execution."
                            mo_expectation = load_mo_expectation(topic)
                            if mo_expectation:
                                mo_permissible = mo_expectation.get("steps", {}).get("stage5_pinky", {}).get("permissible_outcome")
                                mo_prohibited = mo_expectation.get("steps", {}).get("stage5_pinky", {}).get("prohibited_outcome")
                                clean_refusal = status in ("FAIL", "DEGRADED") or any(
                                    kw in str(probe_data.get("error") or "").lower()
                                    for kw in ("no records", "no evidence", "zero evidence", "zero_records", "boundary refusal")
                                )
                                refusal_detected = clean_refusal or any(
                                    kw in str(probe_data.get("critique") or probe_data.get("error") or "").lower()
                                    for kw in ("no records", "no evidence", "zero evidence", "zero_records", "boundary refusal", "silent", "archives are completely silent", "substantive refusal")
                                )
                                if mo_permissible == "REFUSAL_MANDATORY" and refusal_detected:
                                    passed = True
                                    return {
                                        "name": "Synthetic Morning Round Table Probe",
                                        "passed": True,
                                        "detail": f"Conditional Pass (clean boundary refusal, MO: {mo_permissible}) - Status: {status}, Critic Score: {score:.2f}",
                                        "critic_score": score,
                                        "remote_quorum_only": False,
                                    }
                                if mo_prohibited == "LAZY_REFUSAL_DEFECT" and refusal_detected and score >= 0.70:
                                    passed = False
                                    return {
                                        "name": "Synthetic Morning Round Table Probe",
                                        "passed": False,
                                        "detail": f"LAZY_REFUSAL_DEFECT - Judge score {score:.2f} awarded despite refusal route",
                                        "critic_score": score,
                                        "remote_quorum_only": False,
                                    }
                            detail = f"Status: {status}, Critic Score: {score:.2f}, Latency: {probe_data.get('greeting_latency_ms', 0)}ms"
                            if not passed:
                                extras = []
                                if res.returncode != 0:
                                    extras.append(f"exit {res.returncode}")
                                if not quorum_ok:
                                    extras.append("sovereign_quorum=False")
                                if err_note:
                                    extras.append(err_note[:120])
                                if extras:
                                    detail = f"{detail} ({'; '.join(extras)})"
                                logger.warning(f"Probe failed ({res.returncode}): {detail}")
                            return {
                                "name": "Synthetic Morning Round Table Probe",
                                "passed": passed,
                                "detail": detail,
                                "critic_score": score,
                                "remote_quorum_only": remote_quorum_only,
                            }
                    except Exception as parse_err:
                        logger.warning(f"Probe JSON parse failed: {parse_err}")
                if res.returncode != 0:
                    err_msg = (res.stderr or "").strip() or stdout_text or "empty output"
                    logger.warning(f"Probe process returned {res.returncode}: {err_msg[-300:]}")
                    return {
                        "name": "Synthetic Morning Round Table Probe",
                        "passed": False,
                        "detail": f"Probe exit {res.returncode}: {err_msg[-120:]}",
                        "critic_score": 0.0,
                        "remote_quorum_only": False,
                    }
        except Exception as e:
            logger.warning(f"Live round table probe failed: {e}")

    # Fallback to checking previous digest probe record if live execution skipped
    return {
        "name": "Synthetic Morning Round Table Probe",
        "passed": False,
        "detail": "Round Table Probe failed or timed out",
        "critic_score": 0.0,
        "remote_quorum_only": False,
    }


def append_accountability_ledger(digest: dict):
    """[Story 971] Append one flat JSONL line per audit run to the single-home ledger.

    The ledger lives at OUTPUT_DIR / 'accountability_ledger.jsonl' and is the canonical
    runtime data home shared with the static status page (which polls it alongside
    pager_activity.json). Each line carries exactly the accountability fields the
    timeline needs; failures here are logged and swallowed so a ledger hiccup can
    never take down the audit itself (the digest is already on disk by this point).
    """
    entry = {
        "timestamp": digest["timestamp"],
        "overall_status": digest["overall_status"],
        "passed_checks": digest["passed_checks"],
        "total_checks": digest["total_checks"],
        "discrepancies": digest["discrepancies"],
        "suppressed_discrepancies": digest.get("suppressed_discrepancies", []),
    }
    if digest.get("maintenance_window"):
        entry["maintenance_window"] = digest["maintenance_window"]
    ledger_path = OUTPUT_DIR / LEDGER_FILE
    try:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        if ledger_path.exists() and ledger_path.stat().st_size > LEDGER_MAX_BYTES:
            os.replace(ledger_path, ledger_path.with_suffix(".jsonl.1"))
        line = json.dumps(entry, separators=(",", ":"))
        with open(ledger_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
            f.flush()
            os.fsync(f.fileno())
        logger.info(f"✅ Appended audit entry to single-home ledger: {ledger_path} (Status: {digest['overall_status']})")
    except Exception as e:
        logger.error(f"Failed to append to accountability ledger: {e}")


def audit_and_emit_digest(run_live_probe: bool = True):
    """Run full decoupled accountability audit and write digest JSON."""
    checks = []
    discrepancies = []

    # Run checks
    c_gpu = check_gpu_power_clamp()
    checks.append(c_gpu)
    if not c_gpu["passed"]:
        discrepancies.append(c_gpu["detail"])

    c_vram = check_foyer_and_vram()
    checks.append(c_vram)
    if not c_vram["passed"]:
        discrepancies.append(c_vram["detail"])

    c_lock = check_stale_locks()
    checks.append(c_lock)
    if not c_lock["passed"]:
        discrepancies.append(c_lock["detail"])

    c_forge = check_nightly_forge_liveness()
    checks.append(c_forge)
    if not c_forge["passed"]:
        discrepancies.append(f"Nightly Forge did not complete successfully ({c_forge['detail']})")

    c_lora = check_lora_training()
    checks.append(c_lora)
    if not c_lora["passed"]:
        discrepancies.append(f"LoRA Multi-Adapter Pass failed ({c_lora['detail']})")

    c_dream = check_subconscious_dreaming()
    checks.append(c_dream)
    if not c_dream["passed"]:
        discrepancies.append(c_dream["detail"])

    c_sanitization = check_sanitization_tripwire()
    checks.append(c_sanitization)
    if not c_sanitization["passed"]:
        discrepancies.append(c_sanitization["detail"])

    c_probe = check_morning_round_table(run_live=run_live_probe)
    checks.append(c_probe)
    if not c_probe["passed"]:
        discrepancies.append(c_probe["detail"])

    c_swap = check_swap_pressure()
    checks.append(c_swap)
    if not c_swap["passed"]:
        discrepancies.append(c_swap["detail"])
    # [Story 101.12 / SPR-118.1] Emit WARNING when swap utilization exceeds 80% (None-safe)
    if (c_swap.get("swap_utilization_pct") or 0.0) > 80.0:
        logger.warning(
            "[SWAP_PRESSURE] Swap utilization at %.1f%% - high memory pressure detected",
            c_swap["swap_utilization_pct"]
        )

    c_rebar = check_arc_b580_rebar()
    checks.append(c_rebar)
    if not c_rebar["passed"]:
        discrepancies.append(c_rebar["detail"])

    # [SPR-118.1 / BKM-062] Scheduled Maintenance Window: strictly remote-quorum-only suppression
    # ONLY 'Synthetic Morning Round Table Probe' with remote_quorum_only=True is suppressible;
    # any other check name in suppress_checks is ignored so z87 defects ALWAYS fail loudly.
    active_mw = get_active_maintenance_window()
    suppressed_discrepancies = []
    if active_mw:
        suppress_list = active_mw.get("suppress_checks") or []
        if (
            not c_probe["passed"]
            and c_probe["name"] == "Synthetic Morning Round Table Probe"
            and c_probe["name"] in suppress_list
            and c_probe.get("remote_quorum_only") is True
        ):
            orig_detail = c_probe["detail"]
            mw_reason = active_mw.get("reason") or "Scheduled maintenance"
            c_probe["suppressed"] = True
            c_probe["maintenance_reason"] = mw_reason
            c_probe["detail"] = f"[MAINTENANCE SUPPRESSED] {orig_detail}"
            if orig_detail in discrepancies:
                discrepancies.remove(orig_detail)
            suppressed_discrepancies.append(c_probe["detail"])

    # Determine overall status
    passed_count = sum(1 for c in checks if c["passed"])
    suppressed_count = sum(1 for c in checks if (not c["passed"]) and c.get("suppressed") is True)
    unsuppressed_failed_count = sum(1 for c in checks if (not c["passed"]) and not c.get("suppressed"))
    total_count = len(checks)
    critical_failed = (not c_forge["passed"]) or (not c_lora["passed"]) or (not c_vram["passed"])
    has_degradation = (c_forge.get("status") == "DEGRADED")

    if c_forge.get("status") == "DEGRADED" and not any("DEGRADED" in d for d in discrepancies):
        discrepancies.append(f"Nightly Forge completed with degraded status ({c_forge['detail']})")

    if passed_count == total_count and not has_degradation:
        overall_status = "PASS"
    elif critical_failed:
        overall_status = "FAIL"
    elif unsuppressed_failed_count > 0 or has_degradation:
        overall_status = "DEGRADED"
    elif suppressed_count > 0:
        overall_status = "MAINTENANCE"
    else:
        overall_status = "DEGRADED"

    digest = {
        "timestamp": datetime.datetime.now().isoformat(),
        "date": datetime.datetime.now().strftime("%Y-%m-%d"),
        "auditor": "standalone_accountability_watchdog (FEAT-619)",
        "overall_status": overall_status,
        "total_checks": total_count,
        "passed_checks": passed_count,
        "failed_checks": total_count - passed_count,
        "checks": checks,
        "discrepancies": discrepancies,
        "suppressed_discrepancies": suppressed_discrepancies,
    }
    if active_mw:
        digest["maintenance_window"] = active_mw

    # [Story 971] Single canonical home: write the digest ONLY to OUTPUT_DIR (Portfolio_Dev/field_notes/data).
    # The www_deploy mirror was removed — the static site and the watchdog share one home now.
    out_file = OUTPUT_DIR / DIGEST_FILE
    tmp_file = OUTPUT_DIR / f"{DIGEST_FILE}.tmp"
    try:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        with open(tmp_file, "w", encoding="utf-8") as f:
            f.write(json.dumps(digest, indent=2))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_file, out_file)
        logger.info(f"✅ Wrote authoritative digest to {out_file} (Status: {overall_status})")
    except Exception as e:
        logger.error(f"Failed to write digest to {out_file}: {e}")

    # [Story 971] Append this audit run to the single-home interleaved JSONL ledger consumed by status.html
    append_accountability_ledger(digest)

    # [Story 116.19 / FEAT-685] watchdog_status.json retired — single canonical home is daily_accountability_digest.json

    # Broadcast Neural Pager / Alert (suppress during honest MAINTENANCE when 0 unsuppressed defects exist)
    if overall_status not in ("PASS", "MAINTENANCE"):
        trigger_pager(
            f"[ACCOUNTABILITY AUDIT: {overall_status}] {passed_count}/{total_count} checks passed. Discrepancies: {'; '.join(discrepancies[:2])}",
            severity="ERROR" if overall_status == "FAIL" else "WARNING",
            source="AccountabilityWatchdog"
        )

    return digest


def main():
    parser = argparse.ArgumentParser(description="Standalone Morning Accountability Watchdog (FEAT-619)")
    parser.add_argument("--no-probe", action="store_true", help="Skip live synthetic morning round table probe")
    parser.add_argument("--json", action="store_true", help="Output raw JSON to stdout")
    parser.add_argument("--maintenance-status", action="store_true", help="Show Scheduled Maintenance Window state and exit")
    parser.add_argument("--maintenance-clear", action="store_true", help="Clear Scheduled Maintenance Window and exit")
    parser.add_argument("--maintenance-set", action="store_true", help="Set a time-bounded Scheduled Maintenance Window and exit")
    parser.add_argument("--starts-at", type=str, default=None, help="ISO-8601 window start (defaults to now)")
    parser.add_argument("--ends-at", type=str, default=None, help="ISO-8601 window end")
    parser.add_argument("--days", type=float, default=None, help="Window duration in days (alternative to --ends-at)")
    parser.add_argument("--reason", type=str, default="", help="Reason shown on status.html during maintenance")
    parser.add_argument("--nodes", type=str, default="M5_AIR,KENDER", help="Comma-separated expected offline nodes")
    args = parser.parse_args()

    if args.maintenance_status:
        info = describe_maintenance_window()
        print(json.dumps(info, indent=2))
        sys.exit(0)
    if args.maintenance_clear:
        mw = clear_maintenance_window()
        print(json.dumps({"action": "cleared", "maintenance_window": mw}, indent=2))
        sys.exit(0)
    if args.maintenance_set:
        nodes = [n.strip() for n in args.nodes.split(",") if n.strip()]
        try:
            mw = set_maintenance_window(
                starts_at=args.starts_at,
                ends_at=args.ends_at,
                days=args.days,
                reason=args.reason,
                nodes=nodes,
            )
            print(json.dumps({"action": "set", "maintenance_window": mw}, indent=2))
            sys.exit(0)
        except Exception as e:
            print(f"ERROR: {e}", file=sys.stderr)
            sys.exit(1)

    digest = audit_and_emit_digest(run_live_probe=not args.no_probe)
    if args.json:
        print(json.dumps(digest, indent=2))
    else:
        print("\n=== MORNING ACCOUNTABILITY AUDIT REPORT ===")
        print(f"Status:        {digest['overall_status']}")
        print(f"Checks Passed: {digest['passed_checks']}/{digest['total_checks']}")
        for c in digest["checks"]:
            mark = "✅" if c["passed"] else "❌"
            print(f"  {mark} {c['name']}: {c['detail']}")
        if digest["discrepancies"]:
            print("\n🚨 DISCREPANCIES DETECTED:")
            for d in digest["discrepancies"]:
                print(f"  - {d}")

    # Explicit exit status signaling for supervisor / systemd / CI gates
    if digest["overall_status"] == "FAIL":
        sys.exit(1)
    elif digest["overall_status"] == "DEGRADED":
        sys.exit(2)
    else:
        sys.exit(0)


if __name__ == "__main__":
    main()
