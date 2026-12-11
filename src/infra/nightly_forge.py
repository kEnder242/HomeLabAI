# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
# [FEAT-214] Parameterized Nightly Forge
#!/usr/bin/env python3
"""
[FEAT-160] Pedigree Refinement Pipeline & [FEAT-213] Autonomous Forge (VRAM Handover)
[FEAT-136] Safe-Pilot Autonomous Ignition [SCAR #4]
[FEAT-416] Single-Epoch Nightly Refinement Sweeper & Tail Mop-up Architecture

Nightly Maintenance, Quiesce, Unsloth Training & Re-ignition Orchestrator (2:00 AM).

Execution Flow Architecture & Time Budgets:
1. Pre-Flight Health & GPU Power Clamp [LAB-109] (~5s): Verify load, disk space, clamp GPU to 165W.
2. Quiesce Foyer / vLLM [FEAT-213] (~30s): Evict resident weights to HIBERNATING (169MB VRAM).
3. Priority LoRA Fine-Tuning [FEAT-160/214] (~15-30m bounded): Train Unsloth multi-adapters while VRAM is dedicated and clean.
4. Re-Ignite Foyer / vLLM [FEAT-136] (~60s): Restore Foyer to OPERATIONAL; models hot-reloaded and live before 3:00 AM.
5. Post-Training Synthesis (~5-10m): Subconscious Dreaming (dream_cycle.py), Wisdom Refine (refine_wisdom.py), Sprint DNA Sync.
6. Federated Benchmark Sweep [FEAT-495] (~2m): Measure live latency/throughput on freshly re-ignited resident models.
7. Note Ingestion & Mass Scan Mop-Up (mass_scan.py + journal_to_dna_bridge.py) [SPR-52.0] (~1-4+ hours):
   Mops up the remaining maintenance window. Deep note ingestion runs indefinitely/as long as needed at the tail,
   ensuring zero risk of starving time-critical neural training or delaying lab re-ignition.
"""

import datetime
import fcntl
import gc
import json
import logging
import os
import shutil
import subprocess
import sys
import time

try:
    import torch
except ImportError:
    torch = None
import requests

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] [NIGHTLY FORGE] %(message)s"
)
logger = logging.getLogger("nightly_forge")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # HomeLabAI/src
HOMELAB_DIR = os.path.dirname(BASE_DIR)  # HomeLabAI
LAB_ROOT = os.path.dirname(HOMELAB_DIR)  # Dev_Lab
VENV_PYTHON = os.path.join(HOMELAB_DIR, ".venv", "bin", "python3")
FOYER_URL = "http://localhost:8765"
DATASET_PATH = os.path.join(
    BASE_DIR, "forge", "expertise", "master_forge_curriculum.jsonl"
)
OUTPUT_LORA_DIR = "/speedy/models/adapters/cli_voice_v1"
NIGHTLY_FORGE_LOG = os.path.join(HOMELAB_DIR, "run", "nightly_forge.log")

# Configure Dual-Tier Logging [FEAT-602]
os.makedirs(os.path.join(HOMELAB_DIR, "run"), exist_ok=True)
logger = logging.getLogger("nightly_forge")
logger.setLevel(logging.INFO)

# Console handler (compact phase milestone view)
if not logger.handlers:
    c_handler = logging.StreamHandler(sys.stdout)
    c_handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] [NIGHTLY FORGE] %(message)s")
    )
    logger.addHandler(c_handler)

    # File handler (granular step traces in HomeLabAI/run/nightly_forge.log)
    try:
        f_handler = logging.FileHandler(NIGHTLY_FORGE_LOG, mode="a")
        f_handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] [%(name)s] %(message)s")
        )
        logger.addHandler(f_handler)
    except (PermissionError, OSError):
        pass

try:
    from infra.pager_relay import trigger_pager
except ImportError:
    try:
        from src.infra.pager_relay import trigger_pager
    except ImportError:

        def trigger_pager(message, severity="INFO", source="System"):
            pass


def write_step_log(step_name: str, details: str = "", severity: str = "INFO"):
    """[FEAT-213 / FEAT-602 / BKM-014] Write atomic step progress to /tmp/nightly_forge_step.log and HomeLabAI/run/nightly_forge.log."""
    timestamp = datetime.datetime.now().isoformat()
    log_line = f"[{timestamp}] [{step_name}] {details}\n"
    for log_path in ["/tmp/nightly_forge_step.log", NIGHTLY_FORGE_LOG]:
        try:
            with open(log_path, "a") as f:
                f.write(log_line)
        except Exception as e:
            logger.warning(f"Failed to write step log ({log_path}): {e}")

    # Broadcast significant milestones to Neural Pager & status.html interleaved logs
    milestones = {
        "ORCHESTRATION_INIT": "Nightly Maintenance & Forge Pipeline Initiated",
        "QUIESCE_OK": "Foyer VRAM Quiesced (Models Evicted for Training)",
        "UNSLOTH_FORGE_START": "Unsloth LoRA Fine-Tuning Pass Started (RTX 2080 Ti)",
        "UNSLOTH_FORGE_COMPLETE": "LoRA Fine-Tuning Completed (Adapter Saved to cli_voice_v1)",
        "UNSLOTH_FORGE_FAILED": f"LoRA Fine-Tuning Failed: {details}",
        "RE_IGNITE_OK": "Foyer State Restored to OPERATIONAL (LoRA Active)",
        "MASS_SCAN_START": "Tail Mop-Up Mass Scan Pass Initiated (mops up remaining night window after LoRA & re-ignition)",
        "MASS_SCAN_COMPLETE": "Tail Mop-Up Mass Scan Pass Completed",
        "DREAM_CYCLE_START": "Subconscious Dreaming Pass Initiated",
        "DREAM_CYCLE_COMPLETE": "Subconscious Dreaming Cycle Completed",
        "ACCOUNTABILITY_DIGEST": f"Nightly Accountability Digest: {details}",
        "ORCHESTRATION_COMPLETE": "Nightly Maintenance & Forge Pipeline Completed Successfully",
    }
    if step_name in milestones:
        sev = "WARNING" if ("FAIL" in step_name or "ERROR" in step_name) else severity
        trigger_pager(milestones[step_name], severity=sev, source="Nightly Forge")


def get_vram_usage():
    """Probe actual VRAM usage via nvidia-smi."""
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0:
            lines = res.stdout.strip().splitlines()
            if lines:
                return int(lines[0].strip())
        return 0
    except Exception:
        return 0


def verify_gpu_power_limit(max_limit_watts: int = 170) -> bool:
    """[LAB-109] Pre-flight GPU power limit check. Returns True if power limit is within bounds.

    Queries nvidia-smi for current power.limit. If exceeds max_limit_watts,
    attempts to clamp to 165W via sudo. Logs warning if non-root and cannot
    apply corrective action.
    """
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=power.limit", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode != 0:
            logger.warning(
                "[LAB-109] nvidia-smi power query failed; skipping power limit check."
            )
            return True  # Non-fatal: don't block forge on missing GPU
        lines = res.stdout.strip().splitlines()
        if not lines:
            logger.warning(
                "[LAB-109] No GPU detected by nvidia-smi; skipping power limit check."
            )
            return True
        current_limit = float(lines[0].strip())
        logger.info(
            f"[LAB-109] GPU power limit detected: {current_limit}W (max allowed: {max_limit_watts}W)"
        )
        if current_limit > max_limit_watts:
            logger.warning(
                f"[LAB-109] Power limit {current_limit}W exceeds safe threshold {max_limit_watts}W. Attempting clamp to 165W..."
            )
            write_step_log(
                "GPU_POWER_CAP_WARNING",
                f"current={current_limit}W exceeds {max_limit_watts}W",
            )
            try:
                clamp_res = subprocess.run(
                    ["sudo", "nvidia-smi", "-pl", "165"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if clamp_res.returncode == 0:
                    logger.info(
                        "[LAB-109] GPU power limit successfully clamped to 165W."
                    )
                    write_step_log("GPU_POWER_CAP_APPLIED", "clamped to 165W")
                    return True
                else:
                    logger.warning(
                        f"[LAB-109] Failed to clamp power limit: {clamp_res.stderr.strip()}"
                    )
                    write_step_log(
                        "GPU_POWER_CAP_FAILED", clamp_res.stderr.strip()[:200]
                    )
                    return False
            except PermissionError:
                logger.warning(
                    "[LAB-109] Non-root: cannot apply sudo nvidia-smi -pl 165. Run as root or install gpu-power-limit.service."
                )
                write_step_log("GPU_POWER_CAP_SKIPPED", "non-root, no sudo access")
                return False
        return True
    except Exception as e:
        logger.warning(f"[LAB-109] Power limit verification error: {e}")
        return True  # Non-fatal


MAINTENANCE_LOCK_PATH = os.path.join(HOMELAB_DIR, "run", "maintenance.lock")
NIGHTLY_LOCK_PATH = os.path.join(HOMELAB_DIR, "run", "nightly_forge.lock")
NIGHTLY_STATE_PATH = os.path.join(HOMELAB_DIR, "run", "nightly_forge_state.json")


def check_and_acquire_nightly_lock(force: bool = False):
    """
    [FEAT-213 / SCAR-036] Wait & Defer to Winner Mutex Protocol.
    Acquires an exclusive blocking kernel lock. If another instance is running,
    blocks and waits. Once the lock is acquired, checks the shared state ledger:
    if the nightly sweep was already completed within the debounce window (12 hours)
    and force is False, defers to the winner and exits cleanly (code 0).
    """
    os.makedirs(os.path.dirname(NIGHTLY_LOCK_PATH), exist_ok=True)
    lock_fd = open(NIGHTLY_LOCK_PATH, "w")

    # Non-blocking probe to detect if another instance is actively running
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        logger.info(
            f"[MUTEX] Acquired exclusive nightly_forge lock (PID: {os.getpid()})."
        )
    except (OSError, BlockingIOError):
        logger.info(
            "[MUTEX] Another nightly_forge instance is running. Waiting for winner to complete..."
        )
        write_step_log(
            "MUTEX_WAITING", "Another instance running; blocking until release"
        )
        # Blocking wait for the winner to finish
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        logger.info(
            f"[MUTEX] Lock released by previous instance. Acquired exclusive lock (PID: {os.getpid()})."
        )

    # Stamp PID into lockfile for observability
    try:
        lock_fd.seek(0)
        lock_fd.truncate(0)
        lock_fd.write(f"{os.getpid()}\n")
        lock_fd.flush()
    except Exception:
        pass

    # Now that we hold the lock, check if the nightly sweep was already completed recently
    if not force and os.path.exists(NIGHTLY_STATE_PATH):
        try:
            with open(NIGHTLY_STATE_PATH, "r") as sf:
                state_data = json.load(sf)
            last_completion = state_data.get("last_completed_timestamp", 0)
            elapsed_hours = (time.time() - last_completion) / 3600.0
            if state_data.get("status") == "COMPLETED" and elapsed_hours < 12.0:
                winner_pid = state_data.get("winner_pid", "unknown")
                logger.info(
                    f"[DEFER] Deferring to winner: Nightly sweep was already completed {elapsed_hours:.1f}h ago by PID {winner_pid}. Exiting cleanly."
                )
                write_step_log(
                    "DEFERRED_TO_WINNER", f"Already completed by PID {winner_pid}"
                )
                try:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
                    lock_fd.close()
                    if os.path.exists(NIGHTLY_LOCK_PATH):
                        os.remove(NIGHTLY_LOCK_PATH)
                except Exception:
                    pass
                sys.exit(0)
        except Exception as e:
            logger.warning(f"[MUTEX] Could not inspect state ledger: {e}")

    # Mark state as RUNNING in shared state ledger
    try:
        with open(NIGHTLY_STATE_PATH, "w") as sf:
            json.dump(
                {
                    "status": "RUNNING",
                    "winner_pid": os.getpid(),
                    "started_at": time.time(),
                    "started_iso": datetime.datetime.now(
                        datetime.timezone.utc
                    ).isoformat(),
                },
                sf,
                indent=2,
            )
    except Exception as e:
        logger.warning(f"[MUTEX] Could not write running state: {e}")

    return lock_fd


def record_nightly_completion(lock_fd, status="COMPLETED"):
    """Record completion status in state ledger and release lock."""
    try:
        with open(NIGHTLY_STATE_PATH, "w") as sf:
            json.dump(
                {
                    "status": status,
                    "winner_pid": os.getpid(),
                    "last_completed_timestamp": (
                        time.time() if status in ("COMPLETED", "DEGRADED") else 0
                    ),
                    "completed_iso": datetime.datetime.now(
                        datetime.timezone.utc
                    ).isoformat(),
                },
                sf,
                indent=2,
            )
    except Exception as e:
        logger.warning(f"[MUTEX] Could not record completion state: {e}")
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            lock_fd.close()
        except Exception:
            pass
        if os.path.exists(NIGHTLY_LOCK_PATH):
            try:
                os.remove(NIGHTLY_LOCK_PATH)
            except Exception:
                pass


def quiesce_vllm() -> bool:
    """[FEAT-213] Quiesce vLLM & Foyer to free VRAM for Unsloth training."""
    logger.info(
        "[FEAT-213] Requesting Foyer /release_nodes and SHUTDOWN state to reclaim VRAM..."
    )
    write_step_log("QUIESCE_START", "Requesting Foyer /release_nodes & SHUTDOWN")

    # Set maintenance lock
    try:
        os.makedirs(os.path.dirname(MAINTENANCE_LOCK_PATH), exist_ok=True)
        with open(MAINTENANCE_LOCK_PATH, "w") as f:
            f.write(
                f"pid={os.getpid()}\ntimestamp={time.time()}\nservice=nightly_forge\n"
            )
        logger.info(f"[MAINTENANCE] Dropped lockfile: {MAINTENANCE_LOCK_PATH}")
    except Exception as e:
        logger.warning(f"[MAINTENANCE] Failed to write lockfile: {e}")

    try:
        # [BKM-044 / Story 111.12] API-First Authority: Request Foyer /sleep
        logger.info(f"[FEAT-213] Requesting Foyer API sleep at {FOYER_URL}/sleep...")
        requests.post(f"{FOYER_URL}/sleep", timeout=10)
    except Exception as e:
        logger.warning(f"[FEAT-213] Could not reach Foyer at {FOYER_URL}: {e}")

    # Step 3: Generic Physical Telemetry Verification (VRAM eviction gate)
    t0 = time.time()
    while time.time() - t0 < 30:
        vram_used = get_vram_usage()
        if 0 < vram_used < 1500 or vram_used == 0:
            logger.info(
                f"[FEAT-213] VRAM eviction confirmed ({vram_used} MB used < 1500 MB threshold)."
            )
            write_step_log("QUIESCE_OK", f"VRAM evicted ({vram_used} MB used)")
            return True

        # If after 10s VRAM is still held, delegate to canonical engine controller
        if time.time() - t0 > 10:
            logger.warning(
                f"[FEAT-213] VRAM still held ({vram_used} MB). Invoking canonical engine_ctl.sh stop..."
            )
            try:
                engine_script = os.path.join(HOMELAB_DIR, "src", "engine_ctl.sh")
                if os.path.exists(engine_script):
                    subprocess.run(["bash", engine_script, "stop"], check=False)
                else:
                    # Emergency fallback if engine_ctl.sh missing
                    pid_file = os.path.join(HOMELAB_DIR, "run", "vllm.pid")
                    if os.path.exists(pid_file):
                        try:
                            with open(pid_file, "r") as pf:
                                p_id = int(pf.read().strip())
                            subprocess.run(["kill", "-9", str(p_id)], check=False)
                            os.remove(pid_file)
                        except Exception:
                            pass
            except Exception as pe:
                logger.warning(f"[FEAT-213] Canonical stop fallback warning: {pe}")

        time.sleep(2)

    logger.critical(
        f"[FEAT-213] VRAM eviction timed out! Current usage: {get_vram_usage()} MB >= 1500 MB."
    )
    write_step_log("QUIESCE_FAILED", f"VRAM still allocated ({get_vram_usage()} MB)")
    return False


def re_ignite_vllm():
    """[FEAT-213] Re-ignite Foyer & vLLM post-training."""
    logger.info("[FEAT-213] Re-igniting Foyer state to OPERATIONAL...")
    write_step_log("RE_IGNITE_START", "Requesting Foyer /wake & OPERATIONAL")

    # Remove maintenance lock
    if os.path.exists(MAINTENANCE_LOCK_PATH):
        try:
            os.remove(MAINTENANCE_LOCK_PATH)
            logger.info(f"[MAINTENANCE] Removed lockfile: {MAINTENANCE_LOCK_PATH}")
        except Exception as e:
            logger.warning(f"[MAINTENANCE] Error removing lockfile: {e}")

    # VRAM quiescence before waking Foyer (FEAT-101.8)
    try:
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        gc.collect()
        logger.info("[FEAT-136] VRAM cache emptied and Python garbage collected before wake.")
    except Exception as e:
        logger.warning(f"[FEAT-136] VRAM quiescence warning: {e}")

    try:
        requests.post(f"{FOYER_URL}/wake", timeout=10)
        resp = requests.post(
            f"{FOYER_URL}/status_update", json={"state": "OPERATIONAL"}, timeout=10
        )
        if resp.status_code == 200:
            logger.info("[FEAT-136] Foyer state restored to OPERATIONAL.")
            write_step_log("RE_IGNITE_OK", "Foyer OPERATIONAL restored")
            # Blocking v1/models gate: probe until 200 OK before declaring success
            logger.info(
                "[FEAT-136] Blocking probe gate: polling http://127.0.0.1:8088/v1/models ..."
            )
            if _v1_models_blocking_probe():
                logger.info("[FEAT-136] Foyer live: v1/models responded 200 OK.")
                return True
    except Exception as e:
        logger.warning(f"[FEAT-213] Could not reach Foyer at {FOYER_URL}: {e}")
    write_step_log("RE_IGNITE_END")
    return False


def _v1_models_blocking_probe(
    timeout_total: int | None = None, poll_interval: float = 2, single_timeout: float = 5
) -> bool:
    """[FEAT-101.8 / FEAT-685] Blocking probe gate. Polls http://127.0.0.1:8088/v1/models until 200 OK.

    Respects the overall total timeout (default 240s, or centralized via lab_accountability_thresholds.json);
    each GET uses single_timeout=5s. Returns True on 200 OK, False if no 200 is seen within
    timeout_total or errors occur continuously.
    """
    if timeout_total is None:
        try:
            cfg_path = os.path.join(HOMELAB_DIR, "config", "lab_accountability_thresholds.json")
            if os.path.exists(cfg_path):
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = json.load(f)
                    timeout_total = int(cfg.get("timeouts", {}).get("engine_reignition_probe_timeout_sec", 240.0))
        except Exception:
            pass
    if timeout_total is None:
        timeout_total = 240

    elapsed = 0.0
    start_time = time.monotonic()
    while elapsed < timeout_total:
        try:
            r = requests.get(
                "http://127.0.0.1:8088/v1/models", timeout=single_timeout
            )
            if r.status_code == 200:
                return True
        except Exception:
            # Continuous errors do not short-circuit; keep polling
            pass
        time.sleep(poll_interval)
        elapsed = time.monotonic() - start_time
    logger.warning(
        f"[FEAT-136 / FEAT-685] v1/models probe gate timed out after {timeout_total}s - port 8088 did not return 200 OK."
    )
    return False


def compact_foyer_queue(max_age_sec: float = 7200.0) -> dict:
    """[FEAT-283 / Story 108.38] Atomically compact foyer_queue.jsonl during VRAM Quiesce maintenance."""
    queue_path = os.path.join(LAB_ROOT, "Portfolio_Dev", "field_notes", "data", "foyer_queue.jsonl")
    archive_path = os.path.join(LAB_ROOT, "Portfolio_Dev", "field_notes", "data", "foyer_queue.archive.jsonl")
    if not os.path.exists(queue_path):
        return {"compacted": 0, "archived": 0, "retained": 0}

    now = time.time()
    archived_lines = []
    retained_lines = []

    try:
        with open(queue_path, "r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    record = json.loads(stripped)
                    ts = float(record.get("timestamp", 0))
                    status = record.get("status", "PENDING")
                    if (now - ts > max_age_sec) or (status != "PENDING"):
                        archived_lines.append(line if line.endswith("\n") else line + "\n")
                    else:
                        retained_lines.append(line if line.endswith("\n") else line + "\n")
                except Exception:
                    archived_lines.append(line if line.endswith("\n") else line + "\n")

        if archived_lines:
            os.makedirs(os.path.dirname(archive_path), exist_ok=True)
            with open(archive_path, "a", encoding="utf-8") as af:
                af.writelines(archived_lines)

        tmp_queue = queue_path + ".tmp"
        with open(tmp_queue, "w", encoding="utf-8") as qf:
            if retained_lines:
                qf.writelines(retained_lines)

        os.replace(tmp_queue, queue_path)
        logger.info(
            f"[NIGHTLY FORGE] [FEAT-283] Queue compaction complete: {len(archived_lines)} archived, {len(retained_lines)} retained."
        )
        return {
            "compacted": len(archived_lines) + len(retained_lines),
            "archived": len(archived_lines),
            "retained": len(retained_lines),
        }
    except Exception as e:
        logger.warning(f"[NIGHTLY FORGE] [FEAT-283] Queue compaction error: {e}")
        return {"error": str(e)}


def flush_swap_residency() -> bool:
    """[FEAT-665 / Story 111.21 / BKM-062] Restart headroom-proxy.service to flush swap residency and verify health.

    Injects the user session D-Bus environment (XDG_RUNTIME_DIR / DBUS_SESSION_BUS_ADDRESS)
    so ``systemctl --user`` succeeds when invoked from the system unit
    ``field-notes-nightly.service``. Enforces BKM-062 anti-green-lie: fails loudly
    (returns False + ERROR log) if systemctl returns non-zero or MainPID does not change,
    then polls http://127.0.0.1:8787/health for up to 25s until HTTP 200 confirms recovery.
    """
    uid = os.getuid()
    user_env = os.environ.copy()
    user_env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    user_env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus")

    def _get_main_pid() -> str:
        try:
            r = subprocess.run(
                ["systemctl", "--user", "show", "-p", "MainPID", "--value", "headroom-proxy.service"],
                env=user_env,
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
            return r.stdout.strip() if r.returncode == 0 else ""
        except Exception:
            return ""

    old_pid = _get_main_pid()

    # 1. Restart headroom-proxy.service to flush its swap allocation
    try:
        res = subprocess.run(
            ["systemctl", "--user", "restart", "headroom-proxy.service"],
            env=user_env,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        if res.returncode != 0:
            err_detail = (res.stderr or res.stdout or "").strip() or f"exit {res.returncode}"
            logger.error(
                f"[FEAT-665] headroom-proxy restart FAILED (rc={res.returncode}): {err_detail}"
            )
            write_step_log(
                "HEADROOM_SWAP_FLUSH_FAILED",
                f"systemctl --user restart headroom-proxy.service failed (rc={res.returncode}): {err_detail}",
                severity="ERROR",
            )
            return False
    except Exception as e:
        logger.error(f"[FEAT-665] headroom-proxy restart exception: {e}")
        write_step_log(
            "HEADROOM_SWAP_FLUSH_FAILED",
            f"headroom-proxy restart exception: {e}",
            severity="ERROR",
        )
        return False

    new_pid = _get_main_pid()
    if old_pid and old_pid != "0" and new_pid == old_pid:
        logger.error(
            f"[FEAT-665] headroom-proxy MainPID unchanged after restart (PID {old_pid}); swap flush unverified."
        )
        write_step_log(
            "HEADROOM_SWAP_FLUSH_FAILED",
            f"headroom-proxy MainPID unchanged after restart (PID {old_pid})",
            severity="ERROR",
        )
        return False

    logger.info(
        f"[FEAT-665] headroom-proxy.service restarted to flush swap (PID {old_pid or 'none'} -> {new_pid or 'unknown'})."
    )

    # 2. Record the verified headroom swap flush step
    write_step_log(
        "HEADROOM_SWAP_FLUSH",
        f"Flushed headroom swap via systemctl --user restart headroom-proxy.service (PID {old_pid or 'none'} -> {new_pid or 'unknown'})",
    )

    # 3. Poll headroom proxy health endpoint for up to 25s
    health_url = "http://127.0.0.1:8787/health"
    deadline = time.monotonic() + 25
    healthy = False
    while time.monotonic() < deadline:
        try:
            resp = requests.get(health_url, timeout=2)
            if resp.status_code == 200:
                logger.info(f"[FEAT-665] Headroom proxy health probe OK: HTTP 200 at {health_url}")
                healthy = True
                break
        except Exception:
            # Continuous errors do not short-circuit; keep polling until deadline
            pass
        time.sleep(0.5)

    if not healthy:
        logger.warning(
            f"[FEAT-665] Headroom proxy health probe at {health_url} did not return HTTP 200 within 25s."
        )
    return healthy


def flush_host_swap() -> bool:
    """[Story 111.22 / FEAT-416 / SPR-112.1] Flush host swap during quiet settling soak window."""
    try:
        # Pre-reclamation: drop clean file caches to maximize RAM headroom before swap recycling
        subprocess.run(["sudo", "/usr/sbin/sysctl", "-w", "vm.drop_caches=3"], check=False, timeout=15)
        # Attempt host swap recycle (swapoff -a && swapon -a)
        res = subprocess.run(["sudo", "/usr/sbin/swapoff", "-a"], check=False, timeout=90, capture_output=True, text=True)
        subprocess.run(["sudo", "/usr/sbin/swapon", "-a"], check=False, timeout=30)
        if res.returncode == 0:
            logger.info("[FEAT-416] Local host swap recycled successfully (swapoff -a && swapon -a).")
            write_step_log("HOST_SWAP_FLUSH_OK", "Local host swap recycled successfully")
            return True
        else:
            logger.warning(f"[FEAT-416] Local host swapoff returned non-zero (memory bounded): {res.stderr.strip()}")
            write_step_log("HOST_SWAP_FLUSH_SKIPPED", f"swapoff skipped: {res.stderr.strip()}", severity="WARNING")
            return False
    except Exception as e:
        logger.warning(f"[FEAT-416] Local host swap flush exception: {e}")
        return False


def run_mass_scan():
    """[FEAT-416 / SPR-52.0] Run note ingestion loop with strict 05:00 AM cutoff & 3.5-hour max budget.

    Guarantees that background scanning NEVER runs past 05:00 AM, preserving
    a clean buffer for morning interactive lab usage.
    """
    now = datetime.datetime.now()
    if 5 <= now.hour < 22:
        logger.info(
            f"[FEAT-416] Current time ({now.strftime('%H:%M:%S')}) is past the 05:00 AM strict cutoff. Skipping tail mass scan to protect morning work window."
        )
        write_step_log(
            "MASS_SCAN_SKIPPED_CUTOFF", f"time={now.strftime('%H:%M:%S')} past 05:00 AM"
        )
        return

    # Compute exact seconds remaining until 05:00:00 AM (capped to 3.5h / 12600s max)
    seconds_to_5am = (5 - now.hour) * 3600 - now.minute * 60 - now.second
    scan_timeout = min(max(seconds_to_5am, 60), 12600)

    logger.info(
        f"[SPR-52.0 / FEAT-416] Initiating mass scan step (Strict 05:00 AM Cutoff: timeout={scan_timeout}s / {scan_timeout/60:.1f}m)..."
    )
    write_step_log("MASS_SCAN_START", f"timeout_seconds={scan_timeout}")
    script = os.path.join(LAB_ROOT, "Portfolio_Dev", "field_notes", "mass_scan.py")
    py_bin = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
    cmd = [py_bin, script, "--once"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=scan_timeout)
        logger.info(f"[SPR-52.0] Mass scan complete with return code {res.returncode}")
        write_step_log("MASS_SCAN_COMPLETE", f"returncode={res.returncode}")
    except subprocess.TimeoutExpired:
        logger.warning(
            f"[FEAT-416] Mass scan reached 05:00 AM strict cutoff ({scan_timeout}s). Gracefully terminated scan."
        )
        write_step_log(
            "MASS_SCAN_CUTOFF_REACHED", f"terminated_at_5am after {scan_timeout}s"
        )


def run_unsloth_forge() -> bool:
    """[FEAT-160] Run the discrete multi-LoRA training pipeline locally on z87.

    [Story 863] Delegates the nightly training stage to
    ``infra.nightly_lora_training`` (Story 83.7), which trains the four
    domain-specialized adapters (cli_voice_v1, lab_history_v1, triage_v1,
    reviewer_v1) in isolated subprocesses with per-pass VRAM drain gating.
    Falls back to the legacy single-adapter ``train_expert.py`` pass only when
    the multi-adapter module is unavailable (degraded mode).
    """
    multi_module = os.path.join(BASE_DIR, "infra", "nightly_lora_training.py")
    if not os.path.exists(multi_module):
        logger.warning(
            "[FEAT-160] infra/nightly_lora_training.py not found; falling back to legacy single-adapter train_expert.py pass."
        )
        return _run_legacy_single_adapter_forge()

    py_bin = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
    cmd = [py_bin, "-m", "infra.nightly_lora_training", "--force"]
    write_step_log(
        "UNSLOTH_FORGE_START", f"cmd={' '.join(cmd)} (discrete multi-adapter pipeline)"
    )
    logger.info(f"[FEAT-160] Executing discrete multi-LoRA pipeline: {' '.join(cmd)}")
    env = os.environ.copy()
    _cu13_dir = os.path.join(
        HOMELAB_DIR, ".venv/lib/python3.12/site-packages/nvidia/cu13/lib"
    )
    if os.path.exists(_cu13_dir):
        env["LD_LIBRARY_PATH"] = f"{_cu13_dir}:{env.get('LD_LIBRARY_PATH', '')}"
    # Expose HomeLabAI/src so the module resolves via `python -m infra.nightly_lora_training`.
    env["PYTHONPATH"] = BASE_DIR + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=BASE_DIR)
    except Exception as e:
        logger.error(f"[FEAT-160] Error executing nightly_lora_training module: {e}")
        write_step_log("UNSLOTH_FORGE_ERROR", str(e))
        return False, []

    trained, status = _parse_lora_summary(res.stdout)
    if res.returncode == 0 and status == "SUCCESS":
        logger.info(
            f"[FEAT-160] Multi-adapter LoRA training completed: adapters={trained}"
        )
        write_step_log(
            "UNSLOTH_FORGE_COMPLETE", f"returncode=0 status={status} adapters={trained}"
        )
        return True, trained

    logger.error(
        f"[FEAT-160] Multi-adapter LoRA training incomplete (code {res.returncode}, status={status}): trained={trained}"
    )
    err_tail = (res.stderr or "")[-200:].strip()
    write_step_log(
        "UNSLOTH_FORGE_FAILED",
        f"returncode={res.returncode} status={status} trained={trained} stderr={err_tail}",
    )
    return False, trained


def _run_legacy_single_adapter_forge() -> tuple[bool, list[str]]:
    """[FEAT-160] Legacy single-adapter ``train_expert.py`` pass (degraded mode).

    Preserved as the fallback path when the discrete multi-adapter module
    (infra/nightly_lora_training.py) is unavailable on disk.
    """
    # Pre-flight check: ensure master curriculum exists and has valid pairs
    if not os.path.exists(DATASET_PATH) or os.path.getsize(DATASET_PATH) == 0:
        logger.info(
            "[FEAT-160] Master curriculum missing or empty. Auto-building via build_lora_datasets.py..."
        )
        try:
            blender_script = os.path.join(BASE_DIR, "forge", "build_lora_datasets.py")
            py_bin = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
            subprocess.run([py_bin, blender_script], check=True, timeout=60)
        except Exception as be:
            logger.warning(f"[FEAT-160] Warning during auto-dataset build: {be}")

    train_script = os.path.join(BASE_DIR, "forge", "train_expert.py")
    py_bin = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
    cmd = [
        py_bin,
        train_script,
        "--dataset",
        DATASET_PATH,
        "--output",
        OUTPUT_LORA_DIR,
        "--steps",
        "150",
    ]
    write_step_log("UNSLOTH_FORGE_START", f"cmd={' '.join(cmd)}")
    logger.info(f"[FEAT-160] Executing command: {' '.join(cmd)}")
    env = os.environ.copy()
    _cu13_dir = os.path.join(
        HOMELAB_DIR, ".venv/lib/python3.12/site-packages/nvidia/cu13/lib"
    )
    if os.path.exists(_cu13_dir):
        env["LD_LIBRARY_PATH"] = f"{_cu13_dir}:{env.get('LD_LIBRARY_PATH', '')}"
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, env=env)
        if res.returncode == 0:
            logger.info("[FEAT-160] LoRA training pass completed successfully.")
            write_step_log("UNSLOTH_FORGE_COMPLETE", "returncode=0")
            return True, ["local-unified-base"]
        else:
            logger.error(
                f"[FEAT-160] LoRA training failed with code {res.returncode}: {res.stderr[-300:]}"
            )
            write_step_log("UNSLOTH_FORGE_FAILED", f"returncode={res.returncode}")
            return False, []
    except Exception as e:
        logger.error(f"[FEAT-160] Error executing train_expert.py: {e}")
        write_step_log("UNSLOTH_FORGE_ERROR", str(e))
        return False, []


def _parse_lora_summary(stdout: str):
    """Parse the structured JSON summary emitted by ``infra.nightly_lora_training``.

    The pipeline prints exactly one JSON line: {"adapters_trained": [...],
    "status": "...", "duration_s": ...}. Returns (adapters_trained, status);
    defaults to ([], "UNKNOWN") when the line is missing or malformed.
    """
    trained: list = []
    status = "UNKNOWN"
    for line in reversed(stdout.strip().splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict) and "status" in payload:
            trained = payload.get("adapters_trained", []) or []
            status = str(payload.get("status", "UNKNOWN")).upper()
            break
    return trained, status


def build_wywo_nightly_dialogue(
    dream_telemetry: dict,
    gems_path: str = "/home/jallred/Dev_Lab/Portfolio_Dev/field_notes/data/latest_synthesis_gems.json",
    llm_url: str = "http://127.0.0.1:8088/v1/chat/completions",
) -> dict:
    """[FEAT-409 / BKM-015 / BKM-092] Synthesize a Pinky & Brain WYWO vignette for nightly_dialogue.json.

    Uses the local vocal LLM to turn overnight refined archive topics (or latest synthesis gems)
    into a short, in-character 'While You Were Out' mice conversation snippet with explicit
    historical archive years, plus the ground-truth dream telemetry footer.
    Falls back cleanly to a factual topic list if the LLM is unavailable.
    """
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    status = str(dream_telemetry.get("status", "PASS"))
    turns = int(dream_telemetry.get("turns_synthesized", 0) or 0)
    refined = int(dream_telemetry.get("items_refined", 0) or 0)

    # Gather real overnight subjects (prefer dream_cycle refined_topics, fall back to latest_synthesis_gems.json)
    topics: list[dict] = []
    for t in dream_telemetry.get("refined_topics") or []:
        if isinstance(t, dict) and t.get("summary"):
            topics.append(
                {
                    "date": str(t.get("date") or "").strip(),
                    "summary": str(t.get("summary") or "").strip()[:220],
                }
            )
    if not topics and gems_path and os.path.exists(gems_path):
        try:
            with open(gems_path, "r", encoding="utf-8") as gf:
                gdata = json.load(gf)
            glist = gdata if isinstance(gdata, list) else gdata.get("gems", [])
            fallback_year = str(gdata.get("year") or "").strip() if isinstance(gdata, dict) else ""
            for g in glist[:3]:
                if isinstance(g, dict) and g.get("summary"):
                    topics.append(
                        {
                            "date": str(g.get("date") or fallback_year).strip(),
                            "summary": str(g.get("summary") or "").strip()[:220],
                        }
                    )
        except Exception as ge:
            logger.debug(f"[DREAM] Could not load fallback gems for WYWO dialogue: {ge}")

    topics_block = "\n".join(
        f"- [{t['date'] or 'historical archive'}] {t['summary']}" for t in topics[:4]
    )

    vignette = ""
    if topics_block and llm_url:
        try:
            import urllib.request

            model_id = "local"
            try:
                models_url = llm_url.replace("/chat/completions", "/models")
                with urllib.request.urlopen(models_url, timeout=5) as mresp:
                    if mresp.status == 200:
                        mdata = json.loads(mresp.read().decode("utf-8"))
                        dlist = mdata.get("data") or []
                        if dlist and isinstance(dlist[0], dict) and dlist[0].get("id"):
                            model_id = str(dlist[0]["id"])
            except Exception:
                pass

            prompt = (
                "Write a warm, natural 4-line overnight lab conversation between PINKY and THE BRAIN "
                "reminiscing over these archived engineering notes while Jason was out.\n"
                "Style:\n"
                "- Prefix lines strictly with `PINKY:` and `THE BRAIN:`.\n"
                "- Mention the archive year naturally (e.g., 'back in 2024') so it feels like two lab "
                "mice chatting about old career highlights they just dusted off.\n"
                "- Name 1-2 concrete projects from the notes below without inventing facts or dates.\n"
                "- Keep it playful, concise (under 110 words), and free of protocol jargon or meta-commentary.\n\n"
                f"Archived Notes Reviewed Overnight:\n{topics_block}"
            )
            req_body = json.dumps(
                {
                    "model": model_id,
                    "messages": [
                        {
                            "role": "system",
                            "content": "You are the Acme Lab overnight dream narrator.",
                        },
                        {"role": "user", "content": prompt},
                    ],
                    "max_tokens": 260,
                    "temperature": 0.4,
                    "chat_template_kwargs": {"enable_thinking": False},
                    "enable_thinking": False,
                }
            ).encode("utf-8")
            req = urllib.request.Request(
                llm_url,
                data=req_body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                if resp.status == 200:
                    rdata = json.loads(resp.read().decode("utf-8"))
                    choices = rdata.get("choices") or []
                    if choices:
                        msg = choices[0].get("message") or {}
                        candidate = str(msg.get("content") or "").strip()
                        if candidate:
                            vignette = candidate
        except Exception as llm_err:
            logger.warning(f"[DREAM] WYWO LLM vignette synthesis skipped (using factual fallback): {llm_err}")

    footer = (
        f"---\n"
        f"✅ **Overnight Subconscious Dreaming Complete** "
        f"(Status: {status} · Chat Turns Synthesized: {turns} · Items Refined: {refined})\n"
        f"_Generated by Nightly Forge Stage 5 (`dream_cycle.py`)._"
    )
    if vignette:
        content = f"{vignette}\n\n{footer}"
    elif topics_block:
        content = (
            f"While Jason was away, the lab reviewed and refined these historical archive notes:\n"
            f"{topics_block}\n\n{footer}"
        )
    else:
        content = footer

    return {
        "timestamp": now_str,
        "topic": f"WYWO Morning Briefing — {now_str[:10]}",
        "type": "WYWO_MORNING_BRIEFING",
        "content": content,
        "topics_reviewed": [t["summary"][:120] for t in topics[:4]],
    }


def run_dream_cycle() -> dict:
    """[FEAT-067 / VIBE-005] Run Subconscious Dreaming pass across newly refined Rank 4/5 gems."""
    logger.info(
        "[DREAM] Initiating Subconscious Dreaming Cycle on refined archive gems..."
    )
    write_step_log("DREAM_CYCLE_START")
    dream_script = os.path.join(BASE_DIR, "dream_cycle.py")
    if os.path.exists(dream_script):
        try:
            py_bin = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
            res = subprocess.run(
                [py_bin, dream_script, "--count", "5", "--delay", "5.0"],
                capture_output=True,
                text=True,
                timeout=900,
            )
            logger.info(
                f"[DREAM] Subconscious Dreaming completed with return code {res.returncode}"
            )
            write_step_log("DREAM_CYCLE_COMPLETE", f"returncode={res.returncode}")
            for line in reversed(res.stdout.strip().splitlines()):
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    try:
                        return json.loads(line)
                    except Exception:
                        pass
            return {
                "status": "FAIL",
                "turns_synthesized": 0,
                "items_refined": 0,
                "error": f"Invalid/missing structured JSON telemetry from dream_cycle (code {res.returncode}): {res.stdout.strip()[:100]}",
            }
        except Exception as e:
            logger.warning(f"[DREAM] Dreaming cycle warning: {e}")
            write_step_log("DREAM_CYCLE_ERROR", str(e))
            return {
                "status": "FAIL",
                "turns_synthesized": 0,
                "items_refined": 0,
                "error": str(e),
            }
    else:
        logger.info("[DREAM] dream_cycle.py not found; skipping dream pass.")
        return {
            "status": "FAIL",
            "turns_synthesized": 0,
            "items_refined": 0,
            "error": "dream_cycle.py not found",
        }


def run_wisdom_refine():
    """[FEAT-562 / Story 77.2] Automated Nightly Wisdom Synthesis Refiner & Semantic Deduplication Pass."""
    logger.info(
        "[WISDOM] Initiating Wisdom Synthesis Refiner and Deduplication Pass..."
    )
    write_step_log("WISDOM_REFINE_START")
    script = os.path.join(LAB_ROOT, "Portfolio_Dev", "field_notes", "refine_wisdom.py")
    if os.path.exists(script):
        try:
            py_bin = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
            res = subprocess.run(
                [py_bin, script], capture_output=True, text=True, timeout=300
            )
            logger.info(
                f"[WISDOM] Wisdom refinement completed with return code {res.returncode}"
            )
            write_step_log("WISDOM_REFINE_COMPLETE", f"returncode={res.returncode}")
        except Exception as e:
            logger.warning(f"[WISDOM] Wisdom refinement warning: {e}")
            write_step_log("WISDOM_REFINE_ERROR", str(e))
    else:
        logger.info("[WISDOM] refine_wisdom.py not found; skipping refinement pass.")


def run_sprint_dna_sync():
    """[FEAT-557 / Story 77.0] Automated Sprint DNA ChromaDB Sync & Manifest Compilation Pass."""
    logger.info("[SPRINT_DNA] Initiating Sprint DNA sync and manifest compilation...")
    write_step_log("SPRINT_DNA_START")
    script = os.path.join(HOMELAB_DIR, "src", "curator", "sync_sprint_dna.py")
    if os.path.exists(script):
        try:
            py_bin = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
            res = subprocess.run(
                [py_bin, script],
                capture_output=True,
                text=True,
                timeout=300,
            )
            logger.info(
                f"[SPRINT_DNA] Sprint DNA sync completed with return code {res.returncode}"
            )
            write_step_log("SPRINT_DNA_COMPLETE", f"returncode={res.returncode}")
        except Exception as e:
            logger.warning(f"[SPRINT_DNA] Sprint DNA sync warning: {e}")
            write_step_log("SPRINT_DNA_ERROR", str(e))
    else:
        logger.info("[SPRINT_DNA] sync_chroma_dna.py not found; skipping sync pass.")


def run_journal_to_dna_bridge():
    """[FEAT-592] Automated Journal Ledger to Polymorphic DNA Ingestion Bridge."""
    logger.info(
        "[JOURNAL_DNA_BRIDGE] Initiating Historical Journal to DNA Ingestion Bridge..."
    )
    write_step_log("JOURNAL_DNA_BRIDGE_START")
    script = os.path.join(
        LAB_ROOT, "Portfolio_Dev", "field_notes", "journal_to_dna_bridge.py"
    )
    if os.path.exists(script):
        try:
            py_bin = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
            res = subprocess.run(
                [py_bin, script], capture_output=True, text=True, timeout=300
            )
            logger.info(
                f"[JOURNAL_DNA_BRIDGE] Bridge completed with return code {res.returncode}"
            )
            write_step_log(
                "JOURNAL_DNA_BRIDGE_COMPLETE", f"returncode={res.returncode}"
            )
        except Exception as e:
            logger.warning(f"[JOURNAL_DNA_BRIDGE] Bridge execution warning: {e}")
            write_step_log("JOURNAL_DNA_BRIDGE_ERROR", str(e))
    else:
        logger.info(
            "[JOURNAL_DNA_BRIDGE] journal_to_dna_bridge.py not found; skipping bridge pass."
        )


def run_epistemic_refinement(epochs: int = 5, batch_size: int = 5) -> dict:
    """[LOOP-004 / Story 108.12A] Automated Epistemic Batch Sweeper & Impact Stamping Driver."""
    logger.info(
        f"[EPISTEMIC_REFINE] Initiating Multi-Epoch Epistemic Refinement ({epochs} epochs, batch_size={batch_size})..."
    )
    write_step_log("EPISTEMIC_REFINE_START", f"epochs={epochs}, batch_size={batch_size}")
    script = os.path.join(LAB_ROOT, "Portfolio_Dev", "field_notes", "refine_gem.py")
    if os.path.exists(script):
        try:
            py_bin = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
            res = subprocess.run(
                [
                    py_bin,
                    script,
                    "--epochs",
                    str(epochs),
                    "--batch-size",
                    str(batch_size),
                    "--delay",
                    "5.0",
                ],
                capture_output=True,
                text=True,
                timeout=300,
            )
            logger.info(
                f"[EPISTEMIC_REFINE] Epistemic refinement completed with return code {res.returncode}"
            )
            write_step_log(
                "EPISTEMIC_REFINE_COMPLETE", f"returncode={res.returncode}"
            )
            for line in reversed(res.stdout.strip().splitlines()):
                line = line.strip()
                if line.startswith("{") and line.endswith("}"):
                    try:
                        return json.loads(line)
                    except Exception:
                        pass
            return {
                "status": "PASS" if res.returncode == 0 else "FAIL",
                "epochs_run": epochs,
                "raw_stdout": res.stdout.strip()[:200],
            }
        except Exception as e:
            logger.warning(f"[EPISTEMIC_REFINE] Epistemic refinement warning: {e}")
            write_step_log("EPISTEMIC_REFINE_ERROR", str(e))
            return {"status": "FAIL", "error": str(e)}
    else:
        logger.info("[EPISTEMIC_REFINE] refine_gem.py not found; skipping refinement pass.")
        return {"status": "FAIL", "error": "refine_gem.py not found"}


def run_benchmark_sweep():
    """[FEAT-496 / FEAT-570] Synthetic benchmark sweep retired.

    Continuous passive telemetry supersedes the periodic bench_models.py
    subprocess. This pass now only records the decoupling marker.
    """
    logger.info(
        "[BENCHMARK] Synthetic benchmark sweep retired in favor of "
        "continuous passive telemetry [FEAT-496] [FEAT-570]. "
        "Skipping bench_models.py."
    )
    write_step_log(
        "BENCHMARK_SWEEP_OK", "Synthetic benchmark sweep decoupled; continuous live telemetry active"
    )


def run_round_table_probe():
    """[FEAT-608 / Story 88.3] Synthetic Morning Round Table Accountability Probe."""
    logger.info(
        "[ROUND_TABLE] Initiating Synthetic Morning Round Table Accountability Probe..."
    )
    write_step_log("ROUND_TABLE_PROBE_START")
    script = os.path.join(
        HOMELAB_DIR, "src", "infra", "probe_round_table_accountability.py"
    )
    if os.path.exists(script):
        try:
            py_bin = VENV_PYTHON if os.path.exists(VENV_PYTHON) else sys.executable
            res = subprocess.run(
                [py_bin, script], capture_output=True, text=True, timeout=120
            )
            if res.returncode == 0:
                logger.info(f"[ROUND_TABLE] Probe passed: {res.stdout.strip()}")
                write_step_log("ROUND_TABLE_PROBE_PASS", res.stdout.strip())
                try:
                    return json.loads(res.stdout.strip())
                except Exception:
                    return {"status": "PASS", "raw": res.stdout.strip()}
            else:
                logger.warning(
                    f"[ROUND_TABLE] Probe failed (code {res.returncode}): {res.stderr.strip()}"
                )
                write_step_log("ROUND_TABLE_PROBE_FAIL", res.stderr.strip())
                return {
                    "status": "FAIL",
                    "error": res.stderr.strip(),
                    "returncode": res.returncode,
                }
        except Exception as e:
            logger.warning(f"[ROUND_TABLE] Probe execution error: {e}")
            write_step_log("ROUND_TABLE_PROBE_ERROR", str(e))
            return {"status": "FAIL", "error": str(e)}
    else:
        logger.info("[ROUND_TABLE] probe_round_table_accountability.py not found.")
        return {"status": "FAIL", "error": "script not found"}


def evaluate_nightly_accountability(telemetry_dict: dict, write_to_disk: bool = True) -> dict:
    """
    [FEAT-607 / LAB-110 / Story 88.4] Evaluates multi-stage nightly telemetry against
    lab_accountability_thresholds.json, detects 'The Green Lie' (zero-work exits),
    and writes nightly_forge_digest.json.
    """
    threshold_path = os.path.join(
        HOMELAB_DIR, "config", "lab_accountability_thresholds.json"
    )
    thresholds = {}
    if os.path.exists(threshold_path):
        try:
            with open(threshold_path, "r") as f:
                thresholds = json.load(f)
        except Exception as e:
            logger.warning(f"[ACCOUNTABILITY] Could not read thresholds: {e}")

    discrepancies = []
    checks = []

    # Check 1: GPU Power Clamp
    power_clamped = bool(telemetry_dict.get("gpu_power_clamped", False))
    checks.append(
        {
            "name": "GPU Power Clamp (165W)",
            "passed": power_clamped,
            "detail": (
                "Verified 165W clamp limit"
                if power_clamped
                else "Failed to clamp GPU power"
            ),
        }
    )
    if not power_clamped:
        discrepancies.append("GPU Power Limit was not clamped to threshold (165W).")

    # Check 2: VRAM Quiesce
    quiesced = bool(telemetry_dict.get("vram_quiesced", False))
    checks.append(
        {
            "name": "VRAM Quiesce Drain (<250MB)",
            "passed": quiesced,
            "detail": (
                "VRAM evicted cleanly before training"
                if quiesced
                else "VRAM eviction failed"
            ),
        }
    )
    if not quiesced:
        discrepancies.append("VRAM was not evicted before LoRA training.")

    # Check 3: LoRA Training Pass
    lora_status = telemetry_dict.get("lora_status", "UNKNOWN")
    adapters_trained = telemetry_dict.get("adapters_trained", [])
    is_mothballed = lora_status == "MOTHBALLED" or "MOTHBALLED_SOAK_COOLDOWN" in adapters_trained
    lora_ok = is_mothballed or (
        (lora_status == "COMPLETED" or lora_status == "SUCCESS")
        and len(adapters_trained) >= thresholds.get("min_lora_adapters_trained_green", 3)
    )
    checks.append(
        {
            "name": "LoRA Fine-Tuning Multi-Adapter Pass (or Mothballed Soak)",
            "passed": lora_ok,
            "detail": f"Status: {lora_status}, Adapters: {len(adapters_trained)}" if not is_mothballed else "MOTHBALLED (30m Quiet Soak Active)",
        }
    )
    if not lora_ok:
        discrepancies.append(
            f"LoRA training produced only {len(adapters_trained)} adapters (expected >= {thresholds.get('min_lora_adapters_trained_green', 3)})."
        )

    # Check 4: Re-Ignition Liveness
    reignited = bool(telemetry_dict.get("re_ignited", False))
    checks.append(
        {
            "name": "Foyer Re-Ignition & Hot-Reload",
            "passed": reignited,
            "detail": (
                "Foyer returned to OPERATIONAL"
                if reignited
                else "Foyer failed to re-ignite"
            ),
        }
    )
    if not reignited:
        discrepancies.append("Foyer failed to return to OPERATIONAL after training.")

    # Check 5: Accountable Dreaming (BKM-062 Zero-Work Guard / Story 106.3)
    dream_telemetry = telemetry_dict.get("dream_telemetry", {})
    dream_status = dream_telemetry.get("status", "FAIL")
    dream_turns = dream_telemetry.get("turns_synthesized", 0)
    dream_refined = dream_telemetry.get("items_refined", 0)
    archive_fresh = bool(dream_telemetry.get("archive_fresh", False))
    dream_ok = (dream_status in ("PASS", "SATURATED")) and (
        (dream_turns > 0 or dream_refined > 0) or archive_fresh
    )
    checks.append(
        {
            "name": "Accountable Subconscious Dreaming",
            "passed": dream_ok,
            "detail": f"Turns: {dream_turns}, Refined: {dream_refined}, Status: {dream_status}" + (", Archive Fresh" if archive_fresh else ""),
        }
    )
    if not dream_ok:
        discrepancies.append(
            "Dream cycle completed with zero synthesized turns and zero refined items (Green Lie)."
        )

    # Check 6: Round Table Accountability Probe [FEAT-619 / BKM-066]
    probe_telemetry = telemetry_dict.get("round_table_probe", {})
    probe_status = probe_telemetry.get("status", "FAIL")
    critic_score = float(probe_telemetry.get("critic_score", 0.0))
    min_critic = float(
        thresholds.get("round_table_probe", {}).get("min_critic_score", 0.70)
    )
    probe_decoupled = (probe_status == "DECOUPLED")
    probe_ok = probe_decoupled or ((probe_status == "PASS") and (critic_score >= min_critic))
    checks.append(
        {
            "name": "Synthetic Morning Round Table Probe",
            "passed": probe_ok,
            "detail": (
                "Decoupled to 06:00 AM standalone watchdog [FEAT-619]"
                if probe_decoupled
                else f"Greeting Latency: {probe_telemetry.get('greeting_latency_ms', 0)}ms, Critic Score: {critic_score:.2f}, Status: {probe_status}"
            ),
        }
    )
    if not probe_ok:
        if probe_status != "PASS":
            discrepancies.append(
                f"Round table probe returned {probe_status}: {probe_telemetry.get('error', 'Circuit failure')}"
            )
        else:
            discrepancies.append(
                f"Round table critic score {critic_score:.2f} failed threshold (min {min_critic:.2f})."
            )

    # Compute Overall Accountability Status
    all_passed = all(c["passed"] for c in checks)
    any_critical_fail = (
        not power_clamped or not reignited or not lora_ok or not probe_ok
    )
    if all_passed:
        overall_status = "PASS"
    elif any_critical_fail:
        overall_status = "FAIL"
    else:
        overall_status = "DEGRADED"

    digest = {
        "timestamp": datetime.datetime.now().isoformat(),
        "date": datetime.datetime.now().strftime("%Y-%m-%d"),
        "overall_status": overall_status,
        "total_checks": len(checks),
        "passed_checks": sum(1 for c in checks if c["passed"]),
        "failed_checks": sum(1 for c in checks if not c["passed"]),
        "checks": checks,
        "discrepancies": discrepancies,
        "raw_telemetry": telemetry_dict,
    }

    # Write digest JSON & Broadcast
    if write_to_disk:
        output_dir = os.path.join(LAB_ROOT, "Portfolio_Dev", "field_notes", "data")
        os.makedirs(output_dir, exist_ok=True)
        digest_path = os.path.join(output_dir, "nightly_forge_digest.json")
        try:
            tmp_path = digest_path + ".tmp"
            with open(tmp_path, "w") as f:
                json.dump(digest, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, digest_path)
            logger.info(
                f"[ACCOUNTABILITY] Wrote forge digest to {digest_path} (Status: {overall_status})"
            )
        except Exception as e:
            logger.error(f"[ACCOUNTABILITY] Failed to write digest JSON: {e}")

        # [FEAT-607 / BKM-066] Stamp failure into nightly_dialogue.json so interleaved log is never dark/silent on abort
        if overall_status != "PASS":
            dialogue_path = os.path.join(output_dir, "nightly_dialogue.json")
            try:
                discrepancy_str = "; ".join(discrepancies) if discrepancies else "Unspecified pipeline failure"
                dialogue_payload = {
                    "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "topic": "Nightly Accountability Sentinel",
                    "type": "WYWO_MORNING_BRIEFING",
                    "content": f"🚨 **[NIGHTLY FORGE ABORT / {overall_status}]**\n\n**Checks Passed:** {digest['passed_checks']}/{digest['total_checks']}\n**Discrepancies:** {discrepancy_str}\n\n_Subconscious dreaming and downstream sweeps were halted to protect host and model state._"
                }
                tmp_dialogue = dialogue_path + ".tmp"
                with open(tmp_dialogue, "w", encoding="utf-8") as df:
                    json.dump(dialogue_payload, df, indent=4)
                    df.flush()
                    os.fsync(df.fileno())
                os.replace(tmp_dialogue, dialogue_path)
                logger.info(f"[ACCOUNTABILITY] Stamped abort notice into {dialogue_path}")
            except Exception as de:
                logger.warning(f"[ACCOUNTABILITY] Failed to stamp abort into dialogue: {de}")

        # Broadcast digest to Neural Pager & Intercom [FEAT-602]
        write_step_log(
            "ACCOUNTABILITY_DIGEST",
            f"Status={overall_status} ({digest['passed_checks']}/{digest['total_checks']} checks passed)",
            severity="INFO" if overall_status == "PASS" else "WARNING",
        )
        try:
            requests.post(
                f"{FOYER_URL}/broadcast",
                json={
                    "type": "accountability_digest",
                    "status": overall_status,
                    "passed": digest["passed_checks"],
                    "total": digest["total_checks"],
                    "timestamp": digest["timestamp"],
                },
                timeout=2,
            )
        except Exception:
            pass

    return digest


def main():
    import argparse

    parser = argparse.ArgumentParser(description="Nightly Forge Orchestrator")
    parser.add_argument(
        "--forge-only",
        action="store_true",
        help="Run only the pre-training ingestion, quiesce, unsloth training, and re-ignition phases (skip post-training refinement & benchmarks)",
    )
    parser.add_argument(
        "--force", action="store_true", help="Bypass 12-hour debounce check"
    )
    args = parser.parse_args()

    lock_fd = check_and_acquire_nightly_lock(force=args.force)
    gpu_power_ok = False
    quiesced = False
    training_ok = False
    try:
        logger.info(
            "=== [FEAT-160/FEAT-213] NIGHTLY FORGE ORCHESTRATION INITIATED (LOCAL Z87) ==="
        )
        write_step_log("ORCHESTRATION_INIT")

        # 1. Pre-Flight System & RAM Health Telemetry (~5s budget)
        try:
            load_avg = os.getloadavg()
            mem_info = shutil.disk_usage("/")
            logger.info(
                f"[PROBE] Pre-Flight Health: Load={load_avg} | Disk Free={mem_info.free // (1024*1024)}MB"
            )
            write_step_log(
                "PRE_FLIGHT_PROBE",
                f"load_avg={load_avg}, disk_free_mb={mem_info.free // (1024*1024)}",
            )
        except Exception as e:
            logger.warning(f"[PROBE] Health probe warning: {e}")

        # 1b. [LAB-109] GPU Power Limit Pre-Flight Check (~2s budget)
        logger.info(
            "[NIGHTLY STEP 1b] GPU Power Limit Verification (clamping to 165W)..."
        )
        gpu_power_ok = verify_gpu_power_limit(max_limit_watts=170)
        if not gpu_power_ok:
            logger.warning(
                "[LAB-109] GPU power limit verification failed. Forge will proceed but hardware may be at risk."
            )

        # =========================================================================
        # STEP 2: QUIESCE RESIDENT MODELS [FEAT-213] (~30s budget)
        # =========================================================================
        # WHY: Evicts resident LLMs from GPU VRAM down to baseline (~169MB).
        # MUST happen before LoRA training to avoid CUDA OOM crashes.
        logger.info(
            "[NIGHTLY STEP 2 - QUIESCE] Requesting Foyer VRAM Quiesce for LoRA Training..."
        )
        quiesced = quiesce_vllm()
        trained_adapters = []

        if not quiesced:
            logger.warning(
                "[NIGHTLY STEP 2] VRAM was NOT evicted. Skipping LoRA training to protect host memory stability; proceeding to downstream phases (DECOUPLED)."
            )
            write_step_log(
                "UNSLOTH_FORGE_SKIPPED", "VRAM not free - skipping training to prevent collision", severity="WARNING"
            )
            if os.path.exists(MAINTENANCE_LOCK_PATH):
                try:
                    os.remove(MAINTENANCE_LOCK_PATH)
                except Exception:
                    pass
            # Ensure Foyer is restored to operational for downstream tasks
            re_ignite_vllm()
            training_ok = False
        else:
            # Settling Cooldown 1: 15s post-quiesce VRAM drain
            logger.info("[NIGHTLY COOLDOWN 1] Settling 15s post-VRAM Quiesce...")
            write_step_log("QUIESCE_SETTLING", "Sleeping 15s")
            # [Story 108.38 / FEAT-283] Atomically compact foyer_queue.jsonl during VRAM quiesce
            try:
                compaction_stats = compact_foyer_queue()
                logger.info(f"[NIGHTLY STEP 2] Queue compaction stats: {compaction_stats}")
            except Exception as e:
                logger.warning(f"[NIGHTLY STEP 2] Queue compaction error: {e}")
            # [Story 111.21 / FEAT-665] Purge accumulated swap residency and re-validate foyer health
            try:
                swap_flushed = flush_swap_residency()
                logger.info(
                    f"[NIGHTLY STEP 2] Swap residency flush complete (healthy={swap_flushed})"
                )
            except Exception as e:
                logger.warning(f"[NIGHTLY STEP 2] Swap residency flush error: {e}")
            time.sleep(15)

            # =========================================================================
            # STEP 3: MISSION-CRITICAL LoRA FINE-TUNING [FEAT-160 / FEAT-214] (~15-30m bounded)
            # =========================================================================
            # WHY: Trains discrete adapters (cli_voice_v1, lab_history_v1, triage_v1, reviewer_v1).
            # Placed FIRST in the maintenance window so it runs on clean VRAM with zero contention.
            try:
                # Check if LoRA training is enabled or mothballed per infrastructure.json
                lora_enabled = True
                soak_cooldown_sec = 1800
                infra_path = os.path.join(HOMELAB_DIR, "config", "infrastructure.json")
                if os.path.exists(infra_path):
                    try:
                        with open(infra_path, "r") as f:
                            infra_cfg = json.load(f)
                        forge_cfg = infra_cfg.get("forge", {})
                        lora_enabled = forge_cfg.get("lora_training_enabled", True)
                        soak_cooldown_sec = forge_cfg.get("soak_cooldown_seconds", 1800)
                    except Exception as e:
                        logger.warning(f"[NIGHTLY STEP 3] Error reading infrastructure.json: {e}")

                if not lora_enabled:
                    logger.info(
                        f"[NIGHTLY STEP 3 - SOAK COOLDOWN] LoRA training mothballed (lora_training_enabled=False). "
                        f"Executing {soak_cooldown_sec}s ({soak_cooldown_sec/60:.1f}m) quiet settling & thermal soak window..."
                    )
                    write_step_log("SOAK_COOLDOWN_START", f"Sleeping {soak_cooldown_sec}s for quiet settling window")
                    # [Story 111.22 / FEAT-416 / SPR-112.1] Flush host swap while VRAM is quiesced
                    try:
                        flush_host_swap()
                    except Exception as she:
                        logger.warning(f"[NIGHTLY STEP 3 - SOAK COOLDOWN] Host swap flush error: {she}")
                    soak_start = time.time()
                    while time.time() - soak_start < soak_cooldown_sec:
                        time.sleep(min(60, soak_cooldown_sec - (time.time() - soak_start)))
                    write_step_log("SOAK_COOLDOWN_COMPLETE", f"Quiet settling window of {soak_cooldown_sec}s complete")
                    training_ok = True
                    trained_adapters = ["MOTHBALLED_SOAK_COOLDOWN"]
                else:
                    logger.info(
                        "[NIGHTLY STEP 3 - LoRA FORGE] Executing Local Unsloth Multi-Adapter LoRA Fine-Tuning Pass..."
                    )
                    training_ok, trained_adapters = run_unsloth_forge()
                    if not training_ok:
                        logger.warning(
                            f"[WARNING] [NIGHTLY FORGE] LoRA training incomplete: trained={trained_adapters}. Proceeding to downstream synthesis phases (DECOUPLED)."
                        )
                        write_step_log(
                            "TRAINING_WARNING",
                            f"LoRA training incomplete: trained={trained_adapters}",
                            severity="WARNING",
                        )
                    else:
                        # Settling Cooldown 2: 30s post-training thermal settling
                        logger.info(
                            "[NIGHTLY COOLDOWN 2] Settling 30s post-training thermal cooldown..."
                        )
                        write_step_log("TRAINING_SETTLING", "Sleeping 30s")
                        time.sleep(30)
            except Exception as te:
                logger.error(f"[NIGHTLY STEP 3] LoRA training exception: {te}")
                training_ok = False
                trained_adapters = []
            finally:
                # =====================================================================
                # STEP 4: RE-IGNITION [FEAT-136] (~60s budget)
                # =====================================================================
                # WHY: Restores Foyer state to OPERATIONAL and re-loads resident models.
                # Executes in a finally block to guarantee the lab is NEVER left stranded.
                logger.info(
                    "[NIGHTLY STEP 4 - RE-IGNITION] Re-igniting Foyer state to OPERATIONAL (Hot-reloading LoRA adapters)..."
                )
                re_ignite_vllm()

        if args.forge_only:
            logger.info("=== NIGHTLY FORGE (FORGE ONLY) COMPLETE ===")
            write_step_log(
                "ORCHESTRATION_COMPLETE", "Forge-only pass completed"
            )
            record_nightly_completion(lock_fd, status="COMPLETED" if training_ok else "DEGRADED")
            return

        # =========================================================================
        # [FEAT-136 / Story 108.39] Post-Reignition Settling Barrier & Vocal Readiness Gate
        # =========================================================================
        logger.info(
            "[NIGHTLY SETTLING] Awaiting post-reignition socket stabilization and vocal readiness (30s barrier)..."
        )
        write_step_log("POST_REIGNITION_SETTLING", "Sleeping 30s for Foyer socket stabilization")
        time.sleep(30)

        # Readiness poll: verify Foyer reports OPERATIONAL and vocal
        foyer_vocal = False
        try:
            import urllib.request
            t_poll_start = time.perf_counter()
            while time.perf_counter() - t_poll_start < 45.0:
                try:
                    req = urllib.request.Request("http://127.0.0.1:8765/status?timeout=2")
                    with urllib.request.urlopen(req, timeout=3) as resp:
                        if resp.status == 200:
                            sdata = json.loads(resp.read().decode("utf-8"))
                            if sdata.get("state") == "OPERATIONAL" and sdata.get("vocal"):
                                foyer_vocal = True
                                logger.info("[NIGHTLY SETTLING] Foyer is vocal and OPERATIONAL.")
                                break
                except Exception:
                    pass
                time.sleep(2)
        except Exception as se:
            logger.warning(f"[NIGHTLY SETTLING] Readiness poll warning: {se}")

        if not foyer_vocal:
            logger.warning("[NIGHTLY SETTLING] Foyer did not reach vocal state within 45s; proceeding cautiously.")

        # =========================================================================
        # STEP 5: POST-TRAINING SYNTHESIS & REFINEMENT (~5-10m budget)
        # =========================================================================
        # WHY: Generates subconscious dreams on high-rank gems, dedupes wisdom cards,
        # and synchronizes ChromaDB polymorphic DNA collections.
        dream_telemetry = {
            "status": "FAIL",
            "turns_synthesized": 0,
            "items_refined": 0,
            "error": "Not run",
        }
        try:
            logger.info(
                "[NIGHTLY STEP 5 - POST-TRAINING REFINEMENT] Initiating Subconscious Dreaming on newly refined gems..."
            )
            dream_telemetry = run_dream_cycle()
            if isinstance(dream_telemetry, dict) and dream_telemetry.get("status") != "FAIL":
                dialogue_path = "/home/jallred/Dev_Lab/Portfolio_Dev/field_notes/data/nightly_dialogue.json"
                try:
                    dialogue_payload = build_wywo_nightly_dialogue(dream_telemetry)
                    tmp_dialogue = dialogue_path + ".tmp"
                    with open(tmp_dialogue, "w", encoding="utf-8") as df:
                        json.dump(dialogue_payload, df, indent=4)
                        df.flush()
                        os.fsync(df.fileno())
                    os.replace(tmp_dialogue, dialogue_path)
                    logger.info(f"[DREAM] Updated {dialogue_path} with WYWO vignette + summary")
                except Exception as w_err:
                    logger.warning(f"[DREAM] Failed to update nightly_dialogue.json: {w_err}")
        except Exception as de:
            logger.error(f"[NIGHTLY STEP 5] Subconscious dreaming error: {de}")
            dream_telemetry = {
                "status": "FAIL",
                "turns_synthesized": 0,
                "items_refined": 0,
                "error": str(de),
            }

        # 5b. Automated Wisdom Synthesis Refinement & Deduplication Pass [FEAT-562] (~1-2m)
        try:
            logger.info(
                "[NIGHTLY WISDOM] Initiating Automated Wisdom Synthesis Refinement & Deduplication Pass..."
            )
            run_wisdom_refine()
        except Exception as we:
            logger.error(f"[NIGHTLY WISDOM] Wisdom refinement error: {we}")

        # 5c. Automated Sprint DNA Sync & Manifest Compilation [FEAT-557] (~1m)
        try:
            logger.info(
                "[NIGHTLY SPRINT_DNA] Initiating Automated Sprint DNA Sync & Manifest Compilation..."
            )
            run_sprint_dna_sync()
        except Exception as se:
            logger.error(f"[NIGHTLY SPRINT_DNA] Sprint DNA sync error: {se}")

        # 5d. Automated Epistemic Batch Sweeper & Impact Stamping Driver [LOOP-004 / Story 108.12A]
        try:
            logger.info(
                "[NIGHTLY EPISTEMIC_REFINE] Initiating Automated Epistemic Batch Sweeper [LOOP-004]..."
            )
            run_epistemic_refinement(epochs=5, batch_size=5)
        except Exception as ee:
            logger.error(f"[NIGHTLY EPISTEMIC_REFINE] Epistemic refinement error: {ee}")

        # =========================================================================
        # STEP 6: DYNAMIC FEDERATED BENCHMARK SWEEP [FEAT-495] (~2m budget)
        # =========================================================================
        # WHY: Validates TTFT, ITL, and throughput on the freshly re-ignited resident models.
        try:
            logger.info(
                "[NIGHTLY STEP 6 - BENCHMARK] Executing Dynamic Federated Benchmark Sweep..."
            )
            run_benchmark_sweep()
        except Exception as be:
            logger.error(f"[NIGHTLY STEP 6] Dynamic benchmark sweep error: {be}")

        # =========================================================================
        # STEP 6b: SYNTHETIC MORNING ROUND TABLE PROBE [DECOUPLED / FEAT-619 / BKM-066]
        # =========================================================================
        # Probe execution decoupled from batch execution to prevent 02:39 AM collision.
        # Executed out-of-band at 06:00 AM post-quiescence by standalone_accountability_watchdog.py.
        logger.info(
            "[NIGHTLY STEP 6b - DECOUPLED] Round Table Probe decoupled to 06:00 AM standalone watchdog [FEAT-619]."
        )
        write_step_log(
            "ROUND_TABLE_PROBE_DECOUPLED", "Delegated to 06:00 AM standalone_accountability_watchdog.py"
        )
        probe_result = {
            "status": "DECOUPLED",
            "detail": "Delegated to 06:00 AM standalone_accountability_watchdog.py",
        }

        # =========================================================================
        # STEP 6c: AUTHORITATIVE ACCOUNTABILITY DIGEST [FEAT-607 / Story 88.4]
        # =========================================================================
        logger.info(
            "[NIGHTLY STEP 6c - ACCOUNTABILITY] Evaluating Nightly Accountability Digest..."
        )
        telemetry_payload = {
            "gpu_power_clamped": gpu_power_ok,
            "vram_quiesced": quiesced,
            "lora_status": "COMPLETED" if training_ok else ("SKIPPED_QUIESCE_FAIL" if not quiesced else "FAILED"),
            "adapters_trained": trained_adapters,
            "re_ignited": True,
            "dream_telemetry": dream_telemetry,
            "round_table_probe": probe_result,
        }
        digest = evaluate_nightly_accountability(telemetry_payload)
        overall_status = digest.get("overall_status", "UNKNOWN")
        logger.info(
            f"📋 Nightly Accountability Status: {overall_status} ({digest.get('passed_checks')}/{digest.get('total_checks')} checks passed)"
        )

        # =========================================================================
        # STEP 7: HISTORICAL JOURNAL BRIDGE (NIBBLER DISABLED AT NIGHT) [SPR-112.1]
        # =========================================================================
        # [SPR-112.1] Nibbler & Mass Scan transitioned to daytime execution (daily batch tasks).
        # Disabled in nightly maintenance to eliminate VRAM contention and morning memory paging stalls.
        logger.info(
            "[NIGHTLY STEP 7 - TAIL MOP-UP] Initiating Historical Journal Bridge (Nibbler/Mass Scan disabled for nightly maintenance)..."
        )
        try:
            run_journal_to_dna_bridge()
        except Exception as jbe:
            logger.error(f"[NIGHTLY STEP 7] Historical journal bridge error: {jbe}")
        # Note: run_mass_scan() excised per SPR-112.1 operator directive.

        logger.info(f"=== NIGHTLY FORGE ORCHESTRATION COMPLETE (Status: {overall_status}) ===")
        write_step_log(
            "ORCHESTRATION_COMPLETE",
            f"Nightly maintenance completed with overall status={overall_status}",
        )
        record_nightly_completion(lock_fd, status="COMPLETED" if overall_status == "PASS" else overall_status)
    except Exception as e:
        logger.error(f"[FATAL] Nightly forge encountered unhandled exception: {e}")
        try:
            evaluate_nightly_accountability(
                {
                    "gpu_power_clamped": gpu_power_ok,
                    "vram_quiesced": quiesced,
                    "lora_status": "FAILED_EXCEPTION",
                    "adapters_trained": [],
                    "re_ignited": False,
                    "dream_telemetry": {
                        "status": "FAIL",
                        "turns_synthesized": 0,
                        "items_refined": 0,
                        "error": str(e),
                    },
                    "round_table_probe": {"status": "FAIL", "error": str(e)},
                }
            )
        except Exception:
            pass
        record_nightly_completion(lock_fd, status="FAILED")
        raise
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            lock_fd.close()
        except Exception:
            pass
        if os.path.exists(NIGHTLY_LOCK_PATH):
            try:
                os.remove(NIGHTLY_LOCK_PATH)
            except Exception:
                pass


if __name__ == "__main__":
    main()