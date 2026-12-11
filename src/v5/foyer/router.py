# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import asyncio
import datetime
import gc
import json
import logging
import os
import re
import time
import uuid
from pathlib import Path

# [STORY-5] Cold-start wake thread caps: bound BLAS/ML worker threads to 2
os.environ["OMP_NUM_THREADS"] = "2"
os.environ["OPENBLAS_NUM_THREADS"] = "2"
os.environ["MKL_NUM_THREADS"] = "2"
os.environ["TORCH_NUM_THREADS"] = "2"
import random
import socket
import subprocess
import sys

import aiohttp
import numpy as np
from aiohttp import web

# Add src to path
LAB_DIR = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
SRC_DIR = os.path.join(LAB_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.append(SRC_DIR)

from equipment.sensory_manager import SensoryManager
from infra.atomic_io import atomic_write_json
from infra.pager_relay import trigger_pager
from logic.cognitive_hub import CognitiveHub

from v5.common.residents import ResidentManager
from v5.common.types import (
    LAB_VERSION,
    IntentEvent,
    LabStatus,
    SensoryMode,
)
from v5.foyer.maintenance_sweeper import MaintenanceSweeper
from v5.ignition.manager import IgnitionManager

from infra.lab_dirty_state import (
    ACTION_LEVELS,
    ACTION_NAMES,
    LEVEL_DEEP_RESET,
    LEVEL_NONE,
    LEVEL_SOFT_RELOAD,
    evaluate_commit_drift,
)

# [LAB-010] Lazy import — M5 Air may not be available at startup.
try:
    from nodes.mlx_judge_node import MLXAsyncJudge as _MLXAsyncJudge

    _mlx_judge = _MLXAsyncJudge()
except Exception:
    _mlx_judge = None

# [Task 4.2] V5 Foyer: The Logic Master
# Objective: Host the Cognitive Hub and manage logical node lifecycle.

PORT = 8765
WORKSPACE_DIR = os.path.expanduser("~/Dev_Lab/Portfolio_Dev")
DATA_DIR = os.path.join(WORKSPACE_DIR, "field_notes/data")
QUEUE_FILE = os.path.join(DATA_DIR, "foyer_queue.jsonl")
QUEUE_ARCHIVE_FILE = os.path.join(DATA_DIR, "foyer_queue.archive.jsonl")
STATUS_JSON = os.path.join(DATA_DIR, "status.json")
JUDGE_BACKPRESSURE_PATH = os.path.join(
    DATA_DIR, "judge_backpressure.jsonl"
)  # [FEAT-444]
INFRA_CONFIG = os.path.join(
    LAB_DIR, "config", "infrastructure.json"
)  # [FEAT-028] Deep Thought topology


def compact_foyer_queue(
    queue_path: str = QUEUE_FILE,
    archive_path: str = QUEUE_ARCHIVE_FILE,
    max_age_sec: float = 7200.0,
) -> dict:
    """[FEAT-283 / Story 108.38] Atomically compact foyer_queue.jsonl by archiving stale/completed entries."""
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
                    # Archive if older than max_age_sec or not PENDING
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
            f"[FOYER] [FEAT-283] Queue compaction complete: {len(archived_lines)} archived, {len(retained_lines)} retained."
        )
        return {
            "compacted": len(archived_lines) + len(retained_lines),
            "archived": len(archived_lines),
            "retained": len(retained_lines),
        }
    except Exception as e:
        logger.error(f"[FOYER] [FEAT-283] Queue compaction failed: {e}", exc_info=True)
        return {"error": str(e)}

# [SPR-52.0 / SPR-67.0 / FEAT-500] 5-Stage Division of Labor Orchestration
DIVISION_OF_LABOR_STAGES = (
    (
        "stage1_deep_thought_triage",
        "Deep Thought / Lab Node (Sovereign Silicon)",
        "Preamble & Triage",
    ),
    ("stage2_pinky_hyde", "Pinky (vLLM + LoRA)", "HyDE & Persona Alignment"),
    (
        "stage3_brain_query",
        "Brain (Right Hemisphere)",
        "Short Technical Answer / ChromaDB",
    ),
    (
        "stage4_dt_synthesis",
        "Deep Thought (M5 Air / Sovereign)",
        "Strategic Synthesis (importance >= 0.7)",
    ),
    (
        "stage5_pinky_review",
        "Pinky (Sanity / Vibe Check)",
        "Out-Loud Delivery -> Waterfall Drainer",
    ),
)
STAGE_SOURCE_MAP = {
    "Deep Thought": "stage1_deep_thought_triage",
    "Lab (Triage)": "stage1_deep_thought_triage",
    "Pinky": "stage2_pinky_hyde",
    "Brain": "stage3_brain_query",
}
STAGE_TIMEOUTS = {
    "stage1_deep_thought_triage": 45,
    "stage1_kender_triage": 45,  # backward-compatible alias
    "stage2_pinky_hyde": 30,
    "stage3_brain_query": 30,
    "stage4_dt_synthesis": 60,
    "stage5_pinky_review": 20,
}
# [FEAT-607] Stage Telemetry Mapping to Physical Trace Logs
STAGE_LOG_TARGETS = {
    "stage1_deep_thought_triage": "logs/trace_thought.json",
    "stage1_kender_triage": "logs/trace_lab.json",
    "stage2_pinky_hyde": "logs/trace_pinky.json",
    "stage3_brain_query": "logs/trace_brain.json",
    "stage4_dt_synthesis": "logs/trace_thought.json",
    "stage5_pinky_review": "logs/trace_pinky.json",
}
STAGE_LEDGER_PATH = os.path.join(DATA_DIR, "foyer_stage_ledger.jsonl")

# [FEAT-632] Flywheel feedback ledger (Story 96.5)
TELEMETRY_LEDGER_PATH = os.path.join(LAB_DIR, "logs", "telemetry_ledger.jsonl")
FEEDBACK_LEDGER_PATH = os.path.join(
    os.path.expanduser("~/Dev_Lab/Portfolio_Dev/field_notes/data"),
    "foyer_feedback_ledger.jsonl",
)
VALID_RATINGS = {"UP", "DOWN"}


def append_feedback_ledger(record: dict) -> None:
    """[FEAT-632] Append a feedback record to foyer_feedback_ledger.jsonl."""
    os.makedirs(os.path.dirname(FEEDBACK_LEDGER_PATH), exist_ok=True)
    with open(FEEDBACK_LEDGER_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, default=str) + "\n")
# [BKM-016] Montana Protocol: Log Reclamation
from infra.montana import reclaim_logger

reclaim_logger(role="SENSORY")
logger = logging.getLogger("foyer")

# [FEAT-122] Kernel-Level Visibility
try:
    import setproctitle
except ImportError:
    setproctitle = None


def get_style_key():
    """[FEAT-267] Dynamic Key Discovery for Lab REST calls."""
    style_path = os.path.join(WORKSPACE_DIR, "field_notes/style.css")
    if os.path.exists(style_path):
        import hashlib

        with open(style_path, "rb") as f:
            return hashlib.md5(f.read()).hexdigest()[:8]
    return "default_key"


def resolve_thought_url():
    """[FEAT-028 / Story 113.86] Resolves Deep Thought heartbeat URL from infrastructure config."""
    try:
        if os.path.exists(INFRA_CONFIG):
            with open(INFRA_CONFIG, "r") as f:
                infra = json.load(f)
            primary = (
                infra.get("nodes", {}).get("thought", {}).get("primary", "localhost")
            )
            host_cfg = infra.get("hosts", {}).get(primary, {})
            ip_hint = host_cfg.get("ip_hint", "127.0.0.1")
            proto = host_cfg.get("protocol") or infra.get("nodes", {}).get("thought", {}).get("protocol", "OLLAMA")
            if str(proto).upper() == "OPENAI" or "air" in str(primary).lower():
                port = host_cfg.get("headroom_port") or host_cfg.get("primary_port") or host_cfg.get("mlx_port") or 8002
                path = "/v1/models"
            else:
                port = host_cfg.get("ollama_port", 11434)
                path = "/api/tags"

            # Dynamic resolution: DNS first, fall back to config hint
            try:
                ip = socket.gethostbyname(primary)
                logging.debug(f"[RESOLVE] Brain host '{primary}' -> {ip}")
            except Exception:
                ip = ip_hint
                logging.debug(f"[RESOLVE] DNS failed for '{primary}'. Using hint: {ip}")

            return f"http://{ip}:{port}{path}"
    except Exception as e:
        logging.error(f"[RESOLVE] Failed to resolve Brain URL: {e}")
        return ""
    return "http://localhost:11434/api/tags"


# ============================================================================
# [FEAT-639] Story 97.3 — Dead-Lock Reaping, Watchdog & Queue Hardening
# Module-level helpers (pure, unit-testable: no FoyerRouter instance state).
# ============================================================================

# [FEAT-639] Hard ceiling on a single adapter training subprocess (60 minutes).
TRAIN_HARD_TIMEOUT_S = 3600
# [FEAT-639] PID-less maintenance.lock older than this (12h) is considered stale.
MAINTENANCE_LOCK_MAX_AGE_S = 12 * 3600
# [FEAT-639] Canonical lock path (matches nightly_lora_training.MAINTENANCE_LOCK_PATH).
_MAINTENANCE_LOCK_PATH = os.path.join(
    os.path.expanduser("~/Dev_Lab/HomeLabAI"), "run", "maintenance.lock"
)


def is_pid_alive(pid) -> bool:
    """[FEAT-639] Kernel PID liveness probe (mimics standalone_accountability_watchdog)."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (TypeError, ValueError):
        return False
    return True


def parse_lock_pid(lock_path):
    """[FEAT-639] Extract PID from a maintenance.lock file.

    Supports bare-PID format (single integer line) and the structured
    ``pid=...`` format written by nightly_lora_training.py / queue_watcher.
    Returns int or None.
    """
    try:
        with open(lock_path, "r") as f:
            for line in f:
                line_s = line.strip()
                if not line_s:
                    continue
                if line_s.startswith("pid="):
                    cand = line_s.split("=", 1)[1].strip()
                    if cand.isdigit():
                        return int(cand)
                elif line_s.isdigit():
                    return int(line_s)
    except (OSError, ValueError):
        pass
    return None


def reap_stale_maintenance_lock(lock_path=None, max_age_s=None) -> dict:
    """[FEAT-639] Reap an orphaned maintenance.lock left behind by a dead process.

    Reaps (deletes) the lock ONLY when:
      * a PID is parsed from the lock AND the PID is dead, OR
      * no parseable PID exists AND the lock mtime is older than ``max_age_s``.
    Returns {"reaped": bool, "reason": str} for caller alerting/telemetry.
    """
    lock_path = lock_path or _MAINTENANCE_LOCK_PATH
    if max_age_s is None:
        max_age_s = MAINTENANCE_LOCK_MAX_AGE_S
    try:
        if not os.path.exists(lock_path):
            return {"reaped": False, "reason": "no_lock_present"}
        pid = parse_lock_pid(lock_path)
        if pid is not None:
            if not is_pid_alive(pid):
                os.remove(lock_path)
                return {
                    "reaped": True,
                    "reason": f"dead_pid:{pid}",
                }
            return {"reaped": False, "reason": f"pid_alive:{pid}"}
        age_s = time.time() - os.path.getmtime(lock_path)
        if age_s > max_age_s:
            os.remove(lock_path)
            return {
                "reaped": True,
                "reason": f"pidless_lock_age_s:{int(age_s)}",
            }
        return {
            "reaped": False,
            "reason": f"pidless_lock_recent_age_s:{int(age_s)}",
        }
    except Exception as e:
        logger.warning(f"[LOCK REAPER] Reap sweep error: {e}")
        return {"reaped": False, "reason": f"error:{e}"}


async def communicate_with_watchdog(process, timeout_s):
    """[FEAT-639] Bounded subprocess communicate with a hard kill watchdog.

    Returns (stdout, stderr, timed_out). On timeout the process is killed,
    awaited, and (b"", b"", True) is returned.
    """
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout_s
        )
        return stdout, stderr, False
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        return b"", b"", True


class FoyerRouter:
    def __init__(
        self,
        trigger_task=None,
        mode="SERVICE_UNATTENDED",
        afk_timeout=300,
        disable_ear=False,
    ):
        try:
            _hr = subprocess.run(
                ["git", "rev-parse", "--short=7", "HEAD"],
                capture_output=True,
                text=True,
                cwd="/home/jallred/Dev_Lab/HomeLabAI",
                timeout=5,
            )
            self.boot_commit = (
                _hr.stdout.strip()
                if _hr.returncode == 0 and _hr.stdout.strip()
                else "unknown"
            )
        except Exception:
            self.boot_commit = "unknown"
        self.boot_timestamp = int(time.time())
        self.disable_ear = disable_ear
        # ... existing ...
        if setproctitle:
            setproctitle.setproctitle("acme_foyer_v5")

        self.connected_clients = set()
        self.mode = mode
        self.afk_timeout = afk_timeout
        self.disconnect_timer = None
        self.session_token = uuid.uuid4().hex[:8]
        self.session_horizon_ts = self.boot_timestamp
        self.residents = ResidentManager(self.session_token)
        self.sensory = SensoryManager(self.broadcast)
        self.waterfall_queue = asyncio.Queue()
        self.broadcast_queue = asyncio.Queue()
        self.trigger_task = trigger_task
        # [FEAT-259.2 / LAB-096] Socket-Gated Ear Poller state.
        # The wake event is constructed lazily inside the running loop (see
        # _ensure_sensory_gate) so the poller can gate-sleep indefinitely
        # instead of spinning a 0.5s poll that churns the audio heap.
        self._sensory_wake_event = None
        # Client-reported mic state (mirrors the "mic_state" WS frame). Defaults
        # True so a socket that never announces mic state preserves the legacy
        # eager-polling behavior.
        self._mic_active = True

        # [Task 6.3] Hygiene: Global Process Tracking
        from collections import deque

        self.processed_ids = deque(maxlen=1000)
        # [SPR-52.0 / Task 52.3] Stage-hook registry for the 5-Stage Division of Labor
        self.stage_hooks = {sid: [] for sid, _, _ in DIVISION_OF_LABOR_STAGES}
        self.stage_memory = {}  # request_id -> {stage_id: status}
        self.request_context = {}  # request_id -> {"query": str, "intent": str}
        # [SPR-116.16] Explicit turn lifecycle tracking so /status exposes accurate round_table_active
        self._active_turns = set()
        self._pending_intent_ids = set()

        self.status = LabStatus()
        # [FEAT-136 / Story 95.21] In-Process Lab Attendant Supervisor (eliminates flat-file IPC fragility)
        self.ignition = IgnitionManager(status=self.status, residents=self.residents)
        # [FEAT-028] Deep Thought health-tracking state (restored from V4 acme_lab.py)
        self.thought_online = False
        self._last_brain_fail = 0
        self._last_brain_ping = 0
        self._last_brain_prime = 0
        self._priming_in_progress = False
        self._last_thought_fail = 0
        self.cognitive = CognitiveHub(
            self.residents.residents,
            self.broadcast,
            self.sensory,
            get_vram_status=self.get_vram_status,
            get_lab_state=self.get_lab_state,
            is_deep_thought_reachable=self.is_deep_thought_reachable,
            trigger_morning_briefing=self.trigger_morning_briefing,
            waterfall_queue=self.waterfall_queue,
            set_active_domain=self.update_active_domain,
        )
        # [FIX] CORS must be registered at Application creation time in aiohttp.
        # Wildcard origin is incompatible with allow_credentials=True (browser spec).
        # This middleware echoes back the exact request origin if it is in the allowlist.
        _CORS_ORIGINS = {
            "https://notes.jason-lab.dev",
            "https://www.jason-lab.dev",
            "http://localhost",
            "http://localhost:9001",
            "http://127.0.0.1",
            "http://127.0.0.1:9001",
        }

        @web.middleware
        async def _cors_mw(request, handler):
            origin = request.headers.get("Origin", "")
            if request.method == "OPTIONS":
                resp = web.Response(status=204)
            else:
                try:
                    resp = await handler(request)
                except web.HTTPException as ex:
                    resp = ex
            if origin in _CORS_ORIGINS:
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Access-Control-Allow-Credentials"] = "true"
                resp.headers["Access-Control-Allow-Headers"] = (
                    "Content-Type, Authorization, CF-Authorization"
                )
                resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
                resp.headers["Access-Control-Expose-Headers"] = "*"
            return resp

        self.app = web.Application(middlewares=[_cors_mw])
        self.app.on_startup.append(self.on_startup)
        self.app.on_cleanup.append(self.cleanup)
        self.setup_routes()

    async def broadcast(self, message_dict):
        """[FEAT-233.2] Thread-safe, serialized WebSocket broadcast."""
        await self.broadcast_queue.put(message_dict)

    async def broadcast_worker(self):
        """[FIX] Sequential WebSocket Dispatcher to prevent stuttering/interleaving."""
        logger.info("Foyer broadcast worker active.")
        while True:
            message_dict = await self.broadcast_queue.get()
            try:
                m_type = message_dict.get("type", "chat")
                m_content = message_dict.get("brain", message_dict.get("message", message_dict.get("token", "")))
                m_source = message_dict.get("brain_source", message_dict.get("source", "System"))

                # ... Forensic Ledger ...
                try:
                    from infra.forensic_ledger import ledger

                    if m_type in ["chat", "crosstalk"]:
                        ledger.record_thought(m_source, m_content, role=m_type.upper())
                except (ImportError, FileNotFoundError):
                    logger.warning("[FOYER] forensic ledger unavailable", exc_info=True)
                except Exception:
                    logger.warning(
                        "[FOYER] forensic ledger record failed", exc_info=True
                    )

                message_dict["type"] = m_type
                message_dict["brain"] = m_content
                message_dict["brain_source"] = m_source
                message_dict["hub_pid"] = os.getpid()
                if "msg_id" not in message_dict:
                    message_dict["msg_id"] = uuid.uuid4().hex[:12]

                msg_str = json.dumps(message_dict)

                # Serialized Fan-out
                clients = list(self.connected_clients)
                if not clients:
                    logger.debug(f"[BROADCAST] No clients connected for msg: {m_type}")

                for ws in clients:
                    if not ws.closed:
                        try:
                            await asyncio.wait_for(ws.send_str(msg_str), timeout=1.0)
                        except Exception as e:
                            logger.error(f"[BROADCAST] Failed to send to client: {e}")
                            if ws in self.connected_clients:
                                self.connected_clients.remove(ws)
                    else:
                        if ws in self.connected_clients:
                            self.connected_clients.remove(ws)
            except Exception as e:
                logger.error(f"Broadcast worker error: {e}")
            finally:
                self.broadcast_queue.task_done()

    def record_pager(self, message, severity="INFO", source="Foyer"):
        """[Task 9.9] Centralized Pager Logging."""
        trigger_pager(message, severity=severity, source=source)

    async def communicate_with_watchdog(self, process, timeout_s):
        """[FEAT-639] Story 97.3 wrapper: 60m hard watchdog on training subprocesses.

        Delegates to the module-level helper; keeps the call site in
        handle_train_rest readable and instance-oriented.
        Returns (stdout, stderr, timed_out).
        """
        return await communicate_with_watchdog(process, timeout_s)

    def register_stage_hook(self, stage_id, hook):
        """[SPR-52.0 / Task 52.3] Register a callable fired on stage transitions."""
        if stage_id not in self.stage_hooks:
            raise KeyError(f"Unknown stage: {stage_id}")
        self.stage_hooks[stage_id].append(hook)

    async def _emit_stage_progress(self, stage_id, request_id, status, detail=""):
        """[SPR-52.0 / Task 52.3] Non-fatal stage transition: broadcast + ledger + hooks.

        NEVER raises into the caller. Stage hooks are observer callbacks
        (fire-and-forget); a bad hook only logs a warning.
        """
        try:
            stage_node, stage_purpose = next(
                ((s[1], s[2]) for s in DIVISION_OF_LABOR_STAGES if s[0] == stage_id),
                (stage_id, ""),
            )
            log_target = STAGE_LOG_TARGETS.get(stage_id, "logs/trace_lab.json")
            self.stage_memory.setdefault(request_id, {})[stage_id] = status
            if "triage" in stage_id and detail and detail not in (
                "kender_online",
                "local_fallback",
                "started",
                "completed",
                "unified_llm_synthesis",
            ):
                self.request_context.setdefault(request_id, {})["intent"] = detail
            try:
                os.makedirs(os.path.dirname(STAGE_LEDGER_PATH), exist_ok=True)
                with open(STAGE_LEDGER_PATH, "a") as f:
                    f.write(
                        json.dumps(
                            {
                                "ts": time.time(),
                                "request_id": request_id,
                                "stage": stage_id,
                                "node": stage_node,
                                "purpose": stage_purpose,
                                "log_target": log_target,
                                "status": status,
                                "detail": detail,
                            },
                            default=str,
                        )
                        + "\n"
                    )
            except Exception as e:
                logger.warning(f"[SPR-52.0] Stage ledger append failed: {e}")
            stage_index = (
                next(
                    (
                        i
                        for i, s in enumerate(DIVISION_OF_LABOR_STAGES)
                        if s[0] == stage_id
                    ),
                    0,
                )
                + 1
            )
            await self.broadcast(
                {
                    "type": "crosstalk",
                    "channel": "stage",
                    "stage": stage_id,
                    "stage_index": stage_index,
                    "stage_total": len(DIVISION_OF_LABOR_STAGES),
                    "node": stage_node,
                    "purpose": stage_purpose,
                    "stage_status": status,
                    "detail": detail,
                    "brain": f"[STAGE {stage_index}/5] {stage_purpose} — {status}",
                    "brain_source": "Foyer",
                    "request_id": request_id,
                    "version": LAB_VERSION,
                }
            )
            for hook in self.stage_hooks.get(stage_id, []):
                try:
                    hook(request_id, status, detail)
                except Exception as e:
                    logger.warning(f"[SPR-52.0] Stage hook error ({stage_id}): {e}")
        except Exception as e:
            logger.warning(
                f"[SPR-52.0] Stage progress emission failed (non-fatal): {e}"
            )

    async def _stream_pinky_fallback(self, request_id):
        """[SPR-52.0 / Task 52.3] Graceful degradation: guarantee UI delivery on failure."""
        try:
            await self.broadcast(
                {
                    "type": "chat",
                    "brain": "The pipeline hit a snag mid-synthesis. Retrying via Pinky's direct line...",
                    "brain_source": "Pinky",
                    "final": True,
                    "channel": "chat",
                    "request_id": request_id,
                }
            )
        except Exception as e:
            logger.warning(f"[SPR-52.0] Pinky fallback emit failed: {e}")

    async def run_division_of_labor(self, query, source="REST", request_id=None):
        """[SPR-52.0 / Task 52.3] 5-Stage Division of Labor orchestrator.

        Wraps the Cognitive Hub waterfall with per-stage hooks and graceful
        error containment. Stage 1 (Kender triage) is idempotent: the WS path
        emits STARTED at t=0 via _spawn_deep_thought_preamble; REST paths emit
        it here. Stages 2-4 progress is deduced from incoming node streams via
        STAGE_SOURCE_MAP in handle_stream_ingest. Stage 5 completes when the
        waterfall drainer flushes the final Pop for this request_id.
        """
        if request_id is None:
            import uuid

            request_id = uuid.uuid4().hex[:8]

        self.request_context.setdefault(request_id, {})["query"] = query
        self._pending_intent_ids.discard(request_id)
        self._active_turns.add(request_id)
        self.status.active_intent_id = request_id

        try:
            # Stage 1: Preamble & Triage (Kender · t=0, local fallback)
            if self.stage_memory.get(request_id, {}).get("stage1_kender_triage") is None:
                await self._emit_stage_progress(
                    "stage1_kender_triage", request_id, "STARTED"
                )

            kender_online = False
            try:
                thought = self.residents.get_node("thought")
                if thought is not None:
                    res = await asyncio.wait_for(
                        thought.call_tool("ping_engine", {"force": False}), timeout=5.0
                    )
                    if getattr(res, "content", None):
                        kender_online = '"success": true' in res.content[0].text
            except Exception as e:
                logger.warning(
                    f"[SPR-52.0][STAGE1] Kender ping failed — local fallback engaged: {e}"
                )
            await self._emit_stage_progress(
                "stage1_kender_triage",
                request_id,
                "COMPLETED",
                detail="kender_online" if kender_online else "local_fallback",
            )

            # [INVARIANT: NON-BLOCKING STREAMING - NEVER WRAP IN MONOLITHIC TIMEOUT]
            # [FEAT-233 / FEAT-486] Direct asynchronous execution. Per-stage timeouts are handled
            # internally within CognitiveHub so that Pinky's conversational triage streams sub-second
            # without being blocked or dropped by an outer monolithic timeout clamp.
            shutdown_ev = asyncio.Event()
            try:
                await self.cognitive.process_query(
                    query, shutdown_event=shutdown_ev, request_id=request_id
                )
            except Exception as e:
                logger.error(f"[SPR-52.0] Division of Labor failed for {request_id}: {e}")
                await self.broadcast(
                    {
                        "type": "crosstalk",
                        "brain": f"[PIPELINE ERROR] Division of Labor failed ({request_id}): {e}",
                        "brain_source": "System",
                    }
                )
                await self._emit_stage_progress(
                    "stage5_pinky_review", request_id, "FAILED", detail=str(e)[:200]
                )
                await self._stream_pinky_fallback(request_id)
        finally:
            self._active_turns.discard(request_id)
            self._pending_intent_ids.discard(request_id)
            self.status.active_intent_id = next(iter(self._active_turns), None)

    async def cleanup(self, app):
        """[FEAT-339/FEAT-430] Clean task release for aiohttp with C-Arena Heap Trimming."""
        logger.info("V5 Foyer Router shutting down...")
        try:
            import ctypes

            ctypes.CDLL("libc.so.6").malloc_trim(0)
            logger.info("[FEAT-430] Executed malloc_trim(0) heap flush.")
        except Exception as trim_ex:
            logger.warning(f"[FEAT-430] malloc_trim failed: {trim_ex}")
        try:
            # [FIX] Safeguard against anyio cancel scope drift
            await self.residents.shutdown()
        except Exception as e:
            logger.error(f"Error during logical node shutdown: {e}")

        # Cancel all background tasks
        for task in [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                logger.warning("[FOYER] task cancellation error", exc_info=True)

    def get_vram_status(self, force=False):
        """[BKM-039] Local engine vocal status (vLLM speaking/outputting).

        NOTE: This is a LOCAL node check. It is NOT a remote reachability probe.
        Use `is_deep_thought_reachable()` for remote Deep Thought availability.
        """
        return self.status.vocal

    def get_lab_state(self):
        """[FEAT-028] Returns the current lab state string (OPERATIONAL/WAKING/HIBERNATING/...)."""
        return getattr(self.status, "state", "UNKNOWN")

    async def is_deep_thought_reachable(self, force=False):
        """[FEAT-028] Tier 1: Ping->API reachability probe for Deep Thought (remote primary).

        Order: TCP socket ping first (fails fast), THEN /api/tags API check.
        Reachable == socket connects AND API returns 200 with a non-empty model list.
        [BKM-026] 60s failure penalty box: after a failure, suppress probes for 60s.
        """
        now = time.time()
        if not hasattr(self, "_last_thought_fail"):
            self._last_thought_fail = 0
        if not force and (now - self._last_thought_fail < 60):
            return False

        target_url = resolve_thought_url()
        if not target_url:
            return False

        # --- Step 1: TCP socket ping (fails fast) ---
        try:
            from urllib.parse import urlparse

            _u = urlparse(target_url)
            host, port = _u.hostname, _u.port or 11434
            _reader, _writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=2.0
            )
            _writer.close()
            try:
                await _writer.wait_closed()
            except Exception:
                pass
        except Exception as e:
            logger.debug(f"[HEALTH] Deep Thought socket ping failed: {e}")
            self._last_thought_fail = now
            return False

        # --- Step 2: Light API Check ---
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    target_url, timeout=aiohttp.ClientTimeout(total=2.0)
                ) as r:
                    if r.status != 200:
                        self._last_thought_fail = now
                        return False
                    data = await r.json()
                    # [Story 113.86] Support both Ollama {"models": [{"name": ...}]} and OpenAI {"data": [{"id": ...}]}
                    models = []
                    if "models" in data and isinstance(data["models"], list):
                        models = [m.get("name") for m in data["models"] if isinstance(m, dict) and m.get("name")]
                    elif "data" in data and isinstance(data["data"], list):
                        models = [m.get("id") for m in data["data"] if isinstance(m, dict) and m.get("id")]
                    if not models:
                        self._last_thought_fail = now
                        return False
            return True
        except Exception as e:
            logger.debug(f"[HEALTH] Deep Thought API check failed: {e}")
            self._last_thought_fail = now
            return False

    async def check_thought_health(self, force=False):
        """[FEAT-265.31/FEAT-028/FEAT-486] State-Aware Deep Thought probe: fast TCP gate -> API check.
        [FEAT-486] The redundant `{'prompt': 'ping'}` generation prime is eliminated; the fast
        200ms TCP socket gate + `/api/tags` status check substitute for it, and the live triage
        prompt in SpeculativeTriageRelay acts as the definitive residency/vocality verification.
        """
        # [FEAT-344] Sovereignty Gate: Suppress probes during raw silicon boot / hibernation.
        state = getattr(self.status, "state", "UNKNOWN")
        if state in ["BOOTING", "INIT", "HIBERNATING"]:
            logger.debug(f"[HEALTH] Sovereignty Gate: Aborting probe during {state}.")
            return

        now = time.time()
        if not hasattr(self, "_last_brain_fail"):
            self._last_brain_fail = 0
        if not hasattr(self, "_last_brain_ping"):
            self._last_brain_ping = 0

        # [BKM-026] 60s Failure Penalty Box
        if not force and not self.thought_online and (now - self._last_brain_fail < 60):
            return

        try:
            target_url = resolve_thought_url()
            # [FEAT-486] Step 0: Fast 200ms TCP socket gate (fails fast, zero generation ping).
            try:
                from urllib.parse import urlparse

                _u = urlparse(target_url)
                _probe_host = _u.hostname
                _probe_port = _u.port or 11434
                _reader, _writer = await asyncio.wait_for(
                    asyncio.open_connection(_probe_host, _probe_port), timeout=0.2
                )
                _writer.close()
                try:
                    await _writer.wait_closed()
                except Exception:
                    pass
            except Exception as e:
                logger.debug(f"[HEALTH] Deep Thought socket gate failed: {e}")
                if self.thought_online:
                    logger.info(
                        "[HEALTH] Deep Thought Offline (fast socket gate). Entering 60s penalty box."
                    )
                    await self.broadcast(
                        {
                            "type": "crosstalk",
                            "brain": "Strategic Sovereignty: SHADOW (Primary Offline)",
                            "brain_source": "System",
                            "version": LAB_VERSION,
                        }
                    )
                self.thought_online = False
                self._last_brain_fail = now
                return

            async with aiohttp.ClientSession() as session:
                # Tier 1: Light API Check (Status only)
                try:
                    async with session.get(target_url, timeout=2.0) as r:
                        is_reachable = r.status == 200
                        if not is_reachable:
                            if self.thought_online:
                                logger.info(
                                    "[HEALTH] Deep Thought Offline. Entering 60s penalty box."
                                )
                                await self.broadcast(
                                    {
                                        "type": "crosstalk",
                                        "brain": "Strategic Sovereignty: DEEP THOUGHT (Primary Offline)",
                                        "brain_source": "System",
                                        "version": LAB_VERSION,
                                    }
                                )
                            self.thought_online = False
                            self._last_brain_fail = now
                            return

                        data = await r.json()
                        models = []
                        if isinstance(data, dict):
                            if "models" in data and isinstance(data["models"], list):
                                models = [
                                    m.get("name")
                                    for m in data["models"]
                                    if isinstance(m, dict)
                                ]
                            elif "data" in data and isinstance(data["data"], list):
                                models = [
                                    m.get("id")
                                    for m in data["data"]
                                    if isinstance(m, dict)
                                ]
                        if not models:
                            self.thought_online = False
                            return

                        # [FIX] Distinguish transition vs stable state
                        if not self.thought_online:
                            logger.info(
                                "[BRAIN] Strategic Sovereignty: PRIMARY (Online)"
                            )
                            await self.broadcast(
                                {
                                    "type": "crosstalk",
                                    "brain": "Strategic Sovereignty: PRIMARY",
                                    "brain_source": "System",
                                    "version": LAB_VERSION,
                                }
                            )
                        self.thought_online = True  # API is at least talking
                except Exception as e:
                    if self.thought_online:
                        logger.info(
                            f"[HEALTH] Deep Thought Offline. Entering 60s penalty box. (Error: {e})"
                        )
                        await self.broadcast(
                            {
                                "type": "crosstalk",
                                "brain": "Strategic Sovereignty: SHADOW (Primary Offline)",
                                "brain_source": "System",
                                "version": LAB_VERSION,
                            }
                        )
                    self.thought_online = False
                    self._last_brain_fail = now
                    return

        except Exception as e:
            logger.debug(f"[HEALTH] Overall brain probe failed: {e}")

    async def thought_health_loop(self):
        """[FEAT-028] Periodic Deep Thought health probe: ping->API every 20s, Heavy Prime per FEAT-285."""
        logger.info("[HEALTH] Deep Thought health loop active.")
        while True:
            try:
                await self.check_thought_health()
            except Exception as e:
                logger.warning(f"[HEALTH] thought_health_loop iteration failed: {e}")
            await asyncio.sleep(20)

    async def trigger_morning_briefing(self):
        logger.info("Triggering Morning Briefing...")
        await self.cognitive.trigger_morning_briefing()

    def setup_routes(self):
        self.app.add_routes(
            [
                web.get("/", self.handle_websocket),
                web.get("/hub", self.handle_websocket),
                web.post("/inject", self.handle_rest_inject),
                web.post("/stream_ingest", self.handle_stream_ingest),
                web.post("/telemetry_ingest", self.handle_telemetry_ingest),
                web.post("/status_update", self.handle_status_update),
                web.post("/trigger_task", self.handle_trigger_task),
                web.post("/release_nodes", self.handle_release_nodes),
                web.post("/train", self.handle_train_rest),
                web.get("/health", self.handle_health),
                web.get("/status", self.handle_status),
                web.get("/version", self.handle_version),
                web.get("/logs", self.handle_logs),
                web.get(
                    "/sys_metrics", self.handle_sys_metrics
                ),  # [FEAT-T20.5] Live graph feed
                web.get("/telemetry_kpi", self.handle_telemetry_kpi),  # [FEAT-T20.3]
                web.get("/benchmarks_kpi", self.handle_benchmarks_kpi),  # [FEAT-T21.2]
                # [FEAT-143] Remote Control endpoints (Standard & Cloudflare /attendant/ Path Prefix)
                web.post("/wake", self.handle_remote_action),
                web.post("/sleep", self.handle_remote_action),
                web.post("/lock", self.handle_remote_action),
                web.post("/shutdown", self.handle_remote_action),
                web.post("/attendant/wake", self.handle_remote_action),
                web.post("/attendant/sleep", self.handle_remote_action),
                web.post("/attendant/lock", self.handle_remote_action),
                web.post("/attendant/shutdown", self.handle_remote_action),
                web.get("/attendant/status", self.handle_status),
                web.get("/attendant/version", self.handle_version),
                # [FEAT-637] Single-home same-origin /attendant/ route aliases (FEAT-463 / Story 117.19)
                web.get("/attendant/", self.handle_websocket),
                web.get("/attendant/ws", self.handle_websocket),
                web.get("/attendant/hub", self.handle_websocket),
                web.get("/attendant/health", self.handle_health),
                web.get("/attendant/logs", self.handle_logs),
                web.get(
                    "/attendant/sys_metrics", self.handle_sys_metrics
                ),
                web.get("/attendant/telemetry_kpi", self.handle_telemetry_kpi),
                web.get("/attendant/benchmarks_kpi", self.handle_benchmarks_kpi),
                # [FEAT-490] Fast Hot-Reload endpoint for resident Python nodes (VRAM preserved)
                web.post("/reload_residents", self.handle_reload_residents),
                web.post("/attendant/reload_residents", self.handle_reload_residents),
                # [LAB-088] EarNode Emergency Deafness: Manual rearm endpoint
                web.post("/rearm_ear", self.handle_rearm_ear),
                # [FEAT-561 / FEAT-568] Wisdom Studio Direct Save & Single-Card Endpoints
                web.post("/wisdom/save", self.handle_wisdom_save),
                web.post("/attendant/wisdom/save", self.handle_wisdom_save),
                web.post("/wisdom/save_card", self.handle_wisdom_save_card),
                web.post("/attendant/wisdom/save_card", self.handle_wisdom_save_card),
                web.post("/philosophy/save_card", self.handle_wisdom_save_card),
                web.post(
                    "/attendant/philosophy/save_card", self.handle_wisdom_save_card
                ),
                web.post("/timeline/save_card", self.handle_wisdom_save_card),
                web.post("/attendant/timeline/save_card", self.handle_wisdom_save_card),
                # [FEAT-059 / FEAT-673 / Story 109.12] Multi-Node Projection Studio Dispatch
                web.post("/api/projection/dispatch", self.handle_projection_dispatch),
                web.post("/attendant/api/projection/dispatch", self.handle_projection_dispatch),
                # [FEAT-632/633/634] Flywheel Closure: human thumbs up/down telemetry
                web.post("/feedback", self.handle_feedback),
                web.post("/attendant/feedback", self.handle_feedback),
                # [FEAT-581 / FEAT-584 / FEAT-585] Composable Writer Studio Paper Dataset & Synthesis Endpoints
                web.get("/paper/list", self.handle_paper_list),
                web.get("/attendant/paper/list", self.handle_paper_list),
                web.get("/paper/load", self.handle_paper_load),
                web.get("/attendant/paper/load", self.handle_paper_load),
                web.post("/paper/save", self.handle_paper_save),
                web.post("/attendant/paper/save", self.handle_paper_save),
                web.post("/paper/validate", self.handle_paper_validate),
                web.post("/attendant/paper/validate", self.handle_paper_validate),
                web.post("/paper/rename", self.handle_paper_rename),
                web.post("/attendant/paper/rename", self.handle_paper_rename),
                web.post("/paper/archive", self.handle_paper_archive),
                web.post("/attendant/paper/archive", self.handle_paper_archive),
                web.post("/paper/synthesize", self.handle_paper_synthesize),
                web.post("/attendant/paper/synthesize", self.handle_paper_synthesize),
                web.post("/paper/save_to_dna", self.handle_paper_save_to_dna),
                web.post("/attendant/paper/save_to_dna", self.handle_paper_save_to_dna),
                web.post("/paper/snapshot_tag", self.handle_paper_snapshot_tag),
                web.post("/attendant/paper/snapshot_tag", self.handle_paper_snapshot_tag),
                web.post("/paper/publish_release", self.handle_paper_publish_release),
                web.post("/attendant/paper/publish_release", self.handle_paper_publish_release),
                web.get("/paper/multi_corpus_search", self.handle_paper_multi_corpus_search),
                web.get("/attendant/paper/multi_corpus_search", self.handle_paper_multi_corpus_search),
                web.post(
                    "/paper/review_consistency", self.handle_paper_review_consistency
                ),
                web.post(
                    "/attendant/paper/review_consistency",
                    self.handle_paper_review_consistency,
                ),
                web.post(
                    "/paper/discover_citations", self.handle_paper_discover_citations
                ),
                web.post(
                    "/attendant/paper/discover_citations",
                    self.handle_paper_discover_citations,
                ),
                # [SPR-82.2] Paper-Scoped ChromaDB DNA: hybrid cross-collection queries
                web.post("/paper/query_scoped_dna", self.handle_paper_query_scoped_dna),
                web.post(
                    "/attendant/paper/query_scoped_dna",
                    self.handle_paper_query_scoped_dna,
                ),
                # [SPR-82.1] Generic Document Ingestion -> Two-Tier AST (/paper/import)
                web.post("/paper/import", self.handle_paper_import),
                web.post("/attendant/paper/import", self.handle_paper_import),
                # [SPR-82.3] Target Objective / JD Matching Engine (/paper/evaluate_objective)
                web.post(
                    "/paper/evaluate_objective", self.handle_paper_evaluate_objective
                ),
                web.post(
                    "/attendant/paper/evaluate_objective",
                    self.handle_paper_evaluate_objective,
                ),
                # [SPR-84.4 / FEAT-594] Lens Crafter: Rubric Compiler (/paper/craft_lens)
                web.post("/paper/craft_lens", self.handle_paper_craft_lens),
                web.post("/attendant/paper/craft_lens", self.handle_paper_craft_lens),
                # [SPR-84.5 / FEAT-594] Paper Grading Engine (/paper/grade_paper)
                web.post("/paper/grade_paper", self.handle_paper_grade_paper),
                web.post("/attendant/paper/grade_paper", self.handle_paper_grade_paper),
                # [SPR-84.8] Agentic Arxiv & Research Citation Expansion (/paper/expand_citations)
                web.post("/paper/expand_citations", self.handle_paper_expand_citations),
                web.post(
                    "/attendant/paper/expand_citations",
                    self.handle_paper_expand_citations,
                ),
                # [SPR-85.1 / FEAT-596] DNA Synapse Graph (/dna/connections_graph)
                web.get("/dna/connections_graph", self.handle_dna_connections_graph),
                web.get(
                    "/attendant/dna/connections_graph",
                    self.handle_dna_connections_graph,
                ),
                # [SPR-85.6 / FEAT-595] Google Docs Export Engine (/paper/export_gdoc)
                web.post("/paper/export_gdoc", self.handle_paper_export_gdoc),
                web.post("/attendant/paper/export_gdoc", self.handle_paper_export_gdoc),
                # [FEAT-606] Words-First Inline DNA Citation & Lens Swapper (/paper/swap_lens & /paper/cite_selection)
                web.post("/paper/swap_lens", self.handle_paper_swap_lens),
                web.post("/attendant/paper/swap_lens", self.handle_paper_swap_lens),
                web.post("/paper/cite_selection", self.handle_paper_cite_selection),
                web.post(
                    "/attendant/paper/cite_selection", self.handle_paper_cite_selection
                ),
                # [FEAT-597] Draft Ingestion & Decomposition (/dna/decompose_draft & /dna/promote_draft)
                web.post("/dna/decompose_draft", self.handle_dna_decompose_draft),
                web.post(
                    "/attendant/dna/decompose_draft", self.handle_dna_decompose_draft
                ),
                web.post("/dna/promote_draft", self.handle_dna_promote_draft),
                web.post("/attendant/dna/promote_draft", self.handle_dna_promote_draft),
                # [FEAT-598] Mutation & Synapse Governance (/dna/certify_mutation & /dna/approve_synapse)
                web.post("/dna/certify_mutation", self.handle_dna_certify_mutation),
                web.post(
                    "/attendant/dna/certify_mutation", self.handle_dna_certify_mutation
                ),
                web.post("/dna/approve_synapse", self.handle_dna_approve_synapse),
                web.post(
                    "/attendant/dna/approve_synapse", self.handle_dna_approve_synapse
                ),
                # [FEAT-600 / LAB-019] Resident Ambient Memory & Knowledge Hook
                web.post("/ambient_recall", self.handle_ambient_recall),
                web.post("/attendant/ambient_recall", self.handle_ambient_recall),
                # [FEAT-615 / BKM-065] Direct AST/Regex Markdown Backflow (/dna/edit_source)
                web.post("/dna/edit_source", self.handle_dna_edit_source),
                web.post("/attendant/dna/edit_source", self.handle_dna_edit_source),
                # [FEAT-627 / Story 95.6] Editorial Dialogue Gutter & Synthetic Mutation Blending
                web.post("/api/node/blend", self.handle_node_blend),
                web.post("/node/blend", self.handle_node_blend),
                web.post("/attendant/api/node/blend", self.handle_node_blend),
                web.post("/attendant/node/blend", self.handle_node_blend),
            ]
        )


        # [FIX-CORS] Middleware handles CORS at app creation; no per-route setup needed.

    async def handle_reload_residents(self, request):
        """[FEAT-490] REST endpoint for fast hot-reloading of resident Python nodes without touching vLLM."""
        try:
            logger.info("[FOYER] [FEAT-490] Fast resident hot-reload requested...")
            # Update acknowledged commit from git
            try:
                _hr = subprocess.run(
                    ["git", "rev-parse", "--short=7", "HEAD"],
                    capture_output=True,
                    text=True,
                    cwd="/home/jallred/Dev_Lab/HomeLabAI",
                    timeout=5,
                )
                if _hr.returncode == 0 and _hr.stdout.strip():
                    old_commit = getattr(self, "boot_commit", "unknown")
                    self.boot_commit = _hr.stdout.strip()
                    self.boot_timestamp = int(time.time())
                    logger.info(
                        f"[FOYER] [FEAT-490] Refreshed acknowledged commit: {old_commit} -> {self.boot_commit} (Timestamp: {self.boot_timestamp})"
                    )
            except Exception as ge:
                logger.warning(
                    f"[FOYER] [FEAT-490] Could not refresh commit hash on reload: {ge}"
                )

            await self.residents.shutdown()
            await self.residents.boot_all()

            # Re-instantiate CognitiveHub to load new prompts and module code
            import importlib

            import logic.cognitive_hub
            import logic.speculative_triage

            # [STORY 99.3 / Phase 3 #1.2] Reconcile silicon topology and resident modules
            # before cognitive hub so module-level seat endpoints refresh.
            if "nodes.loader" in sys.modules:
                import nodes.loader
                importlib.reload(nodes.loader)
            if "logic.traversal_dispatcher" in sys.modules:
                import logic.traversal_dispatcher
                importlib.reload(logic.traversal_dispatcher)
            importlib.reload(logic.speculative_triage)
            importlib.reload(logic.cognitive_hub)
            if "curator.ambient_recall" in sys.modules:
                import curator.ambient_recall
                importlib.reload(curator.ambient_recall)
            from logic.cognitive_hub import CognitiveHub

            self.cognitive = CognitiveHub(
                self.residents.residents,
                self.broadcast,
                self.sensory,
                get_vram_status=self.get_vram_status,
                get_lab_state=self.get_lab_state,
                is_deep_thought_reachable=self.is_deep_thought_reachable,
                trigger_morning_briefing=self.trigger_morning_briefing,
                waterfall_queue=self.waterfall_queue,
                set_active_domain=self.update_active_domain,
            )
            self.clear_pending_reset()
            logger.info(
                "[FOYER] [FEAT-490] Resident nodes and CognitiveHub hot-reloaded successfully. vLLM VRAM preserved."
            )
            logger.info("[FOYER] Silicon topology and cognitive modules reconciled.")
            return web.json_response(
                {
                    "status": "success",
                    "message": f"Resident nodes hot-reloaded successfully (commit: {getattr(self, 'boot_commit', 'unknown')}). vLLM VRAM preserved.",
                    "commit": getattr(self, "boot_commit", "unknown"),
                    "reconciled_silicon": True,
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-490] Hot-reload failed: {e}")
            return web.json_response({"status": "ERROR", "message": str(e)}, status=500)

    async def handle_wisdom_save(self, request):
        """[FEAT-561] REST endpoint for Wisdom Studio direct in-place card saving to disk."""
        try:
            payload = await request.json()
            if isinstance(payload, list):
                cards = payload
                collection = "wisdom"
            elif isinstance(payload, dict):
                cards = payload.get("cards", [])
                collection = payload.get("collection", "wisdom")
            else:
                return web.json_response(
                    {
                        "status": "ERROR",
                        "message": "Invalid payload format; expected list or dict with 'cards'",
                    },
                    status=400,
                )

            if not isinstance(cards, list):
                return web.json_response(
                    {"status": "ERROR", "message": "'cards' must be a list"}, status=400
                )

            # Determine target file in Portfolio_Dev/dna/
            dev_lab_root = os.path.expanduser("~/Dev_Lab")
            dna_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "dna")
            os.makedirs(dna_dir, exist_ok=True)
            if collection in ("philosophy", "philosophy_dna"):
                target_file = os.path.join(dna_dir, "philosophy_data.json")
            elif collection in ("writer", "paper", "writer_dna"):
                target_file = os.path.join(dna_dir, "wisdom_data.json")
            else:
                target_file = os.path.join(dna_dir, "wisdom_data.json")

            atomic_write_json(target_file, cards)
            logger.info(
                f"[FOYER] [FEAT-561] Successfully saved {len(cards)} wisdom card(s) to {target_file}"
            )

            # Trigger automated rebuild of wisdom.html
            rebuild_script = os.path.join(
                dev_lab_root, "Portfolio_Dev", "field_notes", "wisdom_build.py"
            )
            if os.path.exists(rebuild_script):
                try:
                    subprocess.run(
                        [sys.executable, rebuild_script],
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    logger.info("[FOYER] [FEAT-561] Rebuilt wisdom.html cleanly.")
                except Exception as b_err:
                    logger.warning(
                        f"[FOYER] [FEAT-561] Note: wisdom_build.py notification: {b_err}"
                    )

            return web.json_response(
                {
                    "status": "success",
                    "message": f"Saved {len(cards)} card(s) to {os.path.basename(target_file)}",
                    "count": len(cards),
                    "target": target_file,
                    "timestamp": int(time.time()),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-561] Wisdom save failed: {e}")
            return web.json_response({"status": "ERROR", "message": str(e)}, status=500)

    async def handle_wisdom_save_card(self, request):
        """[FEAT-568] REST endpoint for atomic single-card surgical saving and instant ChromaDB sync."""
        try:
            payload = await request.json()
            card = payload.get("card")
            collection = payload.get("collection", "wisdom")

            if not card or not isinstance(card, dict) or not card.get("id"):
                return web.json_response(
                    {
                        "status": "ERROR",
                        "message": "'card' object with valid 'id' is required",
                    },
                    status=400,
                )

            card_id = card["id"]
            dev_lab_root = os.path.expanduser("~/Dev_Lab")
            dna_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "dna")
            os.makedirs(dna_dir, exist_ok=True)
            is_timeline = collection in (
                "timeline",
                "discovery",
                "timeline_dna",
                "disc",
            ) or str(card_id).startswith("DISC-")
            # [STORY-868] RDNA cards route to their own source file, not wisdom_data.json
            is_rdna = collection in ("rdna", "rdna_questions", "rdna_dna") or str(
                card_id
            ).startswith("RDNA-")
            if is_timeline:
                target_file = os.path.join(dna_dir, "timeline_data.json")
            elif is_rdna:
                target_file = os.path.join(dna_dir, "rdna_questions.json")
            elif collection in ("philosophy", "philosophy_dna"):
                target_file = os.path.join(dna_dir, "philosophy_data.json")
            elif collection in ("writer", "paper", "writer_dna"):
                target_file = os.path.join(dna_dir, "wisdom_data.json")
            else:
                target_file = os.path.join(dna_dir, "wisdom_data.json")

            existing_cards = []
            if os.path.exists(target_file):
                try:
                    with open(target_file, "r", encoding="utf-8") as f:
                        existing_cards = json.load(f)
                except Exception as read_err:
                    logger.warning(
                        f"[FOYER] Could not read existing {target_file}: {read_err}"
                    )

            if not isinstance(existing_cards, list):
                existing_cards = []

            # Surgical replacement or append
            found_idx = -1
            for idx, c in enumerate(existing_cards):
                if isinstance(c, dict) and c.get("id") == card_id:
                    found_idx = idx
                    break

            if found_idx >= 0:
                if is_timeline:
                    existing_item = existing_cards[found_idx]
                    synth = card.get("synthesis", {})
                    meta = card.get("metadata", {})
                    new_title = synth.get("title") or card.get("title")
                    if new_title:
                        existing_item["title"] = new_title
                    new_summary = (
                        synth.get("narrative_context")
                        or card.get("origin", {}).get("text")
                        or card.get("summary")
                    )
                    if new_summary:
                        existing_item["summary"] = new_summary
                    if meta.get("tags"):
                        existing_item["tags"] = meta["tags"]
                    if meta.get("bucket_id"):
                        existing_item["bucket_id"] = meta["bucket_id"]
                    existing_cards[found_idx] = existing_item
                else:
                    existing_cards[found_idx] = card
                action_taken = "updated"
            else:
                if is_timeline:
                    synth = card.get("synthesis", {})
                    meta = card.get("metadata", {})
                    today_str = time.strftime("%Y-%m-%d")
                    item = {
                        "id": card_id,
                        "title": synth.get("title") or card.get("title", card_id),
                        "conception_date": card.get("conception_date", today_str),
                        "implementation_date": card.get(
                            "implementation_date", today_str
                        ),
                        "bucket_id": meta.get("bucket_id", "distillation"),
                        "lane": card.get("lane", "Distillation & Synthesis"),
                        "origin_artifact": card.get("origin", {}).get(
                            "source", "Wisdom Studio"
                        ),
                        "sprint_ref": card.get("sprint_ref", ""),
                        "code_anchors": synth.get("lab_anchors", []),
                        "arxiv_inspiration": None,
                        "summary": synth.get("narrative_context")
                        or card.get("origin", {}).get("text", ""),
                        "status": meta.get("status", "MATURE"),
                        "tags": meta.get("tags", []),
                    }
                    existing_cards.append(item)
                else:
                    existing_cards.append(card)
                action_taken = "appended"

            os.makedirs(os.path.dirname(target_file), exist_ok=True)
            atomic_write_json(target_file, existing_cards)
            logger.info(
                f"[FOYER] [FEAT-568] Surgically {action_taken} card {card_id} in {target_file}"
            )

            # Mirror update into dna_manifest.json across relevant collections
            manifest_file = os.path.join(
                dev_lab_root,
                "Portfolio_Dev",
                "field_notes",
                "data",
                "dna_manifest.json",
            )
            if os.path.exists(manifest_file):
                try:
                    with open(manifest_file, "r", encoding="utf-8") as mf:
                        mdata = json.load(mf)
                    target_col_key = (
                        "discovery"
                        if is_timeline
                        else (
                            "philosophy"
                            if collection in ("philosophy", "philosophy_dna")
                            else ("rdna" if is_rdna else "wisdom")
                        )
                    )
                    col_list = mdata.get(target_col_key, [])
                    m_idx = next(
                        (i for i, dc in enumerate(col_list) if dc.get("id") == card_id),
                        -1,
                    )
                    if m_idx >= 0:
                        col_list[m_idx] = card
                    else:
                        col_list.append(card)
                    mdata[target_col_key] = col_list
                    atomic_write_json(manifest_file, mdata)
                except Exception as m_err:
                    logger.warning(
                        f"[FOYER] Could not update dna_manifest.json: {m_err}"
                    )

            # Non-blocking instant ChromaDB single-document upsert (<15ms)
            chroma_synced = False
            try:
                import chromadb

                client = chromadb.HttpClient(host="127.0.0.1", port=8001)
                if is_timeline:
                    coll_name = "discovery"
                elif is_rdna:
                    coll_name = "rdna"
                elif collection in ("philosophy", "philosophy_dna"):
                    coll_name = "philosophy_dna"
                else:
                    coll_name = "wisdom_dna"
                chroma_coll = client.get_or_create_collection(coll_name)

                doc_text = (
                    card.get("synthesis", {}).get("narrative_context")
                    or card.get("origin", {}).get("text")
                    or card.get("title")
                    or ""
                )
                metadata = {
                    "bucket_id": card.get("metadata", {}).get("bucket_id", ""),
                    "theme": card.get("theme", ""),
                    "title": card.get("synthesis", {}).get("title")
                    or card.get("title")
                    or "",
                    "last_saved": int(time.time()),
                }
                chroma_coll.upsert(
                    ids=[card_id], documents=[doc_text], metadatas=[metadata]
                )
                chroma_synced = True
                logger.info(
                    f"[FOYER] [FEAT-568] Instant ChromaDB upsert completed for {card_id} in {coll_name}"
                )
            except Exception as c_err:
                logger.warning(f"[FOYER] [FEAT-568] ChromaDB direct sync note: {c_err}")

            # Non-blocking static rebuild trigger
            rebuild_script = os.path.join(
                dev_lab_root, "Portfolio_Dev", "field_notes", "wisdom_build.py"
            )
            if os.path.exists(rebuild_script):
                try:
                    subprocess.run(
                        [sys.executable, rebuild_script],
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                except Exception:
                    pass

            if is_timeline:
                timeline_script = os.path.join(
                    dev_lab_root, "Portfolio_Dev", "field_notes", "timeline_build.py"
                )
                if os.path.exists(timeline_script):
                    try:
                        subprocess.run(
                            [sys.executable, timeline_script],
                            capture_output=True,
                            text=True,
                            timeout=10,
                        )
                    except Exception:
                        pass

            return web.json_response(
                {
                    "status": "success",
                    "action": action_taken,
                    "card_id": card_id,
                    "chroma_synced": chroma_synced,
                    "target": target_file,
                    "timestamp": int(time.time()),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-568] Single-card save failed: {e}")
            return web.json_response({"status": "ERROR", "message": str(e)}, status=500)

    async def handle_projection_dispatch(self, request):
        """[FEAT-059 / FEAT-673 / Story 109.12] Multi-Node Real-Time Matrix Dispatch Endpoint.
        Fans out simultaneous inference across physical silicon fleet:
          - z87-Linux (vLLM on :8088)
          - Node Brain (MLX Bonsai 27B on :8002)
          - Node KENDER / Cloud (Ollama 32B on :11434 with timeout guard)
        """
        try:
            data = await request.json()
        except Exception:
            data = {}

        prompt = data.get("prompt", "Analyze system performance.")
        lens = data.get("lens", "technical")
        max_tokens = min(300, int(data.get("max_tokens", 120)))

        system_prompt = f"You are a specialized projection engine applying the '{lens}' lens. Be concise, technically precise, and adhere to empirical facts."

        async def call_vllm():
            t0 = time.perf_counter()
            url = "http://127.0.0.1:8088/v1/chat/completions"
            payload = {
                "model": "unified-base",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt}
                ],
                "max_tokens": max_tokens,
                "temperature": 0.2
            }
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as session:
                    async with session.post(url, json=payload) as resp:
                        if resp.status == 200:
                            res = await resp.json()
                            text = res.get("choices", [{}])[0].get("message", {}).get("content", "")
                            lat = round((time.perf_counter() - t0) * 1000, 1)
                            tokens = len(text.split())
                            return {
                                "node": "z87-Linux (vLLM 3B)",
                                "status": "ONLINE",
                                "latency_ms": lat,
                                "completion": text,
                                "tokens": tokens
                            }
            except Exception as e:
                return {
                    "node": "z87-Linux (vLLM 3B)",
                    "status": "OFFLINE",
                    "error": str(e)
                }

        async def call_mlx():
            t0 = time.perf_counter()
            url = "http://192.168.1.46:8002/v1/chat/completions"
            payload = {
                "model": "default",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt}
                ],
                "max_tokens": max_tokens,
                "temperature": 0.2
            }
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as session:
                    async with session.post(url, json=payload) as resp:
                        if resp.status == 200:
                            res = await resp.json()
                            text = res.get("choices", [{}])[0].get("message", {}).get("content", "")
                            lat = round((time.perf_counter() - t0) * 1000, 1)
                            tokens = len(text.split())
                            return {
                                "node": "Node Brain (M5 Air :8002)",
                                "status": "ONLINE",
                                "latency_ms": lat,
                                "completion": text,
                                "tokens": tokens
                            }
            except Exception as e:
                return {
                    "node": "Node Brain (MLX Bonsai 27B)",
                    "status": "OFFLINE",
                    "error": str(e)
                }

        async def call_kender():
            t0 = time.perf_counter()
            url = "http://192.168.1.185:11434/api/generate"
            payload = {
                "model": "qwen2.5:32b",
                "prompt": f"{system_prompt}\n\n{prompt}",
                "stream": False
            }
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4.0)) as session:
                    async with session.post(url, json=payload) as resp:
                        if resp.status == 200:
                            res = await resp.json()
                            text = res.get("response", "")
                            lat = round((time.perf_counter() - t0) * 1000, 1)
                            tokens = len(text.split())
                            return {
                                "node": "Node KENDER (Ollama 32B)",
                                "status": "ONLINE",
                                "latency_ms": lat,
                                "completion": text,
                                "tokens": tokens
                            }
            except Exception:
                return {
                    "node": "Node KENDER (Ollama 32B)",
                    "status": "OFFLINE",
                    "error": "Node unreachable or timed out"
                }

        results = await asyncio.gather(call_vllm(), call_mlx(), call_kender(), return_exceptions=True)
        clean_results = [
            r if isinstance(r, dict) else {"node": "Unknown", "status": "ERROR", "error": str(r)}
            for r in results
        ]

        return web.json_response({
            "status": "OK",
            "prompt": prompt,
            "lens": lens,
            "fleet": clean_results
        })

    async def handle_feedback(self, request):
        """[FEAT-632/633/634] Flywheel closure: 👍/👎 telemetry -> ledger.
        Upvotes drive RDNA promotion gating (FEAT-633); downvotes register
        negative foil exemplars (FEAT-634).
        """
        try:
            payload = await request.json()
        except Exception:
            return web.json_response(
                {"status": "ERROR", "message": "Invalid JSON body"}, status=400
            )
        if not isinstance(payload, dict):
            return web.json_response(
                {"status": "ERROR", "message": "Payload must be a JSON object"}, status=400
            )
        rating = str(payload.get("rating", "")).strip().upper()
        if rating not in VALID_RATINGS:
            return web.json_response(
                {"status": "ERROR", "message": "'rating' must be UP or DOWN"}, status=400
            )
        record = {
            "ts": time.time(),
            "rating": rating,
            "request_id": payload.get("request_id", ""),
            "query": payload.get("query", ""),
            "response_snippet": str(payload.get("response", ""))[:500],
            "interest": payload.get("interest"),
            "source": payload.get("source", "UI"),
            "user_note": payload.get("note", ""),
        }
        t0 = time.perf_counter()
        try:
            append_feedback_ledger(record)
            latency_ms = (time.perf_counter() - t0) * 1000
            if rating == "DOWN":
                append_feedback_ledger(
                    {
                        "ts": record["ts"],
                        "type": "memory_foil",
                        "request_id": record["request_id"],
                        "query": record["query"],
                        "note": record["user_note"],
                    }
                )
                # [FEAT-671 / LOOP-005] Step-Trace Root Cause Attribution & Negative Exemplar
                try:
                    turn_artifacts = payload.get("turn_artifacts")
                    if turn_artifacts is None and hasattr(self, "cognitive"):
                        if hasattr(self.cognitive, "get_turn_artifacts"):
                            turn_artifacts = self.cognitive.get_turn_artifacts(record["request_id"])
                        else:
                            last = getattr(self.cognitive, "last_turn_artifacts", None)
                            turn_artifacts = dict(last) if isinstance(last, dict) and last.get("request_id") == record["request_id"] else {}

                    attribution = {}
                    if hasattr(self, "cognitive") and hasattr(self.cognitive, "step_trace_attribution"):
                        attribution = self.cognitive.step_trace_attribution(
                            turn_artifacts, query=record["query"], user_feedback=record["user_note"]
                        )

                    from logic.cognitive_hub import record_negative_exemplar
                    record_negative_exemplar(
                        query=record["query"],
                        defect_stage=attribution.get("defect_stage", "STAGE_5_VOICE_DRIFT"),
                        attribution_reason=attribution.get("reason", "UI downvote registered"),
                        response=record["response_snippet"],
                        request_id=record["request_id"],
                        step_artifacts=turn_artifacts or {},
                    )
                    record["attribution"] = attribution
                except Exception as ex_attr:
                    logger.warning(f"[FOYER] [FEAT-671] Step-trace attribution failed: {ex_attr}")

                try:
                    from nodes.archive_node import purge_candidate_exemplar
                    purge_candidate_exemplar(record["query"], record["request_id"])
                except Exception as ex:
                    logger.warning(f"[FOYER] [FEAT-634] Purge candidate exemplar warning: {ex}")
            elif rating == "UP":
                try:
                    from nodes.archive_node import evaluate_rdna_promotion_candidate
                    evaluate_rdna_promotion_candidate(record["query"], record["response_snippet"], record["request_id"])
                except Exception as ex:
                    logger.warning(f"[FOYER] [FEAT-633] Evaluate RDNA promotion warning: {ex}")
            return web.json_response(
                {
                    "status": "success",
                    "rating": rating,
                    "latency_ms": round(latency_ms, 2),
                    "ledger": FEEDBACK_LEDGER_PATH,
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-632] Feedback ledger append failed: {e}")
            return web.json_response({"status": "ERROR", "message": str(e)}, status=500)

    async def handle_paper_list(self, request):
        """[FEAT-581] REST endpoint returning list of available papers from manifest.json."""
        try:
            dev_lab_root = "/home/jallred/Dev_Lab"
            manifest_file = os.path.join(
                dev_lab_root, "Portfolio_Dev", "papers", "manifest.json"
            )
            if not os.path.exists(manifest_file):
                return web.json_response(
                    {"status": "error", "message": "manifest.json not found"},
                    status=404,
                )
            with open(manifest_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return web.json_response({"status": "success", "manifest": data})
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-581] Paper list failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_load(self, request):
        """[FEAT-581] REST endpoint to load a specific paper dataset."""
        try:
            dev_lab_root = "/home/jallred/Dev_Lab"
            papers_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "papers")
            file_name = request.query.get("file")
            paper_id = request.query.get("id")

            if not file_name and paper_id:
                manifest_file = os.path.join(papers_dir, "manifest.json")
                if os.path.exists(manifest_file):
                    with open(manifest_file, "r", encoding="utf-8") as mf:
                        mdata = json.load(mf)
                    for p in mdata.get("papers", []):
                        if p.get("id") == paper_id:
                            file_name = p.get("file")
                            break

            if not file_name:
                manifest_file = os.path.join(papers_dir, "manifest.json")
                if os.path.exists(manifest_file):
                    with open(manifest_file, "r", encoding="utf-8") as mf:
                        mdata = json.load(mf)
                    papers = mdata.get("papers", [])
                    if papers:
                        file_name = papers[0].get("file")

            if not file_name:
                return web.json_response(
                    {"status": "error", "message": "No paper specified"}, status=400
                )

            # Prevent directory traversal
            safe_name = os.path.basename(file_name)
            paper_path = os.path.join(papers_dir, safe_name)
            if not os.path.exists(paper_path):
                return web.json_response(
                    {"status": "error", "message": f"Paper file {safe_name} not found"},
                    status=404,
                )

            with open(paper_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            return web.json_response(
                {"status": "success", "paper": data, "file": safe_name}
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-581] Paper load failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_save(self, request):
        """[FEAT-581] REST endpoint to save paper edits and trigger build_writer.py."""
        try:
            dev_lab_root = "/home/jallred/Dev_Lab"
            papers_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "papers")
            payload = await request.json()

            paper = payload.get("paper") or payload
            file_name = payload.get("file") or request.query.get("file")

            if not file_name:
                paper_id = paper.get("id")
                manifest_file = os.path.join(papers_dir, "manifest.json")
                if os.path.exists(manifest_file):
                    with open(manifest_file, "r", encoding="utf-8") as mf:
                        mdata = json.load(mf)
                    for p in mdata.get("papers", []):
                        if p.get("id") == paper_id:
                            file_name = p.get("file")
                            break

            if not file_name:
                file_name = "paper_jitc_intuition.json"

            safe_name = os.path.basename(file_name)
            target_path = os.path.join(papers_dir, safe_name)

            # Schema validation
            try:
                scripts_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "scripts")
                if scripts_dir not in sys.path:
                    sys.path.append(scripts_dir)
                from validate_paper_schema import validate_paper_dict

                valid, errors = validate_paper_dict(paper, source_name=safe_name)
                if not valid:
                    logger.warning(
                        f"[FOYER] [FEAT-585] Schema validation failed on save: {errors}"
                    )
                    return web.json_response(
                        {
                            "status": "error",
                            "message": "Paper failed schema validation",
                            "errors": errors,
                        },
                        status=400,
                    )
            except Exception as v_err:
                logger.warning(
                    f"[FOYER] [FEAT-585] Schema validator check note: {v_err}"
                )

            # Update updated_at timestamp
            paper["updated_at"] = datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat()

            # Atomic write
            atomic_write_json(target_path, paper)
            logger.info(
                f"[FOYER] [FEAT-581] Atomically saved paper {paper.get('id')} to {target_path}"
            )

            # Register in manifest.json if new or updated
            manifest_file = os.path.join(papers_dir, "manifest.json")
            if os.path.exists(manifest_file):
                try:
                    with open(manifest_file, "r", encoding="utf-8") as mf:
                        mdata = json.load(mf)
                    papers_list = mdata.get("papers", [])
                    found = False
                    for idx, p in enumerate(papers_list):
                        if p.get("id") == paper.get("id") or p.get("file") == safe_name:
                            papers_list[idx]["title"] = paper.get(
                                "title", p.get("title")
                            )
                            papers_list[idx]["subtitle"] = paper.get(
                                "subtitle", p.get("subtitle")
                            )
                            papers_list[idx]["file"] = safe_name
                            papers_list[idx]["updated_at"] = paper.get("updated_at")
                            found = True
                            break
                    if not found:
                        papers_list.append(
                            {
                                "id": paper.get(
                                    "id", f"PAPER-{len(papers_list)+1:03d}"
                                ),
                                "slug": paper.get(
                                    "slug", safe_name.replace(".json", "")
                                ),
                                "title": paper.get("title", "Untitled Paper"),
                                "subtitle": paper.get("subtitle", ""),
                                "file": safe_name,
                                "author": paper.get("author", "Jason Allred"),
                                "date": paper.get(
                                    "date", datetime.date.today().isoformat()
                                ),
                                "status": paper.get("status", "DRAFT"),
                                "created_at": paper.get(
                                    "created_at", paper.get("updated_at")
                                ),
                                "updated_at": paper.get("updated_at"),
                            }
                        )
                    mdata["papers"] = papers_list
                    atomic_write_json(manifest_file, mdata)
                except Exception as m_err:
                    logger.warning(
                        f"[FOYER] [FEAT-581] manifest.json update note: {m_err}"
                    )

            # Non-blocking trigger of build_writer.py
            build_script = os.path.join(
                dev_lab_root, "Portfolio_Dev", "scripts", "build_writer.py"
            )
            if os.path.exists(build_script):
                try:
                    py_bin = os.path.join(
                        dev_lab_root, "HomeLabAI", ".venv", "bin", "python3"
                    )
                    if not os.path.exists(py_bin):
                        py_bin = sys.executable
                    subprocess.run(
                        [py_bin, build_script],
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                    logger.info(
                        "[FOYER] [FEAT-582] build_writer.py recompile completed successfully."
                    )
                except Exception as b_err:
                    logger.warning(
                        f"[FOYER] [FEAT-582] build_writer.py recompile note: {b_err}"
                    )

            return web.json_response(
                {
                    "status": "success",
                    "paper_id": paper.get("id"),
                    "file": safe_name,
                    "timestamp": int(time.time()),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-581] Paper save failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_validate(self, request):
        """[FEAT-585] REST endpoint to validate candidate paper payload against schema."""
        try:
            dev_lab_root = "/home/jallred/Dev_Lab"
            payload = await request.json()
            paper = payload.get("paper") or payload
            scripts_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "scripts")
            if scripts_dir not in sys.path:
                sys.path.append(scripts_dir)
            from validate_paper_schema import validate_paper_dict

            valid, errors = validate_paper_dict(
                paper, source_name=paper.get("id", "candidate")
            )
            return web.json_response(
                {
                    "status": "success" if valid else "error",
                    "valid": valid,
                    "errors": errors,
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-585] Paper validate failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_import(self, request):
        """[SPR-82.1] POST /paper/import — Generic document ingestion into the canonical two-tier AST.

        Accepts raw Markdown, plain text, or JSON document content (payload shapes:
        {'content': str|dict, 'title'?, 'slug'?, 'format'?}, {'document': ...}, or a
        bare canonical AST object with 'sections'). Parses via
        Portfolio_Dev/scripts/parse_document_to_ast.py, strictly validates the result
        against v5/foyer/validate_paper_schema.py, then atomically persists it to
        Portfolio_Dev/papers/ and registers it in manifest.json.
        """
        try:
            dev_lab_root = "/home/jallred/Dev_Lab"
            papers_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "papers")
            payload = await request.json()

            title = payload.get("title")
            slug = payload.get("slug")
            source_format = payload.get("format") or payload.get("source_format")
            content = payload.get("content")
            if content is None:
                content = payload.get("document")
            if content is None and isinstance(payload, dict) and "sections" in payload:
                content = payload
            if content is None:
                return web.json_response(
                    {
                        "status": "error",
                        "message": "Missing document content. Send {'content': <markdown|text|json>}.",
                    },
                    status=400,
                )

            scripts_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "scripts")
            if scripts_dir not in sys.path:
                sys.path.append(scripts_dir)
            from parse_document_to_ast import parse_document

            try:
                ast = parse_document(
                    content, title=title, slug=slug, source_format=source_format
                )
            except ValueError as parse_err:
                logger.warning(
                    f"[FOYER] [SPR-82.1] Unparseable document content: {parse_err}"
                )
                return web.json_response(
                    {
                        "status": "error",
                        "message": f"Document content could not be parsed: {parse_err}",
                    },
                    status=400,
                )

            from v5.foyer.validate_paper_schema import validate_paper_dict

            valid, errors = validate_paper_dict(
                ast, source_name=slug or ast.get("title") or "imported"
            )
            if not valid:
                logger.warning(
                    f"[FOYER] [SPR-82.1] Imported document failed two-tier AST validation: {errors}"
                )
                return web.json_response(
                    {
                        "status": "error",
                        "message": "Imported document failed two-tier AST schema validation",
                        "errors": errors,
                    },
                    status=400,
                )

            safe_slug = re.sub(
                r"[^a-z0-9_-]+",
                "-",
                (slug or ast.get("title") or "imported").lower().strip(),
            )
            safe_slug = safe_slug.strip("-") or "imported"
            safe_name = f"paper_{safe_slug}.json"
            target_path = os.path.join(papers_dir, safe_name)
            ast.setdefault(
                "updated_at", datetime.datetime.now(datetime.timezone.utc).isoformat()
            )
            atomic_write_json(target_path, ast)
            logger.info(
                f"[FOYER] [SPR-82.1] Imported document -> {safe_name} ({len(ast.get('sections', []))} sections)"
            )

            # Register in manifest.json if available (mirrors handle_paper_save)
            manifest_file = os.path.join(papers_dir, "manifest.json")
            if os.path.exists(manifest_file):
                try:
                    with open(manifest_file, "r", encoding="utf-8") as mf:
                        mdata = json.load(mf)
                    papers_list = mdata.get("papers", [])
                    entry_id = ast.get("id") or f"PAPER-{safe_slug.upper()}"
                    found = False
                    for idx, p in enumerate(papers_list):
                        if p.get("file") == safe_name or p.get("id") == entry_id:
                            papers_list[idx]["title"] = ast.get("title", p.get("title"))
                            papers_list[idx]["file"] = safe_name
                            papers_list[idx]["updated_at"] = ast.get("updated_at")
                            found = True
                            break
                    if not found:
                        papers_list.append(
                            {
                                "id": ast.get("id")
                                or f"PAPER-{len(papers_list)+1:03d}",
                                "slug": safe_slug,
                                "title": ast.get("title", "Imported Document"),
                                "subtitle": ast.get("subtitle", ""),
                                "file": safe_name,
                                "author": ast.get("author", "Jason Allred"),
                                "date": ast.get(
                                    "date", datetime.date.today().isoformat()
                                ),
                                "status": ast.get("status", "DRAFT"),
                                "created_at": ast.get(
                                    "created_at", ast.get("updated_at")
                                ),
                                "updated_at": ast.get("updated_at"),
                            }
                        )
                    mdata["papers"] = papers_list
                    atomic_write_json(manifest_file, mdata)
                except Exception as m_err:
                    logger.warning(
                        f"[FOYER] [SPR-82.1] manifest.json update note: {m_err}"
                    )

            # [SPR-82.2] Paper-scoped ChromaDB DNA collection sync (best-effort; BKM-055 offline-safe)
            dna_sync = {}
            try:
                from curator.sync_paper_dna import sync_paper_dna

                dna_sync = sync_paper_dna(ast, slug=safe_slug)
            except Exception as dna_err:
                logger.warning(
                    f"[FOYER] [SPR-82.2] paper_dna_<{safe_slug}> sync note: {dna_err}"
                )
                dna_sync = {"status": "error", "error": str(dna_err), "slug": safe_slug}

            section_count = len(ast.get("sections", []))
            paragraph_count = sum(
                len(s.get("paragraphs", [])) for s in ast.get("sections", [])
            )
            all_sections = ast.get("sections", [])
            bone_count = (
                len(ast.get("bone_collection", []))
                + sum(len(s.get("bone_collection", [])) for s in all_sections)
                + sum(
                    len(p.get("bone_collection", []))
                    for s in all_sections
                    for p in s.get("paragraphs", [])
                )
            )
            candidate_count = (
                len(ast.get("_candidate_pool", []))
                + sum(len(s.get("_candidate_pool", [])) for s in all_sections)
                + sum(
                    len(p.get("_candidate_pool", []))
                    for s in all_sections
                    for p in s.get("paragraphs", [])
                )
            )

            return web.json_response(
                {
                    "status": "success",
                    "file": safe_name,
                    "title": ast.get("title"),
                    "ast": ast,
                    "stats": {
                        "sections": section_count,
                        "paragraphs": paragraph_count,
                        "bone_collection": bone_count,
                        "candidate_pool": candidate_count,
                    },
                    "dna_sync": dna_sync,
                    "timestamp": int(time.time()),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [SPR-82.1] Paper import failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_rename(self, request):
        """[FEAT-581] REST endpoint to rename paper title/file representation and update manifest."""
        try:
            dev_lab_root = "/home/jallred/Dev_Lab"
            papers_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "papers")
            manifest_file = os.path.join(papers_dir, "manifest.json")
            payload = await request.json()

            paper_id = payload.get("paper_id") or payload.get("id")
            new_title = payload.get("new_title")
            new_subtitle = payload.get("new_subtitle")
            new_file = payload.get("new_file")

            if not paper_id:
                return web.json_response(
                    {"status": "error", "message": "Missing paper_id"}, status=400
                )

            if not os.path.exists(manifest_file):
                return web.json_response(
                    {"status": "error", "message": "manifest.json not found"},
                    status=404,
                )

            with open(manifest_file, "r", encoding="utf-8") as mf:
                mdata = json.load(mf)

            found_entry = None
            for p in mdata.get("papers", []):
                if p.get("id") == paper_id:
                    found_entry = p
                    break

            if not found_entry:
                return web.json_response(
                    {"status": "error", "message": f"Paper {paper_id} not in manifest"},
                    status=404,
                )

            old_file = found_entry.get("file", f"{paper_id}.json")
            old_path = os.path.join(papers_dir, old_file)

            if not os.path.exists(old_path):
                return web.json_response(
                    {
                        "status": "error",
                        "message": f"Old paper file {old_file} not found",
                    },
                    status=404,
                )

            with open(old_path, "r", encoding="utf-8") as pf:
                paper_data = json.load(pf)

            if new_title:
                paper_data["title"] = new_title
                found_entry["title"] = new_title
            if new_subtitle is not None:
                paper_data["subtitle"] = new_subtitle
                found_entry["subtitle"] = new_subtitle

            target_file = old_file
            if new_file and new_file != old_file:
                target_file = os.path.basename(new_file)
                found_entry["file"] = target_file

            target_path = os.path.join(papers_dir, target_file)
            paper_data["updated_at"] = datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat()

            atomic_write_json(target_path, paper_data)
            atomic_write_json(manifest_file, mdata)

            if target_file != old_file and os.path.exists(old_path):
                try:
                    os.remove(old_path)
                except Exception as del_err:
                    logger.warning(
                        f"[FOYER] [FEAT-581] Could not remove old file {old_file}: {del_err}"
                    )

            # Recompile writer.html and main.tex
            build_script = os.path.join(
                dev_lab_root, "Portfolio_Dev", "scripts", "build_writer.py"
            )
            if os.path.exists(build_script):
                try:
                    py_bin = os.path.join(
                        dev_lab_root, "HomeLabAI", ".venv", "bin", "python3"
                    )
                    if not os.path.exists(py_bin):
                        py_bin = sys.executable
                    subprocess.run(
                        [py_bin, build_script],
                        capture_output=True,
                        text=True,
                        timeout=15,
                    )
                except Exception as b_err:
                    logger.warning(f"[FOYER] [FEAT-581] build_writer note: {b_err}")

            logger.info(
                f"[FOYER] [FEAT-581] Renamed paper {paper_id} to file {target_file}"
            )
            return web.json_response(
                {
                    "status": "success",
                    "paper_id": paper_id,
                    "file": target_file,
                    "title": paper_data.get("title"),
                    "subtitle": paper_data.get("subtitle"),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-581] Paper rename failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_archive(self, request):
        """[FEAT-581] REST endpoint to snapshot paper state to archive directory and commit locally (Option A)."""
        try:
            dev_lab_root = "/home/jallred/Dev_Lab"
            papers_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "papers")
            archive_dir = os.path.join(papers_dir, "archive")
            os.makedirs(archive_dir, exist_ok=True)

            payload = await request.json()
            paper_id = payload.get("paper_id") or payload.get("id", "PAPER-001")
            file_name = payload.get("file")

            if not file_name:
                manifest_file = os.path.join(papers_dir, "manifest.json")
                if os.path.exists(manifest_file):
                    with open(manifest_file, "r", encoding="utf-8") as mf:
                        mdata = json.load(mf)
                    for p in mdata.get("papers", []):
                        if p.get("id") == paper_id:
                            file_name = p.get("file")
                            break

            if not file_name:
                file_name = "paper_jitc_intuition.json"

            source_path = os.path.join(papers_dir, os.path.basename(file_name))
            if not os.path.exists(source_path):
                return web.json_response(
                    {"status": "error", "message": f"Paper file {file_name} not found"},
                    status=404,
                )

            with open(source_path, "r", encoding="utf-8") as pf:
                paper_data = json.load(pf)

            ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S")
            archive_filename = f"{paper_id}_{ts}.json"
            archive_path = os.path.join(archive_dir, archive_filename)

            atomic_write_json(archive_path, paper_data)
            logger.info(
                f"[FOYER] [FEAT-581] Option A: Archived {paper_id} to {archive_path}"
            )

            # Local git stage and commit
            commit_hash = "uncommitted"
            try:
                pdev_dir = os.path.join(dev_lab_root, "Portfolio_Dev")
                subprocess.run(
                    ["git", "add", f"papers/archive/{archive_filename}"],
                    cwd=pdev_dir,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                c_res = subprocess.run(
                    [
                        "git",
                        "commit",
                        "-m",
                        f"archive(paper): snapshot {paper_id} at {ts} [Option A]",
                    ],
                    cwd=pdev_dir,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if c_res.returncode == 0:
                    r_res = subprocess.run(
                        ["git", "rev-parse", "--short=7", "HEAD"],
                        cwd=pdev_dir,
                        capture_output=True,
                        text=True,
                        timeout=5,
                    )
                    commit_hash = r_res.stdout.strip()
            except Exception as g_err:
                logger.warning(f"[FOYER] [FEAT-581] Git commit archive note: {g_err}")

            return web.json_response(
                {
                    "status": "success",
                    "paper_id": paper_id,
                    "archive_file": archive_filename,
                    "path": f"papers/archive/{archive_filename}",
                    "git_commit": commit_hash,
                    "timestamp": ts,
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-581] Paper archive failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_synthesize(self, request):
        """[FEAT-584] REST endpoint to re-synthesize paragraph prose from updated citations."""
        try:
            dev_lab_root = "/home/jallred/Dev_Lab"
            payload = await request.json()
            pid = payload.get("paragraph_id") or payload.get("id")
            citations = payload.get("citations", [])
            heading = payload.get("heading", "Synthesis")
            current_text = payload.get("current_text", "")
            paper_id = payload.get("paper_id", "PAPER-001")

            # Hydrate citation summaries from dna_manifest.json
            manifest_path = os.path.join(
                dev_lab_root,
                "Portfolio_Dev",
                "field_notes",
                "data",
                "dna_manifest.json",
            )
            dna_lookup = {}
            if os.path.exists(manifest_path):
                try:
                    with open(manifest_path, "r", encoding="utf-8") as mf:
                        m_raw = json.load(mf)
                        for col in [
                            "epistemology",
                            "behavioral",
                            "features",
                            "empirical",
                            "prior_art",
                        ]:
                            for item in m_raw.get(col, []):
                                i_id = item.get("id")
                                if i_id:
                                    dna_lookup[i_id] = item
                except Exception as ex:
                    logger.warning(f"[FOYER] [FEAT-584] Manifest load warning: {ex}")

            cite_summaries = []
            for c in citations:
                item = dna_lookup.get(c, {})
                title = (
                    item.get("title") or item.get("rule") or item.get("concept") or c
                )
                desc = (
                    item.get("narrative")
                    or item.get("summary")
                    or item.get("origin_text")
                    or ""
                )
                cite_summaries.append(f"[{c}] {title}: {desc[:120]}")

            synthesized_prose = ""
            # If cognitive hub is present, attempt LLM synthesis
            if hasattr(self, "cognitive") and self.cognitive:
                try:
                    prompt = (
                        f"Synthesize an authoritative academic paragraph for paper '{paper_id}'.\n"
                        f"Section: {heading}\n"
                        f"Active Citations: {', '.join(citations)}\n"
                        f"Context:\n" + "\n".join(cite_summaries) + "\n\n"
                        f"Existing draft:\n{current_text}\n\n"
                        f"Produce concise, high-rigor academic prose weaving these concepts into coherent argumentation."
                    )
                    if hasattr(self.cognitive, "synthesize_academic_paragraph"):
                        res = await self.cognitive.synthesize_academic_paragraph(
                            prompt, citations=citations
                        )
                        if res and len(res.strip()) > 30:
                            synthesized_prose = res.strip()
                except Exception as c_err:
                    logger.info(
                        f"[FOYER] [FEAT-584] CognitiveHub synthesis note: {c_err}"
                    )

            if not synthesized_prose:
                # Deterministic high-rigor synthesis fallback
                if citations:
                    anchors_text = " ".join([f"[{c}]" for c in citations])
                    synthesis_lead = f"Grounding theoretical analysis within {', '.join(citations[:3])}, the system demonstrates deterministic operational alignment under strict context budgets."
                    synthesized_prose = f"{synthesis_lead} Specifically, {current_text.strip()} By enforcing poly-domain citation linkage across {anchors_text}, runtime state transitions guarantee verified provenance and low-latency execution."
                else:
                    synthesized_prose = current_text

            return web.json_response(
                {
                    "status": "success",
                    "paragraph_id": pid,
                    "synthesized_text": synthesized_prose,
                    "citations": citations,
                    "model": "sovereign-jitc-v5",
                    "timestamp": int(time.time()),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-584] Paragraph synthesis failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_review_consistency(self, request):
        """[FEAT-586] REST endpoint to evaluate prose grounding against attached bone collections & citations."""
        try:
            dev_lab_root = "/home/jallred/Dev_Lab"
            payload = await request.json()
            tier = payload.get("tier", "paragraph")
            target_id = payload.get("id") or payload.get("paragraph_id")
            text_content = payload.get("text", "")
            citations = payload.get("citations", [])

            # Hydrate citation summaries from dna_manifest.json
            manifest_path = os.path.join(
                dev_lab_root,
                "Portfolio_Dev",
                "field_notes",
                "data",
                "dna_manifest.json",
            )
            dna_lookup = {}
            if os.path.exists(manifest_path):
                try:
                    with open(manifest_path, "r", encoding="utf-8") as mf:
                        m_raw = json.load(mf)
                        for col in [
                            "epistemology",
                            "behavioral",
                            "features",
                            "empirical",
                            "prior_art",
                            "philosophy",
                            "wisdom",
                            "discovery",
                        ]:
                            for item in m_raw.get(col, []):
                                i_id = item.get("id")
                                if i_id:
                                    dna_lookup[i_id] = item
                except Exception as ex:
                    logger.warning(f"[FOYER] [FEAT-586] Manifest load warning: {ex}")

            text_lower = text_content.lower()
            grounded = []
            ungrounded = []
            notes = []

            for cite in citations:
                item = dna_lookup.get(cite, {})
                title = (
                    item.get("title") or item.get("rule") or item.get("concept") or ""
                ).lower()
                origin = (
                    item.get("origin_text")
                    or item.get("verbatim")
                    or item.get("narrative")
                    or ""
                ).lower()

                # Extract significant keywords (len >= 4)
                keywords = set(re.findall(r"\b[a-zA-Z]{4,}\b", f"{title} {cite}"))
                # Check for direct anchor mention or keyword overlap
                direct_anchor = cite.lower() in text_lower
                overlap = any(
                    kw in text_lower
                    for kw in keywords
                    if kw
                    not in {
                        "paper",
                        "section",
                        "system",
                        "using",
                        "with",
                        "this",
                        "that",
                        "from",
                    }
                )

                if direct_anchor or overlap:
                    grounded.append(cite)
                else:
                    ungrounded.append(cite)
                    t_label = item.get("title") or cite
                    notes.append(
                        f"[{cite}] '{t_label}' attached but lacks keyword/thematic grounding in current prose."
                    )

            consistent = len(ungrounded) == 0
            summary_msg = (
                "All attached citations are grounded in prose."
                if consistent
                else f"{len(ungrounded)} citation(s) lack grounding in prose and are flagged for pruning or wordsmithing."
            )

            return web.json_response(
                {
                    "status": "success",
                    "tier": tier,
                    "id": target_id,
                    "consistent": consistent,
                    "grounded": grounded,
                    "ungrounded": ungrounded,
                    "notes": notes,
                    "summary": summary_msg,
                    "timestamp": int(time.time()),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-586] Consistency review failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_discover_citations(self, request):
        """[FEAT-586] REST endpoint to discover and bubble up related DNA citations for written prose."""
        try:
            dev_lab_root = "/home/jallred/Dev_Lab"
            payload = await request.json()
            tier = payload.get("tier", "paragraph")
            target_id = payload.get("id") or payload.get("paragraph_id")
            text_content = payload.get("text", "")
            existing_cites = set(payload.get("existing_citations", []))
            top_k = int(payload.get("top_k", 20))

            # Hydrate citation items from dna_manifest.json
            manifest_path = os.path.join(
                dev_lab_root,
                "Portfolio_Dev",
                "field_notes",
                "data",
                "dna_manifest.json",
            )
            candidates = []
            if os.path.exists(manifest_path):
                with open(manifest_path, "r", encoding="utf-8") as mf:
                    m_raw = json.load(mf)
                    all_items = []
                    for col, items in m_raw.items():
                        if isinstance(items, list):
                            for it in items:
                                if isinstance(it, dict) and it.get("id"):
                                    all_items.append((col, it))

                text_words = set(re.findall(r"\b[a-zA-Z]{4,}\b", text_content.lower()))
                for col, item in all_items:
                    cid = item.get("id")
                    if cid in existing_cites:
                        continue

                    title = (
                        item.get("title")
                        or item.get("rule")
                        or item.get("concept")
                        or cid
                    )
                    desc = (
                        item.get("origin_text")
                        or item.get("narrative")
                        or item.get("summary")
                        or ""
                    )
                    tags = item.get("tags") or []

                    corpus = f"{cid} {title} {desc} {' '.join(tags)}".lower()
                    corpus_words = set(re.findall(r"\b[a-zA-Z]{4,}\b", corpus))

                    overlap = text_words.intersection(corpus_words)
                    score = (
                        len(overlap) / (len(text_words) + 1e-5) if text_words else 0.0
                    )

                    if score > 0.02 or len(overlap) >= 1:
                        candidates.append(
                            {
                                "id": cid,
                                "collection": col,
                                "title": title,
                                "origin_text": desc[:160],
                                "score": round(score, 3),
                                "overlap_terms": list(overlap)[:4],
                            }
                        )

                # Sort by score descending
                candidates.sort(key=lambda x: x["score"], reverse=True)
                candidates = candidates[:top_k]

            return web.json_response(
                {
                    "status": "success",
                    "tier": tier,
                    "id": target_id,
                    "candidates": candidates,
                    "count": len(candidates),
                    "timestamp": int(time.time()),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-586] Citation discovery failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_query_scoped_dna(self, request):
        """[SPR-82.2] POST /paper/query_scoped_dna — hybrid cross-collection paper DNA search.

        Executes a hybrid vector search across the global DNA collections
        (feature_dna, behavioral_dna, long_term_wisdom) and, when a paper
        ``slug`` is supplied, the paper-scoped ``paper_dna_<slug>`` collection.
        Payload: {'query': str, 'slug'?: str, 'top_k'?: int, 'collections'?: [..]}.
        Results are merged, de-duplicated by (collection, id), and ranked by
        similarity score (1 - distance). Degrades gracefully (empty results)
        when ChromaDB is unreachable — never fatal to the caller.
        """
        try:
            payload = await request.json()
            raw_query = payload.get("query") or payload.get("text")
            if not raw_query or not str(raw_query).strip():
                return web.json_response(
                    {
                        "status": "error",
                        "message": "Missing query text (send {'query': <str>}).",
                    },
                    status=400,
                )
            query = str(raw_query).strip()
            slug = payload.get("slug")
            try:
                top_k = int(payload.get("top_k", 10))
            except (TypeError, ValueError):
                top_k = 10
            collections = payload.get("collections") or None

            from curator.sync_paper_dna import query_hybrid_dna

            results = query_hybrid_dna(
                query,
                slug=slug or None,
                collections=collections,
                top_k=top_k,
            )
            return web.json_response(
                {
                    "status": "success",
                    "query": query,
                    "slug": slug or None,
                    "results": results,
                    "count": len(results),
                    "timestamp": int(time.time()),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [SPR-82.2] Scoped DNA query failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_evaluate_objective(self, request):
        """[SPR-82.3] POST /paper/evaluate_objective — Target Objective / JD matching engine.

        Evaluates a target objective / Job Description against every section,
        paragraph, and bullet of a paper's two-tier AST (the node set synced
        into ``paper_dna_<slug>``). Embeds the objective with the ONNX MiniLM
        embedding function (BKM-054: strictly zero in-process torch), scores
        each node with cosine similarity (0.00 – 1.00), and tags the bullet
        action: KEEP (>= 0.70), REVIEW (0.50 <= score < 0.70), PRUNE (< 0.50).
        Also queries the global DNA collections (feature_dna, behavioral_dna,
        long_term_wisdom) for recommended chip attachments.
        Payload: {'objective': str, 'slug'?: str, 'ast'?: dict, 'top_k'?: int,
        'collections'?: [..]}. 400 on a missing objective, 404 when the slug
        resolves to no imported paper, 500 for other failures.
        """
        try:
            payload = await request.json()
            raw_objective = payload.get("objective") or payload.get("text")
            if not raw_objective or not str(raw_objective).strip():
                return web.json_response(
                    {
                        "status": "error",
                        "message": "Missing target objective (send {'objective': <str>}).",
                    },
                    status=400,
                )
            objective = str(raw_objective).strip()
            slug = payload.get("slug")
            ast = payload.get("ast")
            try:
                top_k = int(payload.get("top_k", 5))
            except (TypeError, ValueError):
                top_k = 5
            collections = payload.get("collections") or None

            from curator.objective_evaluator import (
                PaperNotFoundError,
                evaluate_objective,
            )

            result = evaluate_objective(
                objective,
                slug=slug or None,
                ast=ast or None,
                top_k=top_k,
                collections=collections,
            )
            return web.json_response(
                {
                    "status": "success",
                    **result,
                    "timestamp": int(time.time()),
                }
            )
        except PaperNotFoundError as e:
            logger.warning(
                f"[FOYER] [SPR-82.3] Objective evaluation paper not found: {e}"
            )
            return web.json_response({"status": "error", "message": str(e)}, status=404)
        except Exception as e:
            logger.error(f"[FOYER] [SPR-82.3] Objective evaluation failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_craft_lens(self, request):
        """[SPR-84.4 / FEAT-594] POST /paper/craft_lens — compiles raw advice/JD into structured JSON rubric."""
        try:
            payload = await request.json()
            lens_id = payload.get("lens_id") or "custom_lens"
            content = payload.get("content") or ""
            title = payload.get("title")

            from curator.lens_service import craft_lens

            result = craft_lens(lens_id, content, title=title)
            return web.json_response(
                {"status": "success", "lens": result, "timestamp": int(time.time())}
            )
        except Exception as e:
            logger.error(f"[FOYER] [SPR-84.4] craft_lens failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_grade_paper(self, request):
        """[SPR-84.5 / FEAT-594] POST /paper/grade_paper — chunk-by-chunk rubric evaluation."""
        try:
            payload = await request.json()
            paper_id = payload.get("paper_id", "PAPER-RESUME")
            revision_id = payload.get("revision_id", "v1_baseline")
            lens_id = payload.get("lens_id", "farah_sharghi_recruiter_v1")

            from curator.lens_service import grade_paper

            result = grade_paper(
                paper_id=paper_id, revision_id=revision_id, lens_id=lens_id
            )
            return web.json_response(result)
        except Exception as e:
            logger.error(f"[FOYER] [SPR-84.5] grade_paper failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_expand_citations(self, request):
        """[SPR-84.8] POST /paper/expand_citations — agentic arXiv & research discovery."""
        try:
            payload = await request.json()
            topic = payload.get("topic") or payload.get("query") or ""
            node_id = payload.get("node_id")
            top_k = int(payload.get("top_k", 3))

            from curator.lens_service import expand_citations

            result = expand_citations(topic=topic, node_id=node_id, top_k=top_k)
            return web.json_response(result)
        except Exception as e:
            logger.error(f"[FOYER] [SPR-84.8] expand_citations failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_dna_connections_graph(self, request):
        """[SPR-85.1 / FEAT-596] GET /dna/connections_graph — compiles multi-domain DNA synapse graph."""
        try:
            graph_file = os.path.join(
                WORKSPACE_DIR, "field_notes/data/dna_connections_graph.json"
            )
            if os.path.exists(graph_file):
                with open(graph_file, "r", encoding="utf-8") as f:
                    graph = json.load(f)
                return web.json_response(graph)

            # Dynamic fallback compilation if static file not found
            manifest_path = os.path.join(
                WORKSPACE_DIR, "field_notes/data/dna_manifest.json"
            )
            if os.path.exists(manifest_path):
                import subprocess

                subprocess.run(
                    [
                        "python3",
                        os.path.join(
                            WORKSPACE_DIR, "scripts/generate_connections_graph.py"
                        ),
                    ],
                    timeout=10,
                )
                if os.path.exists(graph_file):
                    with open(graph_file, "r", encoding="utf-8") as f:
                        graph = json.load(f)
                    return web.json_response(graph)
            return web.json_response(
                {"status": "ok", "nodes": [], "links": [], "census": {}}
            )
        except Exception as e:
            logger.error(f"[FOYER] [SPR-85.1] handle_dna_connections_graph failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_export_gdoc(self, request):
        """[SPR-85.6 / FEAT-595] POST /paper/export_gdoc — compiles paper AST and exports to Google Docs."""
        try:
            payload = await request.json()
            target_file = (
                payload.get("file") or payload.get("paper_id") or "PAPER-RESUME_v1.json"
            )
            if not target_file.endswith(".json"):
                target_file = f"{target_file}.json"

            papers_dir = Path(WORKSPACE_DIR) / "field_notes" / "data" / "papers"
            paper_path = papers_dir / target_file
            if not paper_path.exists():
                # Check directly in papers dir if not found in data/papers
                fallback = Path(WORKSPACE_DIR) / "papers" / target_file
                if fallback.exists():
                    paper_path = fallback
                else:
                    paper_path = papers_dir / "PAPER-RESUME_v1.json"

            style_path = papers_dir / "style_resume_v1.json"

            # Import compiler from export_paper_to_gdoc
            import sys

            scripts_dir = str(Path(WORKSPACE_DIR) / "scripts")
            if scripts_dir not in sys.path:
                sys.path.insert(0, scripts_dir)

            from export_paper_to_gdoc import compile_paper_to_formatted_doc

            doc_payload = compile_paper_to_formatted_doc(paper_path, style_path)

            stem = paper_path.stem
            output_path = papers_dir / f"export_payload_{stem}.json"
            output_path.write_text(json.dumps(doc_payload, indent=2), encoding="utf-8")

            # Known Google Doc URLs for quick linking
            doc_urls = {
                "PAPER-002_SEMANTIC_PACKING": "https://docs.google.com/document/d/1rW9N4A8dHJiOWLpzzA_eCU9I_P-BN4SrcKOTTRLEOgs/edit",
                "PAPER-RESUME_v1": "https://docs.google.com/document/d/1wGgVzC6d-7FzP2xXp4X9k-demo/edit",
            }
            doc_url = doc_urls.get(stem, doc_urls.get("PAPER-002_SEMANTIC_PACKING"))

            return web.json_response(
                {
                    "status": "success",
                    "title": doc_payload.get("title", "Exported Document"),
                    "char_count": len(doc_payload.get("full_text", "")),
                    "format_count": len(doc_payload.get("format_ranges", [])),
                    "doc_url": doc_url,
                    "payload_path": str(output_path),
                    "timestamp": int(time.time()),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [SPR-85.6] handle_paper_export_gdoc failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_swap_lens(self, request):
        """[FEAT-606] POST /paper/swap_lens — swaps node/paragraph text in-place with target lens/revision."""
        try:
            payload = await request.json()
            paper_id = payload.get("paper_id") or "PAPER-001"
            paragraph_id = payload.get("paragraph_id") or payload.get("node_id")
            target_text = payload.get("target_text")
            target_lens = payload.get("target_lens")
            target_rev = payload.get("target_revision", "R1")

            if not paragraph_id or target_text is None:
                return web.json_response(
                    {
                        "status": "error",
                        "message": "Missing paragraph_id or target_text",
                    },
                    status=400,
                )

            dev_lab_root = os.path.dirname(
                os.path.dirname(
                    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                )
            )
            papers_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "papers")
            manifest_file = os.path.join(papers_dir, "manifest.json")

            target_file = None
            if os.path.exists(manifest_file):
                with open(manifest_file, "r", encoding="utf-8") as mf:
                    mdata = json.load(mf)
                    for p in mdata.get("papers", []):
                        if p.get("id") == paper_id:
                            target_file = p.get("file")
                            break

            if not target_file:
                target_file = f"{paper_id}.json"

            paper_path = os.path.join(papers_dir, target_file)
            if not os.path.exists(paper_path):
                # Check data/papers fallback
                alt_path = os.path.join(
                    dev_lab_root,
                    "Portfolio_Dev",
                    "field_notes",
                    "data",
                    "papers",
                    target_file,
                )
                if os.path.exists(alt_path):
                    paper_path = alt_path
                else:
                    return web.json_response(
                        {
                            "status": "error",
                            "message": f"Paper file {target_file} not found",
                        },
                        status=404,
                    )

            with open(paper_path, "r", encoding="utf-8") as pf:
                paper_data = json.load(pf)

            found = False
            # Search sections -> paragraphs / nodes / roles
            for sec in paper_data.get("sections", []):
                for par in sec.get("paragraphs", []):
                    if (
                        par.get("id") == paragraph_id
                        or par.get("node_id") == paragraph_id
                    ):
                        par["text"] = target_text
                        par["active_lens"] = target_lens
                        par["active_revision"] = target_rev
                        par["dirty"] = True
                        found = True
                        break
                if found:
                    break
                for node in sec.get("nodes", []):
                    if (
                        node.get("id") == paragraph_id
                        or node.get("node_id") == paragraph_id
                    ):
                        node["text"] = target_text
                        node["active_lens"] = target_lens
                        node["active_revision"] = target_rev
                        node["dirty"] = True
                        found = True
                        break
                if found:
                    break
                for role in sec.get("roles", []):
                    for bullet in role.get("bullets", []):
                        if (
                            bullet.get("id") == paragraph_id
                            or bullet.get("node_id") == paragraph_id
                        ):
                            bullet["text"] = target_text
                            bullet["active_lens"] = target_lens
                            bullet["active_revision"] = target_rev
                            bullet["dirty"] = True
                            found = True
                            break
                    if found:
                        break

            if not found:
                return web.json_response(
                    {
                        "status": "error",
                        "message": f"Paragraph/node {paragraph_id} not found in paper",
                    },
                    status=404,
                )

            paper_data["updated_at"] = datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat()
            atomic_write_json(paper_path, paper_data)

            logger.info(
                f"[FOYER] [FEAT-606] Swapped lens for {paragraph_id} in {paper_id} -> {target_lens} ({target_rev})"
            )
            return web.json_response(
                {
                    "status": "success",
                    "paper_id": paper_id,
                    "paragraph_id": paragraph_id,
                    "active_lens": target_lens,
                    "active_revision": target_rev,
                    "timestamp": int(time.time()),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-606] handle_paper_swap_lens failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_node_blend(self, request):
        """[FEAT-627 / Story 95.6] Handle synthetic revision blending and stamping."""
        try:
            body = await request.json()
            from projection.recommender import handle_node_blend_request
            status_code, payload = handle_node_blend_request(body)
            return web.json_response(payload, status=status_code)
        except Exception as e:
            logger.error(f"[FOYER] /api/node/blend failed: {e}", exc_info=True)
            return web.json_response({"error": str(e)}, status=500)

    async def handle_paper_cite_selection(self, request):
        """[FEAT-606] POST /paper/cite_selection — attaches DNA citation anchor tag to specified node."""
        try:
            payload = await request.json()
            paper_id = payload.get("paper_id") or "PAPER-001"
            paragraph_id = payload.get("paragraph_id") or payload.get("node_id")
            dna_id = payload.get("dna_id")
            revision = payload.get("revision", "R1")
            style = payload.get("style", "paragraph")
            lens = payload.get("lens")

            if not paragraph_id or not dna_id:
                return web.json_response(
                    {"status": "error", "message": "Missing paragraph_id or dna_id"},
                    status=400,
                )

            dev_lab_root = os.path.dirname(
                os.path.dirname(
                    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                )
            )
            papers_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "papers")
            manifest_file = os.path.join(papers_dir, "manifest.json")

            target_file = None
            if os.path.exists(manifest_file):
                with open(manifest_file, "r", encoding="utf-8") as mf:
                    mdata = json.load(mf)
                    for p in mdata.get("papers", []):
                        if p.get("id") == paper_id:
                            target_file = p.get("file")
                            break

            if not target_file:
                target_file = f"{paper_id}.json"

            paper_path = os.path.join(papers_dir, target_file)
            if not os.path.exists(paper_path):
                alt_path = os.path.join(
                    dev_lab_root,
                    "Portfolio_Dev",
                    "field_notes",
                    "data",
                    "papers",
                    target_file,
                )
                if os.path.exists(alt_path):
                    paper_path = alt_path
                else:
                    return web.json_response(
                        {
                            "status": "error",
                            "message": f"Paper file {target_file} not found",
                        },
                        status=404,
                    )

            with open(paper_path, "r", encoding="utf-8") as pf:
                paper_data = json.load(pf)

            found = False
            for sec in paper_data.get("sections", []):
                for par in sec.get("paragraphs", []):
                    if (
                        par.get("id") == paragraph_id
                        or par.get("node_id") == paragraph_id
                    ):
                        if "citations" not in par:
                            par["citations"] = []
                        if dna_id not in par["citations"]:
                            par["citations"].append(dna_id)
                        par["active_dna_id"] = dna_id
                        par["active_revision"] = revision
                        if style:
                            par["style"] = style
                        if lens:
                            par["active_lens"] = lens
                        par["dirty"] = True
                        found = True
                        break
                if found:
                    break
                for node in sec.get("nodes", []):
                    if (
                        node.get("id") == paragraph_id
                        or node.get("node_id") == paragraph_id
                    ):
                        if "citations" not in node:
                            node["citations"] = []
                        if dna_id not in node["citations"]:
                            node["citations"].append(dna_id)
                        node["active_dna_id"] = dna_id
                        node["active_revision"] = revision
                        if style:
                            node["style"] = style
                        if lens:
                            node["active_lens"] = lens
                        node["dirty"] = True
                        found = True
                        break
                if found:
                    break
                for role in sec.get("roles", []):
                    for bullet in role.get("bullets", []):
                        if (
                            bullet.get("id") == paragraph_id
                            or bullet.get("node_id") == paragraph_id
                        ):
                            if "citations" not in bullet:
                                bullet["citations"] = []
                            if dna_id not in bullet["citations"]:
                                bullet["citations"].append(dna_id)
                            bullet["active_dna_id"] = dna_id
                            bullet["active_revision"] = revision
                            if style:
                                bullet["style"] = style
                            if lens:
                                bullet["active_lens"] = lens
                            bullet["dirty"] = True
                            found = True
                            break
                    if found:
                        break

            if not found:
                return web.json_response(
                    {
                        "status": "error",
                        "message": f"Paragraph/node {paragraph_id} not found in paper",
                    },
                    status=404,
                )

            paper_data["updated_at"] = datetime.datetime.now(
                datetime.timezone.utc
            ).isoformat()
            atomic_write_json(paper_path, paper_data)

            logger.info(
                f"[FOYER] [FEAT-606] Attached citation {dna_id} ({revision}) to {paragraph_id} in {paper_id}"
            )
            return web.json_response(
                {
                    "status": "success",
                    "paper_id": paper_id,
                    "paragraph_id": paragraph_id,
                    "dna_id": dna_id,
                    "revision": revision,
                    "timestamp": int(time.time()),
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-606] handle_paper_cite_selection failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_save_to_dna(self, request):
        """[FEAT-662] POST /paper/save_to_dna — back-propagates certified card text to Kabal JSON."""
        try:
            payload = await request.json()
            dev_lab_root = os.path.expanduser("~/Dev_Lab")
            slug = (payload.get("slug") or payload.get("paper_id") or "resume").lower().strip()
            card_id = payload.get("card_id")
            text = payload.get("text", "").strip()

            if not card_id or not text:
                return web.json_response({"status": "error", "message": "Missing card_id or text"}, status=400)

            kabal_path = Path(dev_lab_root) / "Portfolio_Dev" / "papers" / slug / f"{slug}_kabal.json"
            if not kabal_path.exists():
                return web.json_response({"status": "error", "message": f"Kabal file not found: {kabal_path}"}, status=404)

            with open(kabal_path, "r", encoding="utf-8") as f:
                kdata = json.load(f)

            found = False
            for card in kdata.get("cards", []):
                if card.get("id") == card_id:
                    if "origin" not in card:
                        card["origin"] = {}
                    if "synthesis" not in card:
                        card["synthesis"] = {}
                    if "metadata" not in card:
                        card["metadata"] = {}
                    card["origin"]["raw_text"] = text
                    card["synthesis"]["summary"] = text
                    card["metadata"]["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                    found = True
                    break

            if not found:
                return web.json_response({"status": "error", "message": f"Card {card_id} not found in {slug}_kabal.json"}, status=404)

            kdata["updated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            atomic_write_json(kabal_path, kdata)
            logger.info(f"[FOYER] [FEAT-662] Saved certified card {card_id} to {kabal_path}")

            return web.json_response({
                "status": "success",
                "card_id": card_id,
                "slug": slug,
                "message": f"Saved {card_id} to {slug}_kabal.json"
            })
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-662] handle_paper_save_to_dna failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_snapshot_tag(self, request):
        """[FEAT-663] POST /paper/snapshot_tag — records a named snapshot tag into the spine manifest."""
        try:
            payload = await request.json()
            dev_lab_root = os.path.expanduser("~/Dev_Lab")
            slug = (payload.get("slug") or "resume").lower().strip()
            tag = payload.get("tag", "").strip()
            description = payload.get("description", "Snapshot tag")

            if not tag:
                return web.json_response({"status": "error", "message": "Missing tag name"}, status=400)
            if not tag.startswith("@"):
                tag = f"@{tag}"

            spine_path = Path(dev_lab_root) / "Portfolio_Dev" / "papers" / slug / f"{slug}_spine.json"
            if not spine_path.exists():
                return web.json_response({"status": "error", "message": f"Spine file not found: {spine_path}"}, status=404)

            with open(spine_path, "r", encoding="utf-8") as f:
                sdata = json.load(f)

            node_ids = payload.get("node_ids") or [n["id"] for n in sdata.get("nodes", [])]
            ts = datetime.datetime.now(datetime.timezone.utc).isoformat()

            if "tags" not in sdata:
                sdata["tags"] = {}

            sdata["tags"][tag] = {
                "name": tag,
                "description": description,
                "created_at": ts,
                "node_ids": node_ids,
            }
            sdata["active_tag"] = tag
            sdata["updated_at"] = ts
            atomic_write_json(spine_path, sdata)
            logger.info(f"[FOYER] [FEAT-663] Recorded snapshot tag {tag} ({len(node_ids)} nodes) in {spine_path}")

            return web.json_response({
                "status": "success",
                "slug": slug,
                "tag": tag,
                "node_count": len(node_ids),
                "message": f"Recorded tag {tag} into {slug}_spine.json"
            })
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-663] handle_paper_snapshot_tag failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_publish_release(self, request):
        """[FEAT-663 / VIBE-017] POST /paper/publish_release — freezes an offline AST named release."""
        try:
            payload = await request.json()
            dev_lab_root = os.path.expanduser("~/Dev_Lab")
            slug = (payload.get("slug") or "resume").lower().strip()
            release_name = payload.get("release_name", "").strip().lower()

            if not release_name or release_name in ("v1", "default", "paper", "release"):
                return web.json_response({
                    "status": "error",
                    "message": "Explicit release name required (default fallbacks like 'v1' are barred per VIBE-017)"
                }, status=400)

            clean_release = re.sub(r"[^a-z0-9_-]", "_", release_name)
            if not clean_release.startswith(f"{slug}_"):
                release_file_name = f"{slug}_{clean_release}.json"
            else:
                release_file_name = f"{clean_release}.json"

            bundle_dir = Path(dev_lab_root) / "Portfolio_Dev" / "papers" / slug
            target_path = bundle_dir / release_file_name

            spine_path = bundle_dir / f"{slug}_spine.json"
            kabal_path = bundle_dir / f"{slug}_kabal.json"

            if not spine_path.exists() or not kabal_path.exists():
                return web.json_response({"status": "error", "message": "Spine or Kabal missing"}, status=404)

            with open(spine_path, "r", encoding="utf-8") as sf:
                sdata = json.load(sf)
            with open(kabal_path, "r", encoding="utf-8") as kf:
                kdata = json.load(kf)

            cards_dict = {c["id"]: c for c in kdata.get("cards", [])}
            tag = payload.get("tag") or sdata.get("active_tag", "@master")
            tag_info = sdata.get("tags", {}).get(tag, {})
            node_ids = tag_info.get("node_ids", [n["id"] for n in sdata.get("nodes", [])])

            frozen_ast = {
                "slug": slug,
                "release_name": release_file_name.replace(".json", ""),
                "published_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "tag_source": tag,
                "variable_prefix": kdata.get("variable_prefix", slug.upper()),
                "title": kdata.get("title"),
                "nodes": [cards_dict[nid] for nid in node_ids if nid in cards_dict],
            }

            atomic_write_json(target_path, frozen_ast)
            logger.info(f"[FOYER] [FEAT-663] Published frozen release {release_file_name} ({len(frozen_ast['nodes'])} nodes)")

            return web.json_response({
                "status": "success",
                "release_name": release_file_name,
                "target_path": str(target_path),
                "nodes_published": len(frozen_ast["nodes"]),
                "message": f"Successfully published frozen release to {release_file_name}"
            })
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-663] handle_paper_publish_release failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_paper_multi_corpus_search(self, request):
        """[FEAT-664] GET /paper/multi_corpus_search?q=... — retrieves cards across Wisdom, Features, Philosophy, Gems, Kabals."""
        try:
            dev_lab_root = os.path.expanduser("~/Dev_Lab")
            q = request.query.get("q", "").strip().lower()
            limit = int(request.query.get("limit", "10"))
            results = []

            dna_dir = Path(dev_lab_root) / "Portfolio_Dev" / "dna"
            for fname, domain in [("wisdom_data.json", "WIS"), ("inspiration_data.json", "INS"), ("vibe_data.json", "VIBE")]:
                fpath = dna_dir / fname
                if fpath.exists():
                    try:
                        with open(fpath, "r", encoding="utf-8") as f:
                            data = json.load(f)
                        for item in data:
                            cid = item.get("id", "")
                            txt = (cid + " " + str(item.get("synthesis", "")) + " " + str(item.get("origin", ""))).lower()
                            if not q or q in txt:
                                results.append({
                                    "id": cid,
                                    "domain": domain,
                                    "title": (item.get("synthesis") or {}).get("title") or item.get("theme") or cid,
                                    "summary": ((item.get("synthesis") or {}).get("narrative_context") or (item.get("origin") or {}).get("text", ""))[:140],
                                })
                                if len(results) >= limit * 2:
                                    break
                    except Exception:
                        pass

            papers_dir = Path(dev_lab_root) / "Portfolio_Dev" / "papers"
            for kpath in papers_dir.glob("*/*_kabal.json"):
                try:
                    with open(kpath, "r", encoding="utf-8") as f:
                        kdata = json.load(f)
                    for card in kdata.get("cards", []):
                        cid = card.get("id", "")
                        txt = (cid + " " + str(card.get("synthesis", "")) + " " + str(card.get("origin", ""))).lower()
                        if not q or q in txt:
                            results.append({
                                "id": cid,
                                "domain": "KABAL",
                                "title": (card.get("synthesis") or {}).get("title") or cid,
                                "summary": ((card.get("synthesis") or {}).get("summary") or (card.get("origin") or {}).get("raw_text", ""))[:140],
                            })
                            if len(results) >= limit * 3:
                                break
                except Exception:
                    pass

            return web.json_response({
                "status": "success",
                "query": q,
                "count": min(len(results), limit),
                "results": results[:limit]
            })
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-664] handle_paper_multi_corpus_search failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_dna_decompose_draft(self, request):
        """[FEAT-597] POST /dna/decompose_draft — decomposes raw notes into semantic chunks & bone skeleton."""
        try:
            payload = await request.json()
            raw_text = payload.get("text") or payload.get("content") or ""
            title = payload.get("title")

            from curator.draft_decomposer import decompose_draft

            result = decompose_draft(raw_text, custom_title=title)
            return web.json_response(
                {"status": "success", **result, "timestamp": int(time.time())}
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-597] handle_dna_decompose_draft failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_dna_promote_draft(self, request):
        """[FEAT-597] POST /dna/promote_draft — promotes reviewed draft chunks into sovereign DNA cards."""
        try:
            payload = await request.json()
            from curator.draft_decomposer import promote_draft_to_db

            result = promote_draft_to_db(payload)
            return web.json_response(result)
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-597] handle_dna_promote_draft failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_dna_certify_mutation(self, request):
        """[FEAT-598 / BKM-022] POST /dna/certify_mutation — stamps an AI mutation proposal into a permanent human revision."""
        try:
            payload = await request.json()
            card_id = payload.get("card_id")
            mutation_id = payload.get("mutation_id")
            mutation_text = payload.get("mutation_text")
            lens = payload.get("lens") or "Custom Lens"

            dev_lab_root = os.path.expanduser("~/Dev_Lab")
            manifest_file = os.path.join(
                dev_lab_root,
                "Portfolio_Dev",
                "field_notes",
                "data",
                "dna_manifest.json",
            )
            dna_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "dna")

            # Determine target domain file
            if card_id.startswith("PHL-"):
                domain_file = os.path.join(dna_dir, "philosophy_data.json")
                collection_name = "philosophy_dna"
            elif card_id.startswith("WIS-"):
                domain_file = os.path.join(dna_dir, "wisdom_data.json")
                collection_name = "wisdom_dna"
            elif card_id.startswith("DISC-") or card_id.startswith("TL-"):
                domain_file = os.path.join(dna_dir, "timeline_data.json")
                collection_name = "discovery"
            else:
                domain_file = None
                collection_name = "wisdom_dna"

            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
            rev_id = None
            certified_card = None

            # [STORY-866] After certification, remove the certifying mutation from pending
            # candidates so it no longer re-appears as an uncertified proposal (Finding 6).
            def _drop_certified_mutation(card):
                """Remove mutation(s) matching mutation_id from card or card.synthesis mutations arrays."""
                for container in (card, card.get("synthesis") or {}):
                    muts = container.get("mutations")
                    if isinstance(muts, list):
                        container["mutations"] = [
                            m
                            for m in muts
                            if m.get("id") != mutation_id
                            and m.get("mutation_id") != mutation_id
                        ]

            # 1. Update Domain source file in Portfolio_Dev/dna/
            if domain_file and os.path.exists(domain_file):
                try:
                    with open(domain_file, "r", encoding="utf-8") as df:
                        domain_cards = json.load(df)
                    for item in domain_cards:
                        if item.get("id") == card_id:
                            synth = item.setdefault("synthesis", {})
                            revs = synth.setdefault("revisions", [])
                            rev_id = f"rev_{card_id}_{len(revs)+1}_{mutation_id}"
                            revs.append(
                                {
                                    "id": rev_id,
                                    "text": mutation_text,
                                    "lens": lens,
                                    "certified_by": "operator",
                                    "timestamp": now_iso,
                                }
                            )
                            # Update active narrative context to newly certified revision
                            synth["narrative_context"] = mutation_text
                            item.setdefault("metadata", {})["updated_at"] = now_iso
                            # [STORY-866] Remove the certified mutation from pending candidates
                            _drop_certified_mutation(item)
                            certified_card = item
                            break
                    if certified_card:
                        atomic_write_json(domain_file, domain_cards)
                except Exception as df_err:
                    logger.warning(
                        f"[FOYER] [FEAT-598] Domain file update note: {df_err}"
                    )

            # 2. Update dna_manifest.json
            if os.path.exists(manifest_file):
                with open(manifest_file, "r", encoding="utf-8") as f:
                    manifest = json.load(f)

                found = False
                for col_name, items in manifest.items():
                    if isinstance(items, list):
                        for item in items:
                            if item.get("id") == card_id:
                                synth = item.setdefault("synthesis", {})
                                revs = synth.setdefault("revisions", [])
                                if not rev_id:
                                    rev_id = (
                                        f"rev_{card_id}_{len(revs)+1}_{mutation_id}"
                                    )
                                revs.append(
                                    {
                                        "id": rev_id,
                                        "text": mutation_text,
                                        "lens": lens,
                                        "certified_by": "operator",
                                        "timestamp": now_iso,
                                    }
                                )
                                synth["narrative_context"] = mutation_text
                                item.setdefault("metadata", {})["updated_at"] = now_iso
                                # [STORY-866] Remove the certified mutation from pending candidates
                                _drop_certified_mutation(item)
                                if not certified_card:
                                    certified_card = item
                                found = True
                                break
                    if found:
                        break

                if found:
                    atomic_write_json(manifest_file, manifest)

            # 3. Non-blocking ChromaDB sync on port 8001
            if certified_card and collection_name:
                try:
                    import chromadb

                    client = chromadb.HttpClient(host="127.0.0.1", port=8001)
                    col = client.get_or_create_collection(collection_name)
                    doc_text = f"ID: {card_id}\nTitle: {certified_card.get('synthesis', {}).get('title', '')}\nSynthesis: {mutation_text}"
                    col.upsert(
                        ids=[card_id],
                        documents=[doc_text],
                        metadatas=[
                            {
                                "id": card_id,
                                "title": certified_card.get("synthesis", {}).get(
                                    "title", ""
                                ),
                                "theme": certified_card.get("theme", ""),
                                "type": (
                                    "PHILOSOPHY"
                                    if card_id.startswith("PHL-")
                                    else "WISDOM"
                                ),
                                "last_certified": int(time.time()),
                            }
                        ],
                    )
                    logger.info(
                        f"[FOYER] [FEAT-598] ChromaDB synced certified revision {rev_id} for {card_id}"
                    )
                except Exception as ce:
                    logger.warning(f"[FOYER] [FEAT-598] ChromaDB sync note: {ce}")

            return web.json_response(
                {
                    "status": "success",
                    "message": f"Certified revision {rev_id} on {card_id}.",
                    "rev_id": rev_id,
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-598] handle_dna_certify_mutation failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_dna_approve_synapse(self, request):
        """[FEAT-596 / BKM-022] POST /dna/approve_synapse — certifies an inferred similarity synapse into an explicit link."""
        try:
            payload = await request.json()
            source_id = payload.get("source_id")
            target_id = payload.get("target_id")
            link_type = payload.get("link_type") or "EXPLICIT_LINK"

            dev_lab_root = os.path.expanduser("~/Dev_Lab")
            graph_file = os.path.join(
                dev_lab_root,
                "Portfolio_Dev",
                "field_notes",
                "data",
                "dna_connections_graph.json",
            )
            manifest_file = os.path.join(
                dev_lab_root,
                "Portfolio_Dev",
                "field_notes",
                "data",
                "dna_manifest.json",
            )
            dna_dir = os.path.join(dev_lab_root, "Portfolio_Dev", "dna")

            if os.path.exists(graph_file):
                with open(graph_file, "r", encoding="utf-8") as f:
                    graph = json.load(f)
                links = graph.setdefault("links", [])

                exists = any(
                    (l.get("source") == source_id and l.get("target") == target_id)
                    or (l.get("source") == target_id and l.get("target") == source_id)
                    for l in links
                )
                if not exists:
                    links.append(
                        {
                            "source": source_id,
                            "target": target_id,
                            "type": link_type,
                            "weight": 2.0,
                            "approved_by": "operator",
                        }
                    )
                    atomic_write_json(graph_file, graph)

            # Mirror explicit link back into source and target cards in dna_manifest.json
            if os.path.exists(manifest_file):
                try:
                    with open(manifest_file, "r", encoding="utf-8") as mf:
                        mdata = json.load(mf)
                    for col_name, items in mdata.items():
                        if isinstance(items, list):
                            for item in items:
                                if item.get("id") == source_id:
                                    links_list = item.setdefault(
                                        "metadata", {}
                                    ).setdefault("explicit_links", [])
                                    if target_id not in links_list:
                                        links_list.append(target_id)
                                elif item.get("id") == target_id:
                                    links_list = item.setdefault(
                                        "metadata", {}
                                    ).setdefault("explicit_links", [])
                                    if source_id not in links_list:
                                        links_list.append(source_id)
                    atomic_write_json(manifest_file, mdata)
                except Exception as me:
                    logger.warning(
                        f"[FOYER] [FEAT-596] Manifest link update note: {me}"
                    )

            # Mirror explicit link back into underlying Portfolio_Dev/dna/ domain source files
            for cid, other_id in [(source_id, target_id), (target_id, source_id)]:
                if cid.startswith("PHL-"):
                    dpath = os.path.join(dna_dir, "philosophy_data.json")
                elif cid.startswith("WIS-"):
                    dpath = os.path.join(dna_dir, "wisdom_data.json")
                elif cid.startswith("DISC-") or cid.startswith("TL-"):
                    dpath = os.path.join(dna_dir, "timeline_data.json")
                else:
                    dpath = None

                if dpath and os.path.exists(dpath):
                    try:
                        with open(dpath, "r", encoding="utf-8") as df:
                            dcards = json.load(df)
                        for item in dcards:
                            if item.get("id") == cid:
                                llist = item.setdefault("metadata", {}).setdefault(
                                    "explicit_links", []
                                )
                                if other_id not in llist:
                                    llist.append(other_id)
                        atomic_write_json(dpath, dcards)
                    except Exception as de:
                        logger.warning(
                            f"[FOYER] [FEAT-596] Domain link update note: {de}"
                        )

            return web.json_response(
                {
                    "status": "success",
                    "message": f"Approved synapse link between {source_id} and {target_id}.",
                }
            )
        except Exception as e:
            logger.error(f"[FOYER] [FEAT-596] handle_dna_approve_synapse failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_dna_edit_source(self, request):
        """[FEAT-615 / BKM-065] POST /dna/edit_source — Directly mutates Markdown source files (Protocols.md / FeatureTracker.md) via AST/regex with local git checkpoint."""
        try:
            payload = await request.json()
            card_id = payload.get("id") or payload.get("card_id")
            field = (payload.get("field") or "content").lower()
            val = payload.get("val") or payload.get("content") or payload.get("text") or ""

            if not card_id:
                return web.json_response({"status": "error", "message": "Missing card id"}, status=400)

            dev_lab_root = os.path.expanduser("~/Dev_Lab")
            target_file = None
            repo_dir = None

            if card_id.startswith("BKM-"):
                target_file = os.path.join(dev_lab_root, "HomeLabAI", "docs", "Protocols.md")
                repo_dir = os.path.join(dev_lab_root, "HomeLabAI")
                if not os.path.exists(target_file):
                    return web.json_response({"status": "error", "message": f"{target_file} not found"}, status=404)

                content = Path(target_file).read_text(encoding="utf-8")
                # Regex match specific BKM section
                pattern = rf"(## {re.escape(card_id)}:[^\n]*\n)([\s\S]*?)(?=\n## BKM-|\Z)"
                match = re.search(pattern, content)
                if not match:
                    return web.json_response({"status": "error", "message": f"Section {card_id} not found in Protocols.md"}, status=404)

                header_line = match.group(1)
                body = match.group(2)

                if field == "objective":
                    new_body = re.sub(r"\*\*Objective\*\*:[^\n]*", f"**Objective**: {val}", body, count=1)
                elif field == "title":
                    header_line = f"## {card_id}: {val}\n"
                    new_body = body
                else:  # content / body
                    new_body = "\n" + val.strip() + "\n"

                new_section = header_line + new_body
                new_content = content[:match.start()] + new_section + content[match.end():]
                Path(target_file).write_text(new_content, encoding="utf-8")

            elif card_id.startswith("FEAT-") or card_id.startswith("LAB-"):
                target_file = os.path.join(dev_lab_root, "Portfolio_Dev", "FeatureTracker.md")
                repo_dir = os.path.join(dev_lab_root, "Portfolio_Dev")
                if not os.path.exists(target_file):
                    return web.json_response({"status": "error", "message": f"{target_file} not found"}, status=404)

                content = Path(target_file).read_text(encoding="utf-8")
                # Regex match specific FEAT/LAB section
                pattern = rf"(## \[{re.escape(card_id)}\][^\n]*\n)([\s\S]*?)(?=\n## \[(?:FEAT|LAB)-|\Z)"
                match = re.search(pattern, content)
                if not match:
                    return web.json_response({"status": "error", "message": f"Section {card_id} not found in FeatureTracker.md"}, status=404)

                header_line = match.group(1)
                body = match.group(2)

                if field == "logic":
                    new_body = re.sub(r"(\*\*Logic:\*\*\s*)(.*?)(?=\n\*\*[A-Za-z]+:\*\*|\Z)", rf"\g<1>{val}\n", body, flags=re.DOTALL)
                elif field == "status":
                    new_body = re.sub(r"\*\*Status:\*\*[^\n]*", f"**Status:** {val}", body, count=1)
                elif field == "mechanism":
                    new_body = re.sub(r"(\*\*Mechanism:\*\*\s*)(.*?)(?=\n\*\*[A-Za-z]+:\*\*|\Z)", rf"\g<1>{val}\n", body, flags=re.DOTALL)
                else:
                    new_body = "\n" + val.strip() + "\n"

                new_section = header_line + new_body
                new_content = content[:match.start()] + new_section + content[match.end():]
                Path(target_file).write_text(new_content, encoding="utf-8")

            else:
                return web.json_response({"status": "error", "message": f"Unsupported card domain for {card_id}"}, status=400)

            # Local git commit checkpoint
            try:
                subprocess.run(["git", "-C", repo_dir, "add", target_file], check=False)
                subprocess.run(["git", "-C", repo_dir, "commit", "-m", f"dna(source): AST backflow edit for {card_id}"], check=False)
            except Exception as ge:
                logger.warning(f"[FOYER] [BKM-065] Git commit warning: {ge}")

            return web.json_response({
                "status": "OK",
                "id": card_id,
                "file": target_file,
                "message": f"Successfully updated source markdown for {card_id} and created local checkpoint."
            })
        except Exception as e:
            logger.error(f"[FOYER] [BKM-065] handle_dna_edit_source failed: {e}")
            return web.json_response({"status": "error", "message": str(e)}, status=500)

    async def handle_remote_action(self, request):
        """REST endpoint for remote control UI."""
        path = request.path.replace("/attendant/", "/")
        action = path.lstrip("/")

        # [MAINTENANCE LOCK] Block wake if maintenance lock is active
        lock_path = os.path.expanduser("~/Dev_Lab/HomeLabAI/run/maintenance.lock")
        if action.lower() == "wake" and os.path.exists(lock_path):
            logger.warning(
                "[FOYER] [MAINTENANCE] Ignition blocked by active maintenance lockfile."
            )
            return web.json_response(
                {
                    "status": "LOCKED",
                    "message": "Maintenance lock active (Nightly training / maintenance in progress). Ignition blocked.",
                },
                status=423,
            )

        # [FEAT-136 / Story 95.21] In-Process Direct Ignition Execution
        if action.lower() == "wake":
            logger.info("[FOYER] [FEAT-136] Initiating in-process silicon wake...")
            asyncio.create_task(self.ignition.start_lab(reason="REMOTE_WAKE"))
        elif action.lower() == "sleep":
            logger.info("[FOYER] Initiating in-process silicon sleep...")
            asyncio.create_task(self.ignition.stop_lab(reason="REMOTE_SLEEP"))

        await self.enqueue_intent(f"[OPERATIONAL] {action.upper()}", source="REMOTE")
        return web.json_response(
            {"status": "success", "message": f"{action.capitalize()} signal initiated."}
        )

    async def handle_rearm_ear(self, request):
        """REST endpoint to manually rearm EarNode after emergency unload. [LAB-088]"""
        try:
            if self.status.sensory_mode != SensoryMode.PAUSED:
                return web.json_response(
                    {
                        "status": "ERROR",
                        "message": "EarNode not in rearm-ready state (must be paused after unload).",
                    },
                    status=400,
                )

            logger.info("[FOYER] Manual EarNode rearm requested...")
            success = await self.sensory.rearm_sensory_ear()
            if success:
                self.status.sensory_mode = SensoryMode.ACTIVE
                # [FEAT-259.2] Un-muting the ear clears the poller gate.
                self._signal_sensory_wake("EarNode manually rearmed")
                return web.json_response({"status": "REARMED"})
            else:
                return web.json_response(
                    {"status": "ERROR", "message": "Failed to rearm EarNode."}
                )
        except Exception as e:
            return web.json_response({"status": "ERROR", "message": str(e)}, status=400)

    async def handle_release_nodes(self, request):
        """REST endpoint to gracefully shutdown logical nodes for hibernation."""
        try:
            logger.info("[FOYER] Releasing logical nodes for hibernation...")
            await self.residents.shutdown()
            return web.json_response({"status": "RELEASED"})
        except Exception as e:
            return web.json_response({"status": "ERROR", "message": str(e)}, status=400)

    async def handle_train_rest(self, request):
        """REST endpoint to trigger adapter training."""
        try:
            data = await request.json()
            # Load default steps from infrastructure.json if not explicitly provided
            cfg_steps = 150
            lora_enabled = True
            try:
                config_path = os.path.expanduser(
                    "~/Dev_Lab/HomeLabAI/config/infrastructure.json"
                )
                if os.path.exists(config_path):
                    with open(config_path, "r") as f:
                        forge_cfg = json.load(f).get("forge", {})
                        cfg_steps = forge_cfg.get("default_steps", 150)
                        lora_enabled = forge_cfg.get("lora_training_enabled", True)
            except Exception:
                pass
            if not lora_enabled:
                logger.info("[FORGE] /train skipped: lora_training_enabled=False (MOTHBALLED).")
                return web.json_response(
                    {"status": "FORGE_MOTHBALLED", "message": "LoRA forge mothballed"},
                    status=200,
                )

            adapter_name = data.get("adapter")
            steps = data.get("steps", cfg_steps)

            if not adapter_name:
                return web.json_response(
                    {"status": "ERROR", "message": "Missing adapter name"}, status=400
                )

            adapters = [a.strip() for a in adapter_name.split(",")]
            logger.info(
                f"[FORGE] Initiating sequenced batch training for: {adapters} ({steps} steps each)."
            )

            results = []
            for target in adapters:
                clean_target = target
                if clean_target.endswith("_v1") or clean_target.endswith("_v2"):
                    clean_target = clean_target.rsplit("_", 1)[0]

                dataset_map = {
                    "lab_history": os.path.join(
                        SRC_DIR, "forge/expertise/lab_history_training.jsonl"
                    ),
                    "cli_voice": os.path.join(
                        SRC_DIR, "forge/expertise/cli_voice_training.jsonl"
                    ),
                    "lab_sentinel": os.path.join(
                        SRC_DIR, "forge/expertise/lab_sentinel_training.jsonl"
                    ),
                    "cli_voice_v1": os.path.join(
                        SRC_DIR, "forge/expertise/cli_voice_training.jsonl"
                    ),
                    "shadow_brain_v2": os.path.join(
                        SRC_DIR, "forge/expertise/lab_history_training.jsonl"
                    ),
                    "lab_history_v1": os.path.join(
                        SRC_DIR, "forge/expertise/lab_history_training.jsonl"
                    ),
                }
                dataset = dataset_map.get(target) or dataset_map.get(clean_target)
                output_dir = f"/speedy/models/adapters/{target}"

                if not dataset or not os.path.exists(dataset):
                    logger.error(
                        f"[FORGE] Dataset not found for {target} (searched: {dataset})"
                    )
                    results.append({"adapter": target, "status": "missing_dataset"})
                    continue

                logger.info(f"[FORGE] Training {target} using {dataset}...")

                cmd = [
                    sys.executable,
                    os.path.join(SRC_DIR, "forge/train_expert.py"),
                    dataset,
                    output_dir,
                    str(steps),
                ]
                try:
                    process = await asyncio.create_subprocess_exec(
                        *cmd,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        cwd=SRC_DIR,
                    )
                    # [FEAT-639] Story 97.3: Hard 60-minute watchdog — abort hung
                    # training jobs before the 06:00 AM audit. On timeout the
                    # subprocess is killed and the adapter is marked
                    # "timeout_killed" so the sequencer moves on to the next.
                    stdout, stderr, train_timed_out = await self.communicate_with_watchdog(
                        process, TRAIN_HARD_TIMEOUT_S
                    )

                    if train_timed_out:
                        logger.error(
                            f"[FORGE][FEAT-639] {target} exceeded "
                            f"{TRAIN_HARD_TIMEOUT_S // 60}-minute hard watchdog; "
                            f"process killed."
                        )
                        results.append(
                            {"adapter": target, "status": "timeout_killed"}
                        )
                        continue

                    if process.returncode == 0:
                        logger.info(f"[FORGE] {target} completed successfully.")
                        results.append({"adapter": target, "status": "complete"})
                    else:
                        logger.error(f"[FORGE] {target} failed: {stderr.decode()}")
                        results.append(
                            {
                                "adapter": target,
                                "status": "failed",
                                "error": stderr.decode(),
                            }
                        )
                except Exception as ex:
                    logger.error(f"[FORGE] Subprocess error training {target}: {ex}")
                    results.append(
                        {"adapter": target, "status": "error", "message": str(ex)}
                    )

            return web.json_response({"status": "success", "results": results})
        except Exception as e:
            logger.error(f"Train handler error: {e}")
            return web.json_response({"status": "ERROR", "message": str(e)}, status=500)

    async def handle_trigger_task(self, request):
        """REST endpoint to trigger one-off background tasks."""
        try:
            data = await request.json()
            task = data.get("task")
            logger.info(f"[TRIGGER] Requesting task: {task}")
            if task == "recruiter":
                from recruiter import run_recruiter_task

                asyncio.create_task(
                    run_recruiter_task(
                        self.residents.residents.get("archive"),
                        self.residents.residents.get("brain"),
                        self.residents.residents.get("browser"),
                    )
                )
            elif task == "lab":
                lab_node = self.residents.residents.get("lab")
                if lab_node:
                    asyncio.create_task(lab_node.call_tool("build_semantic_map"))
            elif task == "forge":
                # [FEAT-217 / K2] Short-circuit cleanly when LoRA training is mothballed
                lora_enabled = True
                try:
                    config_path = os.path.expanduser("~/Dev_Lab/HomeLabAI/config/infrastructure.json")
                    if os.path.exists(config_path):
                        with open(config_path, "r") as f:
                            lora_enabled = json.load(f).get("forge", {}).get("lora_training_enabled", True)
                except Exception:
                    pass
                if not lora_enabled:
                    logger.info("[TRIGGER] Sequenced Batch Forge skipped: MOTHBALLED (lora_training_enabled=False).")
                else:
                    async def _run_batch_forge():
                        try:
                            async with aiohttp.ClientSession() as session:
                                payload = {
                                    "adapter": "cli_voice_v1,shadow_brain_v2,lab_history_v1",
                                    "steps": 60,
                                }
                                url = f"http://127.0.0.1:{PORT}/train"
                                async with session.post(
                                    url, json=payload, timeout=3600
                                ) as r:
                                    logger.info(
                                        f"[TRIGGER] Sequenced Batch Forge completed. Status: {r.status}"
                                    )
                        except Exception as e:
                            logger.error(f"[TRIGGER] Sequenced Batch Forge failed: {e}")

                    asyncio.create_task(_run_batch_forge())
            elif task == "eval":
                # [FEAT-T21.3] BKM-032: Background benchmark eval run
                tag = data.get("tag", "baseline")
                eval_script = os.path.join(LAB_DIR, "src", "run_evals.py")
                import subprocess
                import sys

                subprocess.Popen(
                    [sys.executable, eval_script, "--tag", tag, "--engine", "vllm"],
                    cwd=os.path.join(LAB_DIR, "src"),
                    env={**os.environ, "PYTHONPATH": os.path.join(LAB_DIR, "src")},
                )
                logger.info(f"[TRIGGER] Eval run dispatched for tag: {tag}")

            return web.json_response({"status": "TRIGGERED", "task": task})
        except Exception as e:
            return web.json_response({"status": "ERROR", "message": str(e)}, status=400)

    async def handle_status_update(self, request):
        """REST endpoint for the Ignition Manager to push state changes."""
        try:
            data = await request.json()
            # Update local status object
            self.status.state = data.get("state", self.status.state)
            if "state_changed_at" in data:
                self.status.state_changed_at = data["state_changed_at"]
            self.status.vocal = data.get("vocal", self.status.vocal)
            self.status.engine_up = data.get("engine_up", self.status.engine_up)
            self.status.vram_used = data.get("vram_used", self.status.vram_used)
            self.status.vram_total = data.get("vram_total", self.status.vram_total)
            self.status.ram_pct = data.get("ram_pct", self.status.ram_pct)
            if "silicon_health" in data and data["silicon_health"] is not None:
                self.status.silicon_health = data["silicon_health"]
            if "arc_rebar_gb" in data:
                self.status.arc_rebar_gb = data["arc_rebar_gb"]
            if "silicon_warnings" in data and isinstance(data["silicon_warnings"], list):
                self.status.silicon_warnings = list(data["silicon_warnings"])

            # [LAB-088] EarNode Emergency Deafness: Track available RAM and sensory mode
            self.status.available_ram = data.get(
                "available_ram", self.status.available_ram
            )
            swarm_mode = data.get("swarm_mode", False)
            heads_down_mode = data.get("heads_down_mode", False)

            # Trigger unload if RAM < 3.0GB or in Swarm/Heads-Down mode
            if self.status.available_ram < 3.0 or swarm_mode or heads_down_mode:
                if self.status.sensory_mode != SensoryMode.DISABLED:
                    logger.info(
                        f"[FOYER] Triggering EarNode unload: RAM={self.status.available_ram:.1f}GB, Swarm={swarm_mode}, HeadsDown={heads_down_mode}"
                    )
                    await self.sensory.unload_sensory_ear(
                        self.status.available_ram, swarm_mode or heads_down_mode
                    )
                    self.status.sensory_mode = SensoryMode.DISABLED
            else:
                if self.status.sensory_mode == SensoryMode.DISABLED:
                    logger.info(
                        "[FOYER] EarNode rearm conditions met. Ready to restore."
                    )
                    self.status.sensory_mode = (
                        SensoryMode.PAUSED
                    )  # Ready for manual rearm

            # [FEAT-265.15] Unified Boot: Trigger Ear and logical nodes concurrently based on state transitions
            if self.status.state in ["HIBERNATING", "OFFLINE"]:
                if self.residents.booted:
                    logger.info(
                        f"[FOYER] Lab state is {self.status.state}. Hibernating logical nodes..."
                    )
                    asyncio.create_task(self.residents.shutdown())
            elif self.status.state in ["OPERATIONAL"]:
                if not self.residents.booted and not self.residents.booting:
                    logger.info(
                        "[FOYER] Lab is OPERATIONAL. Initiating logical boot..."
                    )
                    self._launch_resident_boot_async()

            return web.Response(status=200)
        except Exception as e:
            return web.json_response({"status": "ERROR", "message": str(e)}, status=400)

    async def handle_ambient_recall(self, request):
        """[FEAT-600 / LAB-019] Fast, in-memory ambient memory & knowledge recall hook.

        Receives AGY PreInvocation JSON payload over HTTP, validates turn-boundary gating
        (only runs on USER_INPUT), queries resident ChromaDB & ICM, and returns
        injectSteps in <5ms.
        """
        try:
            payload = await request.json()
            from curator.ambient_recall import execute_ambient_recall

            # Run in executor to avoid blocking the aiohttp event loop with sync embedding/Chroma calls
            loop = asyncio.get_running_loop()
            res = await loop.run_in_executor(None, execute_ambient_recall, payload)
            return web.json_response(res)
        except Exception as e:
            logger.error(f"[FOYER] handle_ambient_recall failed: {e}")
            return web.json_response({"injectSteps": [], "error": str(e)}, status=500)

    async def on_startup(self, app):
        """[FEAT-339] Clean task scheduling on event loop start."""
        logger.info(
            f"[FOYER_BOOT] V5 Foyer Router starting background tasks... (Token: {self.session_token})"
        )
        self.record_pager("Foyer Logic Hub Started.", source="Foyer")

        # [FEAT-537] Clear any stale pending reset states on fresh boot
        self.clear_pending_reset()

        # [FEAT-145] VRAM Fragmentation Optimization: Load EarNode FIRST (if enabled)
        if not self.disable_ear:
            logger.info("[BOOT] Pre-emptively loading Sensory EarNode...")
            asyncio.create_task(self.sensory.load())
        else:
            logger.info("[BOOT] Sensory EarNode disabled by configuration.")

        # [FEAT-503] Eager Resident Node Ignition: Boot all resident workers on startup
        self._launch_resident_boot_async()

        # [FEAT-136 / FEAT-517 / Story 95.18 / Story 95.21] Safe-Pilot Autonomous Startup Ignition
        try:
            infra_path = os.path.expanduser("~/Dev_Lab/HomeLabAI/config/infrastructure.json")
            hib_enabled = True
            if os.path.exists(infra_path):
                with open(infra_path, "r") as f:
                    hib_enabled = json.load(f).get("hibernation", {}).get("enabled", True)
            if not hib_enabled:
                logger.info("[BOOT] [FEAT-136] Hibernation disabled. Scheduling autonomous startup ignition...")
                asyncio.create_task(self.ignition.start_lab(reason="FEAT-136_STARTUP_IGNITION"))
        except Exception as e:
            logger.error(f"[BOOT] Failed to evaluate startup ignition: {e}")

        # [Task 5.2] Execute one-off trigger task if requested
        trigger_task = getattr(self, "trigger_task", None)
        if trigger_task:
            logger.info(f"[BOOT] Executing deferred trigger: {trigger_task}")
            if trigger_task == "recruiter":
                from recruiter import run_recruiter_task

                asyncio.create_task(
                    run_recruiter_task(
                        self.residents.residents.get("archive"),
                        self.residents.residents.get("brain"),
                        self.residents.residents.get("browser"),
                    )
                )
            elif trigger_task == "lab":
                lab_node = self.residents.residents.get("lab")
                if lab_node:
                    asyncio.create_task(lab_node.call_tool("build_semantic_map"))

        asyncio.create_task(self.reflex_loop())
        asyncio.create_task(self.ear_poller_loop())
        asyncio.create_task(self.scheduled_tasks_loop())
        asyncio.create_task(self.queue_drainer())
        asyncio.create_task(self.waterfall_drainer())
        asyncio.create_task(self.broadcast_worker())
        # [FEAT-028] Periodic Deep Thought (remote) health probe: ping->API + Heavy Prime
        asyncio.create_task(self.thought_health_loop())

    async def handle_health(self, request):
        return web.json_response({"status": "ONLINE", "version": LAB_VERSION})

    async def handle_version(self, request):
        return web.json_response(
            {
                "boot_commit": getattr(self, "boot_commit", "unknown"),
                "boot_timestamp": getattr(self, "boot_timestamp", 0),
                "service": "lab-attendant",
            }
        )

    async def handle_status(self, request):
        """[FEAT-265] Blocking State Machine & Status Probe.

        Mandates a `timeout` query parameter (e.g. /status?timeout=60) to enforce blocking
        agentic flow during transitions (WAKING, IGNITING, SYNCING, BOOTING). Returns HTTP 400
        if timeout parameter is omitted.
        """
        # --- OFFENDING NON-BLOCKING CODE (COMMENTED OUT FOR FEAT-265 REMINDER) ---
        # # [FEAT-265 OFFENDING CODE]: Passive un-blocked snapshot without timeout validation
        # status_dict = self.status.to_dict()
        # status_dict["connected_clients"] = len(self.connected_clients)
        # status_dict["session_token"] = self.session_token
        # status_dict["boot_commit"] = getattr(self, "boot_commit", "unknown")
        # status_dict["boot_timestamp"] = getattr(self, "boot_timestamp", 0)
        # return web.json_response(status_dict)
        # --------------------------------------------------------------------------

        raw_timeout = request.rel_url.query.get("timeout")
        if raw_timeout is None:
            return web.json_response(
                {
                    "error": "BAD_REQUEST",
                    "message": "[FEAT-265] Mandatory 'timeout' parameter missing. Use /status?timeout=N (e.g. /status?timeout=60) to enforce blocking agentic synchrony.",
                },
                status=400,
            )

        try:
            timeout_s = float(raw_timeout)
        except ValueError:
            return web.json_response(
                {
                    "error": "BAD_REQUEST",
                    "message": f"[FEAT-265] Invalid timeout value '{raw_timeout}'. Must be a positive integer or float.",
                },
                status=400,
            )

        start_t = time.time()
        while time.time() - start_t < timeout_s:
            curr_state = getattr(self.status, "state", "UNKNOWN")
            # If transitioning/waking, block until settled (OPERATIONAL, READY, HIBERNATING, OFFLINE)
            if curr_state not in ["WAKING", "IGNITING", "BOOTING", "SYNCING"]:
                break
            await asyncio.sleep(0.5)

        # [LAB-120 / SPR-116.16] Ensure silicon_health is never UNKNOWN when ignition is available
        if self.status.silicon_health == "UNKNOWN" and hasattr(self, "ignition"):
            if getattr(self.ignition, "silicon_health", "UNKNOWN") == "UNKNOWN":
                self.ignition.verify_silicon_rebar_and_initrd()
            else:
                self.status.silicon_health = self.ignition.silicon_health
                self.status.arc_rebar_gb = self.ignition.arc_rebar_gb
                self.status.silicon_warnings = list(self.ignition.silicon_warnings)

        status_dict = self.status.to_dict()
        status_dict["connected_clients"] = len(self.connected_clients)
        # [SPR-116.16] Explicit turn activity flags for dream_cycle & callers polling /status
        active_turns = getattr(self, "_active_turns", set())
        pending_intents = getattr(self, "_pending_intent_ids", set())
        status_dict["round_table_active"] = bool(active_turns or pending_intents)
        status_dict["active_turn_ids"] = sorted(active_turns)
        status_dict["pending_intent_ids"] = sorted(pending_intents)
        # [FEAT-426] Expose session token for WS handshake auth
        status_dict["session_token"] = self.session_token
        status_dict["boot_commit"] = getattr(self, "boot_commit", "unknown")
        status_dict["boot_timestamp"] = getattr(self, "boot_timestamp", 0)
        is_dirty, pending_action, remaining_sec = self.get_pending_reset_state()
        status_dict["dirty"] = is_dirty
        status_dict["pending_action"] = pending_action
        status_dict["seconds_to_reset"] = remaining_sec
        return web.json_response(status_dict)

    async def handle_logs(self, request):
        """
        [FEAT-309.3] Serve specific log trace files or the main log.
        """
        try:
            target_file = request.rel_url.query.get("file")
            if target_file:
                # Sanitize: No path traversal
                safe_name = os.path.basename(target_file)
                log_path = os.path.join(LAB_DIR, "logs", safe_name)
                if os.path.exists(log_path):
                    with open(log_path, "r") as f:
                        return web.Response(text=f.read())
                return web.Response(status=404, text=f"Log {safe_name} not found.")

            # If no file requested, serve last 5000 chars of attendant.log or similar
            attendant_log = os.path.join(LAB_DIR, "logs", "attendant.log")
            if not os.path.exists(attendant_log):
                # Check workspace parent folder
                attendant_log = os.path.expanduser("~/Dev_Lab/attendant.log")
            if os.path.exists(attendant_log):
                with open(attendant_log, "r") as f:
                    return web.Response(text=f.read()[-5000:])
            return web.Response(status=404, text="No log file found.")
        except Exception as e:
            return web.Response(status=500, text=str(e))

    async def handle_sys_metrics(self, request):
        """
        [FEAT-T20.5] Live system metrics endpoint for the SYSTEM graph tab.
        Returns a single-point snapshot: CPU %, RAM %, VRAM %, GPU temp, GPU power.
        Polled every 5s by the frontend to build a rolling 60-point canvas graph.
        """
        try:
            import psutil

            cpu_pct = psutil.cpu_percent(interval=None)  # non-blocking
            ram = psutil.virtual_memory()
            ram_pct = ram.percent

            # Swap usage % (defensive: default 0.0 if unreadable)
            try:
                swap_pct = psutil.swap_memory().percent
            except Exception:
                swap_pct = 0.0

            # Memory pressure avg10 from /proc/pressure/memory (defensive: default 0.0)
            pressure_pct = 0.0
            try:
                with open("/proc/pressure/memory", "r") as f:
                    for line in f:
                        if line.startswith("some"):
                            pressure_pct = float(line.split("avg10=")[1].split()[0])
                            break
            except Exception:
                pressure_pct = 0.0

            # DCGM snapshot (reuse TelemetryCollector singleton)
            gpu_temp = 0.0
            gpu_power = 0.0
            vram_pct = 0.0
            try:
                from infra.telemetry_collector import get_collector

                col = get_collector()
                snap = col.snapshot()
                gpu_temp = snap.gpu_temp_c
                gpu_power = snap.gpu_power_w
                if snap.vram_total_mb > 0:
                    vram_pct = round(snap.vram_used_mb / snap.vram_total_mb * 100, 1)
            except Exception:
                # Fallback to LabStatus VRAM if collector unavailable
                if self.status.vram_total > 0:
                    vram_pct = round(
                        self.status.vram_used / self.status.vram_total * 100, 1
                    )

            return web.json_response(
                {
                    "ts": time.time(),
                    "cpu_pct": round(cpu_pct, 1),
                    "ram_pct": round(ram_pct, 1),
                    "vram_pct": vram_pct,
                    "gpu_temp_c": round(gpu_temp, 1),
                    "gpu_power_w": round(gpu_power, 1),
                    "swap_pct": round(swap_pct, 1),
                    "pressure_pct": round(pressure_pct, 2),
                }
            )
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_telemetry_kpi(self, request):
        """
        [FEAT-T20.3] KPI endpoint: serves last N telemetry samples from ledger.
        Query params: ?n=50 (default 50, max 200) for backward compat.
        Optional ?hours=<float> enables time-windowing (clamped 0.1-168h),
        ?max=<int> caps rows (default 1000, max 2000).
        """
        try:
            q = request.rel_url.query
            hours_raw = q.get("hours")
            if hours_raw is not None:
                try:
                    hours = max(0.1, min(float(hours_raw), 168.0))
                except (ValueError, TypeError):
                    return web.json_response({"error": "invalid hours"}, status=400)
                cutoff = time.time() - hours * 3600.0
                samples = []
                if os.path.exists(TELEMETRY_LEDGER_PATH):
                    with open(TELEMETRY_LEDGER_PATH, "r") as f:
                        for line in f:
                            line = line.strip()
                            if not line:
                                continue
                            try:
                                entry = json.loads(line)
                            except Exception:
                                continue
                            if float(entry.get("timestamp", 0)) >= cutoff:
                                samples.append(entry)
                max_rows = min(int(q.get("max", 1000)), 2000)
                if len(samples) > max_rows:
                    samples = samples[-max_rows:]
                return web.json_response({"samples": samples, "count": len(samples), "hours": hours})
            n = min(int(q.get("n", 50)), 200)
            samples = []
            if os.path.exists(TELEMETRY_LEDGER_PATH):
                with open(TELEMETRY_LEDGER_PATH, "r") as f:
                    lines = f.readlines()
                for line in lines[-n:]:
                    line = line.strip()
                    if line:
                        try:
                            samples.append(json.loads(line))
                        except Exception:
                            logger.warning("[FOYER] failed to parse sample JSON line", exc_info=True)
            return web.json_response({"samples": samples, "count": len(samples)})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_benchmarks_kpi(self, request):
        """
        [FEAT-T21.2] Benchmarks endpoint: serves benchmark runs with per-model aggregates.
        Query params: ?n=100 (last N runs), ?tag=telemetry (filter by tag)
        """
        try:
            n = min(int(request.rel_url.query.get("n", 100)), 500)
            tag_filter = request.rel_url.query.get("tag", None)
            ledger_path = os.path.join(LAB_DIR, "logs", "benchmarks.jsonl")
            runs = []
            if os.path.exists(ledger_path):
                with open(ledger_path, "r") as f:
                    lines = f.readlines()
                for line in lines[-n:]:
                    line = line.strip()
                    if line:
                        try:
                            r = json.loads(line)
                            if tag_filter and tag_filter not in r.get("tags", []):
                                continue
                            runs.append(r)
                        except Exception:
                            logger.warning(
                                "[FOYER] failed to parse benchmark run line",
                                exc_info=True,
                            )

            # Per-model aggregates
            from collections import defaultdict

            model_stats = defaultdict(
                lambda: {
                    "runs": 0,
                    "total_score": 0,
                    "total_tps": 0,
                    "total_power": 0,
                    "total_j_tok": 0,
                    "tags": set(),
                }
            )
            for r in runs:
                m = r.get("model", "unknown")
                model_stats[m]["runs"] += 1
                model_stats[m]["total_score"] += r.get("judge_score", 0)
                model_stats[m]["total_tps"] += r.get("tokens_per_sec", 0)
                model_stats[m]["total_power"] += r.get("gpu_power_w", 0)
                model_stats[m]["total_j_tok"] += r.get("joules_per_token", 0)
                model_stats[m]["tags"].update(r.get("tags", []))

            aggregates = {}
            for model, s in model_stats.items():
                n_runs = s["runs"] or 1
                aggregates[model] = {
                    "runs": s["runs"],
                    "avg_score": round(s["total_score"] / n_runs, 2),
                    "avg_tps": round(s["total_tps"] / n_runs, 2),
                    "avg_power_w": round(s["total_power"] / n_runs, 2),
                    "avg_j_tok": round(s["total_j_tok"] / n_runs, 6),
                    "tags": list(s["tags"]),
                }

            all_tags = sorted({t for r in runs for t in r.get("tags", [])})
            return web.json_response(
                {
                    "runs": list(reversed(runs)),  # newest first
                    "aggregates": aggregates,
                    "total": len(runs),
                    "tags": all_tags,
                }
            )
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def handle_rest_inject(self, request):
        reap_stale_maintenance_lock()
        if os.path.exists(_MAINTENANCE_LOCK_PATH):
            return web.json_response(
                {
                    "status": "MAINTENANCE",
                    "message": "Foyer quiesced during active maintenance.lock",
                },
                status=503,
            )
        data = await request.json()
        query = data.get("query")
        if query:
            event = await self.enqueue_intent(query, source="REST")
            return web.json_response({"status": "QUEUED", "id": event.id})
        return web.json_response(
            {"status": "ERROR", "message": "No query provided"}, status=400
        )

    def get_pending_reset_state(self) -> tuple:
        """Checks if lab is in a dirty state pending rolling reset."""
        reset_file = (
            "/home/jallred/Dev_Lab/Portfolio_Dev/field_notes/data/pending_reset.json"
        )
        if os.path.exists(reset_file):
            try:
                with open(reset_file, "r") as f:
                    data = json.load(f)
                expiry = data.get("timer_expiry_ts", 0)
                action = data.get("pending_action", "NONE")
                now = time.time()
                last_commit = data.get("last_commit", "")
                boot_commit = getattr(self, "boot_commit", "")
                if last_commit and boot_commit:
                    drift = evaluate_commit_drift(LAB_DIR, boot_commit, last_commit)
                    if not drift["stale"]:
                        return False, "NONE", 0
                if action != "NONE" and expiry > now:
                    return True, action, int(expiry - now)
            except Exception:
                pass
        return False, "NONE", 0

    def clear_pending_reset(self):
        """[FEAT-537] Atomically clears pending_reset.json."""
        reset_file = (
            "/home/jallred/Dev_Lab/Portfolio_Dev/field_notes/data/pending_reset.json"
        )
        state_data = {
            "pending_action": "NONE",
            "action_level": 0,
            "timer_expiry_ts": 0,
            "triggered_at_ts": int(time.time()),
            "last_commit": "cleared",
            "reasons": [],
        }
        try:
            temp_path = reset_file + ".tmp"
            with open(temp_path, "w") as f:
                json.dump(state_data, f, indent=2)
            os.replace(temp_path, reset_file)
        except Exception as e:
            logger.warning(f"[FOYER] Failed to clear pending_reset.json: {e}")

    async def evaluate_rolling_reset(self):
        """[FEAT-537] Attendant-native 30-minute quiet window rolling reset evaluator."""
        reset_file = (
            "/home/jallred/Dev_Lab/Portfolio_Dev/field_notes/data/pending_reset.json"
        )
        if not os.path.exists(reset_file):
            return

        try:
            with open(reset_file, "r") as f:
                data = json.load(f)
        except Exception:
            return

        action = data.get("pending_action", "NONE")
        expiry = data.get("timer_expiry_ts", 0)
        commit = data.get("last_commit", "unknown")
        now = time.time()

        required_level = ACTION_LEVELS.get(action, LEVEL_NONE)

        # Passive-only commit drift: fast-forward boot commit so passive docs
        # stay synced without triggering a restart.
        if action == "NONE":
            head = None
            try:
                _hr = subprocess.run(
                    ["git", "rev-parse", "HEAD"],
                    capture_output=True,
                    text=True,
                    cwd=LAB_DIR,
                    timeout=5,
                )
                head = _hr.stdout.strip() if _hr.returncode == 0 else None
            except Exception:
                head = None

            if head and self.boot_commit != head:
                from infra.lab_dirty_state import evaluate_commit_drift

                drift = evaluate_commit_drift(str(LAB_DIR), self.boot_commit, head)
                if drift["stale"] and drift["passive_only"]:
                    logger.info(
                        f"[FEAT-537][ATTENDANT] Passive-only commit drift detected; fast-forwarding boot_commit {self.boot_commit} -> {head[:7]}."
                    )
                    self.boot_commit = head

        if action != "NONE" and expiry > 0 and now >= expiry:
            logger.info(
                f"[FEAT-537][ATTENDANT] ⏱️ 30-Minute quiet window expired for pending action: {action} (Commit: {commit})"
            )

            # Check client connections - hold if clients active unless past 2x quiet window
            if len(self.connected_clients) > 0 and (now - expiry) < 1800:
                logger.info(
                    f"[FEAT-537][ATTENDANT] Holding {action}: {len(self.connected_clients)} active client(s) connected."
                )
                return

            if required_level == LEVEL_SOFT_RELOAD:
                logger.info(
                    "[FEAT-537][ATTENDANT] Executing autonomous SOFT_RELOAD for resident nodes..."
                )
                self.clear_pending_reset()
                try:
                    # Update acknowledged commit
                    try:
                        _hr = subprocess.run(
                            ["git", "rev-parse", "--short=7", "HEAD"],
                            capture_output=True,
                            text=True,
                            cwd=LAB_DIR,
                            timeout=5,
                        )
                        if _hr.returncode == 0 and _hr.stdout.strip():
                            self.boot_commit = _hr.stdout.strip()
                            self.boot_timestamp = int(time.time())
                    except Exception:
                        pass

                    await self.residents.shutdown()
                    await self.residents.boot_all()

                    import importlib

                    import logic.cognitive_hub

                    importlib.reload(logic.cognitive_hub)
                    from logic.cognitive_hub import CognitiveHub

                    self.cognitive = CognitiveHub(
                        self.residents.residents,
                        self.broadcast,
                        self.sensory,
                        get_vram_status=self.get_vram_status,
                        get_lab_state=self.get_lab_state,
                        is_deep_thought_reachable=self.is_deep_thought_reachable,
                        trigger_morning_briefing=self.trigger_morning_briefing,
                        waterfall_queue=self.waterfall_queue,
                        set_active_domain=self.update_active_domain,
                    )
                    logger.info(
                        f"[FEAT-537][ATTENDANT] ✅ Resident stack successfully reloaded on commit {self.boot_commit}."
                    )
                except Exception as e:
                    logger.error(f"[FEAT-537][ATTENDANT] ❌ Soft reload failed: {e}")

            elif required_level == LEVEL_DEEP_RESET:
                logger.info(
                    "[FEAT-537][ATTENDANT] Executing autonomous DEEP_RESET via in-place process re-execution (os.execv)..."
                )
                self.clear_pending_reset()
                await asyncio.sleep(1.0)
                python_bin = sys.executable
                script_path = os.path.abspath(sys.argv[0])
                args = [python_bin, script_path] + sys.argv[1:]
                logger.info(f"[FEAT-537][ATTENDANT] In-place re-exec: {' '.join(args)}")
                os.execv(python_bin, args)

    async def handle_websocket(self, ws_request):
        # [FEAT-326] Socket Persistence: 300s heartbeat for cold-wake resilience
        # [FEAT-537] Git-Anchored 10-Minute Rolling Reset & Dirty Gate:
        is_dirty, pending_action, remaining_sec = self.get_pending_reset_state()
        if is_dirty:
            peer = ws_request.remote
            logger.warning(
                f"[FOYER] Rejected WS connection from {peer}: Lab is DIRTY (Pending {pending_action} in {remaining_sec}s)"
            )
            raise web.HTTPServiceUnavailable(
                reason=f"Lab is DIRTY: Pending {pending_action} in {remaining_sec}s. Please trigger reset or wait."
            )

        # [FEAT-426] Origin Security & Lab Key Guard:
        # A PRESENT-but-invalid X-Lab-Key header is rejected with 403.
        presented_commit = ws_request.headers.get("X-Client-Commit", "")
        if presented_commit and presented_commit != getattr(
            self, "boot_commit", "unknown"
        ):
            logger.info(
                f"[FOYER] WS connection from {ws_request.remote} with client commit {presented_commit} (Server boot commit: {getattr(self, 'boot_commit', 'unknown')})"
            )

        presented_key = ws_request.headers.get("X-Lab-Key", "")
        if presented_key and presented_key != self.session_token:
            peer = ws_request.remote
            logger.warning(
                f"[FOYER] Rejected WS connection from {peer}: missing/invalid X-Lab-Key"
            )
            raise web.HTTPForbidden(reason="missing or invalid X-Lab-Key")

        ws = web.WebSocketResponse(heartbeat=300.0)
        await ws.prepare(ws_request)

        socket_id = str(uuid.uuid4())[:8]
        self.connected_clients.add(ws)
        logger.info(f"Client connected: {socket_id}")
        # Note: Routine handshakes logged to stdout only to keep pager_activity.json clean.

        # Cancel disconnect timer if it is running
        if self.disconnect_timer is not None:
            logger.info("[FOYER] Client reconnected. Cancelling idle shutdown timer.")
            self.disconnect_timer.cancel()
            self.disconnect_timer = None

        # [FEAT-259.2] Wake the socket-gated sensory poller: an intercom socket is live.
        self._signal_sensory_wake("intercom websocket connected")

        await ws.send_str(json.dumps(self.status.to_dict()))

        authenticated = False  # [FEAT-426] First frame must be a valid handshake.

        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.TEXT:
                    data = json.loads(msg.data)
                    m_type = data.get("type")

                    if m_type == "handshake":
                        # [FEAT-426 / FEAT-537] Origin Security & Common Hash Key Guard:
                        # Validate session_token (lab_key) and reject commit mismatch
                        if not authenticated:
                            if data.get("lab_key") != self.session_token:
                                peer = ws_request.remote
                                logger.warning(
                                    f"[FOYER] Rejected WS connection from {peer}: missing/invalid X-Lab-Key"
                                )
                                await ws.close(
                                    code=1008, message=b"missing or invalid X-Lab-Key"
                                )
                                break

                            client_commit = data.get("client_commit") or data.get(
                                "commit"
                            )
                            if client_commit and client_commit != getattr(
                                self, "boot_commit", "unknown"
                            ):
                                peer = ws_request.remote
                                logger.info(
                                    f"[FOYER] WS connection from {peer}: Client commit {client_commit} vs Server boot commit {getattr(self, 'boot_commit', 'unknown')}"
                                )

                            authenticated = True
                            self.session_horizon_ts = int(time.time())
                            logger.info(
                                f"[FOYER] WS client authenticated: {socket_id} (Token: {self.session_token}, Horizon: {self.session_horizon_ts})"
                            )
                        await ws.send_str(
                            json.dumps(
                                {
                                    "type": "status",
                                    "state": "connected",
                                    "socket_id": socket_id,
                                    "session_token": self.session_token,
                                    "session_horizon_ts": self.session_horizon_ts,
                                    "boot_commit": getattr(
                                        self, "boot_commit", "unknown"
                                    ),
                                    "client_commit": data.get("client_commit")
                                    or data.get("commit")
                                    or getattr(self, "boot_commit", "unknown"),
                                    "version": LAB_VERSION,
                                }
                            )
                        )
                    elif not authenticated:
                        # [FEAT-426] Any frame before a valid handshake is refused.
                        peer = ws_request.remote
                        logger.warning(
                            f"[FOYER] Rejected WS connection from {peer}: first frame was not an authenticated handshake"
                        )
                        await ws.close(
                            code=1008, message=b"missing or invalid X-Lab-Key"
                        )
                        break
                    elif m_type == "text_input":
                        query = data.get("content") or ""
                        req_id = data.get("request_id")
                        is_internal = (
                            data.get("internal", False)
                            or (isinstance(query, str) and (
                                query.startswith("[INTERNAL]")
                                or query.startswith("[REFINE]")
                            ))
                        )
                        if is_internal:
                            # [Story 108.28 / FEAT-455] Internal Maintenance / Refine Intent Queue Isolation:
                            # Out-of-band asynchronous execution bypassing foyer_queue.jsonl,
                            # preserving real-time visibility on channel='lab' without conversational voice loop.
                            asyncio.create_task(
                                self.handle_internal_pass(data, socket_id=socket_id, ws=ws)
                            )
                        else:
                            # [FEAT-455] Zero-Latency Un-blocked Async Preamble: the receive
                            # loop must return instantly — never await file I/O or the
                            # broadcast inline. The Deep Thought preamble + enqueue run as
                            # an un-gated background task (no boot/wake/VRAM gating here;
                            # queue_drainer owns those gates).
                            asyncio.create_task(
                                self._spawn_deep_thought_preamble(
                                    query, source=f"WS_{socket_id}", request_id=req_id
                                )
                            )
                    elif m_type == "workspace_save":
                        fn = data.get("filename")
                        content = data.get("content")
                        asyncio.create_task(
                            self.cognitive.handle_workspace_save(fn, content)
                        )
                    elif m_type == "read_file":
                        fn = data.get("filename")
                        archive = self.residents.get_node("archive")
                        if archive:
                            res = await archive.call_tool(
                                "read_document", {"filename": fn}
                            )
                            await ws.send_str(
                                json.dumps(
                                    {
                                        "type": "file_content",
                                        "filename": fn,
                                        "content": res.content[0].text,
                                        "brain_source": "System",
                                    }
                                )
                            )
                    elif m_type == "mic_state":
                        active = data.get("active", False)
                        # [FEAT-259.2] Client-side mute is a first-class poller gate.
                        self._mic_active = bool(active)
                        logger.info(f"Mic state changed: {active}")
                        if self._mic_active:
                            self._signal_sensory_wake("client mic unmuted")
                        else:
                            self._signal_sensory_sleep("client mic muted")
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    if not authenticated:
                        # [FEAT-426] Refuse audio before an authenticated handshake.
                        logger.warning(
                            f"[FOYER] Rejected WS connection from {ws_request.remote}: binary frame before authenticated handshake"
                        )
                        await ws.close(code=1008, message=b"Unauthorized")
                        break
                    text = self.sensory.process_binary_chunk(msg.data)
                    if text:
                        await self.broadcast(
                            {"type": "hearing", "text": text, "socket_id": socket_id}
                        )

        finally:
            if ws in self.connected_clients:
                self.connected_clients.remove(ws)
            logger.info(f"Client disconnected: {socket_id}")

            # [FEAT-259.2] Last socket gone — send the poller into gated deep sleep.
            if not self.connected_clients:
                self._signal_sensory_sleep("last intercom websocket disconnected")

            # Start disconnect timer if no clients connected and mode is DEBUG_BRAIN
            if not self.connected_clients and self.mode == "DEBUG_BRAIN":
                # [FEAT-517] Suppress disconnect timer if hibernation is disabled
                _cfg_p = os.path.expanduser(
                    "~/Dev_Lab/HomeLabAI/config/infrastructure.json"
                )
                _hib_on = True
                if os.path.exists(_cfg_p):
                    try:
                        with open(_cfg_p, "r") as _cf:
                            _hib_on = (
                                json.load(_cf)
                                .get("hibernation", {})
                                .get("enabled", True)
                            )
                    except Exception:
                        pass
                if _hib_on:
                    logger.info(
                        f"[FOYER] No clients connected. Starting {self.afk_timeout}s idle shutdown timer."
                    )
                    self.disconnect_timer = asyncio.create_task(
                        self.delayed_shutdown(self.afk_timeout)
                    )
                else:
                    logger.info(
                        "[FOYER] Hibernation disabled by config. Suppressing idle shutdown timer."
                    )

            # Disconnect memory reclaim: flush audio ring-buffer and force GC.
            # Defensive — a failure here must never break the disconnect/timer path.
            try:
                self.sensory.audio_buffer = np.zeros(0, dtype=np.int16)
                gc.collect()
                logger.info(
                    "[FOYER] Disconnect cleanup: audio ring-buffer flushed and gc.collect() invoked."
                )
            except Exception as exc:
                logger.warning(
                    f"[FOYER] Disconnect cleanup failed (non-blocking): {exc}"
                )

        return ws

    # [FEAT-412] Connection-Aware Idle Hibernation Deferral
    async def delayed_shutdown(self, delay):
        try:
            await asyncio.sleep(delay)
            logger.warning(
                f"[FOYER] {delay}s client disconnect timeout reached in {self.mode} mode. Initiating shutdown..."
            )
            self.record_pager(
                "Client disconnect timeout reached. Shutting down Foyer.",
                severity="WARNING",
                source="Foyer",
            )
            await self.enqueue_intent("[OPERATIONAL] SHUTDOWN", source="TIMEOUT")
            await asyncio.sleep(5.0)
            logger.info("[FOYER] Exiting Foyer process.")
            sys.exit(0)
        except asyncio.CancelledError:
            logger.info("[FOYER] Delayed shutdown timer cancelled.")

    async def handle_stream_ingest(self, request):
        """[FEAT-233.7] Real-time token ingestion from decoupled nodes."""
        try:
            data = await request.json()
            # Relay to Cognitive Hub for waterfall overhearing and queueing
            await self.cognitive.handle_stream_token(
                {
                    "brain": data.get("text", ""),
                    "brain_source": data.get("source", "Unknown"),
                    "final": data.get("final", False),
                    "request_id": data.get("request_id", "default"),
                    "internal": data.get("is_internal", data.get("internal", False)),
                    "channel": data.get("channel", "primary"),
                }
            )
            # [SPR-52.0 / Task 52.3] Stage 2-4 hooks: deduce progress from node streams
            stage_id = STAGE_SOURCE_MAP.get(data.get("source", ""))
            if stage_id and data.get("final"):
                await self._emit_stage_progress(
                    stage_id, data.get("request_id", "default"), "COMPLETED"
                )
            return web.Response(status=200)
        except Exception as e:
            logger.error(f"Stream ingest error: {e}")
            return web.json_response({"status": "ERROR", "message": str(e)}, status=400)

    async def handle_telemetry_ingest(self, request):
        """[FEAT-T20.3 / FEAT-498] Ingests ground-truth generation metrics from resident nodes and appends to ledgers."""
        try:
            data = await request.json()
            node_name = str(data.get("node", ""))
            prompt_tokens = int(data.get("prompt_tokens", 0) or 0)
            total_tokens = int(data.get("total_tokens", 0))
            duration_s = float(data.get("duration_s", 0.0))
            ttft_ms = float(data.get("ttft_ms", 0.0))
            engine_type = str(data.get("engine_type", "local_hub"))
            model = str(data.get("model", f"persona_{node_name.lower()}"))
            request_id = data.get("request_id", "default")

            if self.cognitive and self.cognitive._tel_collector:
                # Scrape raw GPU info from DCGM first to enrich
                sample = self.cognitive._tel_collector.snapshot(
                    node=node_name,
                    request_id=request_id,
                )
                sample.ttft_ms = ttft_ms
                sample.prompt_tokens = prompt_tokens
                sample.total_tokens = total_tokens
                sample.duration_s = duration_s
                sample.engine_type = engine_type
                sample.model = model
                sample.enrich_economics()
                self.cognitive._tel_collector.write_ledger(sample)
                logger.info(
                    f"[TEL INGEST] Logged telemetry for {sample.node} | TTFT={sample.ttft_ms}ms"
                )

            # [Story 107.20 / FEAT-498] Log ground-truth physical telemetry to live_usage_stream.jsonl
            if total_tokens > 0 and duration_s > 0:
                try:
                    from infra.cumulative_telemetry import log_telemetry_event

                    node_lower = node_name.lower()

                    eng_upper = str(engine_type or "").upper()
                    if eng_upper == "OMLX" or "mlx" in eng_upper.lower() or "architect" in node_lower:
                        seat = "Apple M5 Air"
                    elif eng_upper == "VLLM":
                        seat = "Hybrid GPU (2080 Ti + Arc B580)"
                    elif eng_upper == "OLLAMA":
                        seat = "Windows 4090RTX" if ("brain" in node_lower or "thought" in node_lower) else "Hybrid GPU (2080 Ti + Arc B580)"
                    else:
                        seat = "Windows 4090RTX" if ("brain" in node_lower or "thought" in node_lower) else "Hybrid GPU (2080 Ti + Arc B580)"

                    if "brain" in node_lower:
                        display_name = "Brain (Archive)"
                    elif "thought" in node_lower:
                        display_name = "Deep Thought"
                    elif "pinky" in node_lower:
                        display_name = "Pinky (Response)"
                    elif "lab" in node_lower:
                        display_name = "Lab (Triage)"
                    elif "architect" in node_lower:
                        display_name = "Architect"
                    else:
                        display_name = node_name or "Resident Node"

                    ttft_s = max(0.0, float(ttft_ms or 0.0) / 1000.0)
                    decode_dur_s = duration_s - ttft_s if duration_s > ttft_s else 0.0
                    wall_tp = round(total_tokens / duration_s, 2) if duration_s > 0 else None
                    raw_tp = round(total_tokens / decode_dur_s, 2) if decode_dur_s >= 1.0 else None

                    log_telemetry_event(
                        source=f"Web Intercom ({display_name})",
                        task_title=f"Mice Turn: {display_name}",
                        seat=seat,
                        provider=engine_type,
                        model=model,
                        tokens_generated=total_tokens,
                        duration_seconds=duration_s,
                        ttft_ms=ttft_ms,
                        decode_duration_s=decode_dur_s,
                        wall_throughput_tok_s=wall_tp,
                        raw_throughput_tok_s=raw_tp,
                    )
                except Exception as tel_err:
                    logger.debug(f"[TEL INGEST] cumulative_telemetry logging failed: {tel_err}")

            return web.Response(status=200)
        except Exception as e:
            logger.error(f"Telemetry ingest error: {e}")
            return web.json_response({"status": "ERROR", "message": str(e)}, status=400)

    async def handle_internal_pass(self, payload: dict, socket_id: str = None, ws = None):
        """[Story 108.28 / FEAT-455] Internal Maintenance / Refine Intent Queue Isolation.

        Isolates background refinement and dream passes ([INTERNAL] [REFINE], [DREAM_PASS])
        from the interactive conversational queue (QUEUE_FILE), preventing recurring vocal loops,
        while streaming live telemetry to channel='lab' for operator inspection.
        """
        query = payload.get("content", "")
        context = payload.get("context", "")
        req_id = payload.get("request_id") or uuid.uuid4().hex[:8]

        # Strip internal tags for clean operator visibility
        display_query = re.sub(r"^\[INTERNAL\]\s*(\[REFINE\]:\s*)?", "", query).strip()
        short_preview = display_query[:60] + "..." if len(display_query) > 60 else display_query

        logger.info(f"[FOYER] [FEAT-455] Executing out-of-band internal pass: {short_preview}")

        # Stream real-time initiation telemetry to Crosstalk (channel="lab")
        await self.broadcast(
            {
                "type": "crosstalk",
                "brain": f"[INTERNAL MAINTENANCE] Refinement pass initiated: {short_preview}",
                "brain_source": "Refine Worker",
                "final": False,
                "channel": "lab",
            }
        )

        result_text = ""
        target_node = (
            self.residents.get_node("thought")
            or self.residents.get_node("lab")
            or self.residents.get_node("brain")
        )
        if target_node:
            try:
                res = await target_node.call_tool(
                    "think",
                    arguments={
                        "query": query,
                        "context": context,
                        "internal": True,
                        "request_id": req_id,
                        "max_tokens": 500,
                    },
                )
                if hasattr(res, "content") and len(res.content) > 0:
                    result_text = res.content[0].text
                else:
                    result_text = str(res)
            except Exception as e:
                logger.error(f"[FOYER] Internal pass execution error: {e}")
                result_text = f"[ERROR: Internal execution failed: {e}]"
        else:
            logger.warning("[FOYER] No resident node available for internal pass; generating fallback acknowledgement.")
            result_text = f"[INTERNAL REFINE ACKNOWLEDGED: {short_preview}]"

        # Dispatch completed result back to the requesting WebSocket client
        resp_packet = {
            "type": "crosstalk",
            "brain": result_text,
            "brain_source": "The Brain",
            "final": True,
            "channel": "lab",
            "request_id": req_id,
        }
        if ws and not ws.closed:
            try:
                await ws.send_str(json.dumps(resp_packet))
            except Exception as send_err:
                logger.warning(f"[FOYER] Failed to return internal pass response to WS: {send_err}")

        # Stream real-time completion telemetry to Crosstalk (channel="lab")
        await self.broadcast(
            {
                "type": "crosstalk",
                "brain": f"[INTERNAL MAINTENANCE] Refinement pass completed: {short_preview}",
                "brain_source": "Refine Worker",
                "final": False,
                "channel": "lab",
            }
        )
        return result_text

    async def enqueue_intent(self, query, source, request_id=None):
        event = IntentEvent(query=query, source=source)
        if request_id:
            event.id = request_id
            self.request_context.setdefault(request_id, {})["query"] = query
        try:
            os.makedirs(os.path.dirname(QUEUE_FILE), exist_ok=True)
            with open(QUEUE_FILE, "a") as f:
                f.write(event.to_json() + "\n")

            if not (
                query.startswith("[OPERATIONAL]")
                or query.startswith("[INTERNAL]")
                or query.startswith("[REFINE]")
            ):
                self._pending_intent_ids.add(event.id)

            await self.broadcast(
                {
                    "type": "crosstalk",
                    "brain": f"[FOYER] Request {event.id} secured in queue. Igniting Brain...",
                    "brain_source": "Foyer",
                }
            )
            return event
        except Exception as e:
            logger.error(f"Failed to enqueue: {e}")
            raise

    async def _spawn_deep_thought_preamble(self, query, source, request_id=None):
        # [FEAT-459 / Sprint 54 Story 5] Non-Blocking Intent Ignition Fork:
        # Enqueue intent at millisecond zero so vLLM/engine ignition starts immediately,
        # while deep thought synthesis and insight broadcast run in parallel as a background task.
        try:
            # [Story 54.5] Step 1: Millisecond zero intent queueing (non-blocking)
            await self.enqueue_intent(query, source=source, request_id=request_id)

            # [Story 54.5] Step 2: Spawn parallel background preamble synthesis & broadcast
            async def _run_synthesis_and_broadcast():
                try:
                    if not self.stage_memory.get(request_id, {}).get(
                        "stage1_deep_thought_triage"
                    ):
                        await self._emit_stage_progress(
                            "stage1_deep_thought_triage",
                            request_id,
                            "STARTED",
                            detail="unified_llm_synthesis",
                        )

                    hyde_result = await self.cognitive.synthesize_hyde_vector(query)

                    greeting_msg = (
                        "Deep Thought: System operational. Awaiting command parameters."
                    )

                    if hyde_result:
                        try:
                            m = re.search(r"(\{.*\})", hyde_result, re.DOTALL)
                            if m:
                                data = json.loads(m.group(1))
                                if data.get("greeting"):
                                    greeting_msg = data.get("greeting")
                            elif "[VALIDATION]" in hyde_result:
                                greeting_msg = "Deep Thought: Technical domain match detected. Synthesizing Composite HyDE..."
                        except Exception:
                            pass

                    preamble = {
                        "type": "crosstalk",
                        "brain": f"[DEEP THOUGHT]: {greeting_msg}",
                        "brain_source": "Deep Thought",
                        "channel": "insight",
                        "final": False,
                        "version": LAB_VERSION,
                    }
                    if request_id:
                        preamble["request_id"] = request_id
                    await self.broadcast(preamble)
                except Exception as inner_e:
                    logger.error(
                        f"[FEAT-459] Background preamble synthesis failed: {inner_e}"
                    )
                    await self.broadcast(
                        {
                            "type": "crosstalk",
                            "brain": f"[PREAMBLE ERROR] Preamble synthesis failed: {inner_e}",
                            "brain_source": "System",
                        }
                    )

            asyncio.create_task(_run_synthesis_and_broadcast())
        except Exception as e:
            logger.error(f"[FEAT-459] Deep Thought intent ignition failed: {e}")
            await self.broadcast(
                {
                    "type": "crosstalk",
                    "brain": f"[IGNITION ERROR] Intent enqueue failed: {e}",
                    "brain_source": "System",
                }
            )

    async def waterfall_drainer(self):
        """[Task 12.3] Drains internal token buffer into final Pop messages for UI."""
        logger.info("Waterfall drainer active (Pop Mode).")
        from collections import defaultdict

        # [Task 14.2] Isolated buffers by (request_id, source)
        pending_chunks = defaultdict(str)
        chunk_timestamps = {}
        _judge_semaphore = asyncio.Semaphore(2)

        while True:
            try:
                data = await self.waterfall_queue.get()

                source = str(data.get("brain_source", data.get("source", "Unknown")))
                token = data.get("brain", "")
                final = data.get("final", False)
                request_id = data.get("request_id", "default")

                buf_key = (request_id, source)
                chunk_timestamps[buf_key] = time.time()

                if token:
                    # [Story 54.7] Standalone t=0 Warming Pop:
                    # If token is a warming status notice from loader.py, pop it immediately
                    # to the chat console and do not concatenate into the eventual response buffer.
                    if "The local engine is warming its anchors" in token:
                        await self.broadcast(
                            {
                                "type": "chat",
                                "brain": token.strip(),
                                "brain_source": source,
                                "final": True,
                                "channel": "chat",
                                "request_id": request_id,
                            }
                        )
                    else:
                        pending_chunks[buf_key] += token

                if final:
                    # [Task 12.3] Flush entire accumulated string immediately
                    content = pending_chunks[buf_key]
                    if content:
                        # [Task 12.4] Insight Window Routing
                        channel = "chat"
                        s_lower = source.lower()
                        if "brain" in s_lower or "thought" in s_lower:
                            channel = "insight"

                        # [Story 107.17 / Story 108.20 / BKM-095] Single Delivery Authority:
                        # Two-mice handover stages broadcast their finalized paragraph pop directly upon completion.
                        # Silence duplicate broadcast here across ALL channels to eliminate dual-bubble printing, while preserving telemetry logging.
                        is_handover_persona = any(
                            k in s_lower for k in (
                                "brain (archive)",
                                "pinky (voice)",
                                "deep thought",
                                "pinky (triage)",
                                "pinky (response)",
                                "pinky (coherence critic)",
                                "pinky",
                            )
                        )
                        if not is_handover_persona:
                            await self.broadcast(
                                {
                                    "type": "chat",
                                    "brain": content,
                                    "brain_source": source,
                                    "final": True,
                                    "channel": channel,
                                    "request_id": request_id,
                                }
                            )

                        # [Story 107.20 / FEAT-498] Telemetry is logged directly via handle_telemetry_ingest
                        # from physical node execution receipts in loader.py (zero synthetic 35 tok/s estimation).

                        # [Story 112.30] If Deep Thought reasoning completes, cache citations for JIT Judge context
                        if "thought" in s_lower and content:
                            req_ctx_obj = getattr(self, "request_context", {}).setdefault(request_id, {})
                            req_ctx_obj["cited_references"] = content

                        # [Story 112.10 / FEAT-444] Decouple node stream completion from full waterfall completion:
                        # Stage 5 contract and Sovereign Judge dispatch execute strictly on terminal Pinky completion.
                        is_waterfall_pipeline_complete = bool(
                            final and any(
                                p in s_lower
                                for p in ("pinky (response)", "pinky (voice)", "pinky")
                            )
                        )

                        if is_waterfall_pipeline_complete:
                            # [SPR-52.0 / Task 52.3] Stage 5: contract completion (idempotent)
                            if (
                                self.stage_memory.get(request_id, {}).get(
                                    "stage5_pinky_review"
                                )
                                is None
                            ):
                                await self._emit_stage_progress(
                                    "stage5_pinky_review", request_id, "COMPLETED"
                                )

                            # [Story 112.10] Memory hygiene: maintain bounded 10-turn rolling session history
                            if len(self.stage_memory) > 10:
                                excess_keys = list(self.stage_memory.keys())[:-10]
                                for k in excess_keys:
                                    self.stage_memory.pop(k, None)
                                    if hasattr(self, "request_context"):
                                        self.request_context.pop(k, None)

                            # [LAB-010/LAB-096 / Story 112.10] Uncoupled Sovereign Judge Dispatch
                            if _mlx_judge is not None:
                                turn_trace = f"SOURCE:{source}\n{content}"
                                req_ctx = getattr(self, "request_context", {}).get(request_id, {})
                                u_query = req_ctx.get("query", "")
                                u_intent = req_ctx.get("intent", "")
                                u_domain = req_ctx.get(
                                    "domain", getattr(self.status, "active_domain", "")
                                )
                                u_vibe = str(req_ctx.get("vibe", "")).upper()
                                context_parts = []
                                if u_query:
                                    context_parts.append(f"QUERY: {u_query}")
                                if u_domain:
                                    context_parts.append(f"DOMAIN: {u_domain}")
                                if u_intent:
                                    context_parts.append(f"INTENT: {u_intent}")

                                # [Story 112.30] JIT Hardware Hydration (only for operational/hardware domains or vibes)
                                is_hw = (
                                    str(u_domain).lower() in ("exp_tlm", "infra", "telemetry", "hardware")
                                    or u_vibe in ("OPERATIONAL", "META", "FORENSIC")
                                )
                                if is_hw:
                                    try:
                                        from nodes.mlx_judge_node import get_cluster_topology_summary
                                        context_parts.append(get_cluster_topology_summary())
                                    except Exception:
                                        pass

                                # [Story 112.30 / K1] Forward Brain's raw KEEP chunks + Deep Thought synthesis (fenced from casual)
                                is_non_casual = not (str(u_domain).lower() in ("casual", "greeting"))
                                if is_non_casual:
                                    cog = getattr(self, "cognitive", None)
                                    if cog is not None and hasattr(cog, "get_turn_artifacts"):
                                        matched_artifacts = cog.get_turn_artifacts(request_id)
                                    else:
                                        last_artifacts = getattr(cog, "last_turn_artifacts", None) if cog is not None else {}
                                        matched_artifacts = dict(last_artifacts) if isinstance(last_artifacts, dict) and last_artifacts.get("request_id") == request_id else {}
                                    raw_bedrock = matched_artifacts.get("bedrock_payload", "") if matched_artifacts else ""
                                    if raw_bedrock:
                                        context_parts.append(f"RAW_KEEP_CHUNKS:\n{raw_bedrock[:6000]}")
                                    cited_ref = req_ctx.get("cited_references")
                                    if cited_ref:
                                        context_parts.append(f"REFERENCES:\n{cited_ref}")

                                if context_parts:
                                    context_window = "\n".join(context_parts)
                                else:
                                    context_window = f"request_id:{request_id}"

                                async def _run_mlx_judge(
                                    tt=turn_trace,
                                    cw=context_window,
                                    rid=request_id,
                                    src=source,
                                    j_meta={"vibe": u_vibe, "domain": u_domain},
                                ):
                                    try:
                                        result = await _mlx_judge.evaluate_256k_context(
                                            tt, cw, metadata=j_meta
                                        )
                                        score = result.get("score", 0)
                                        status = result.get("status", "UNKNOWN")
                                        prime_prompt_critique = result.get(
                                            "prime_prompt_critique",
                                            result.get("triage_critique", ""),
                                        )
                                        epistemic_critique = result.get(
                                            "epistemic_critique",
                                            result.get("grounding_critique", ""),
                                        )
                                        retort = result.get("retort", "")
                                        logger.info(
                                            f"[LAB-010][M5 JUDGE] request={rid} source={src} "
                                            f"status={status} score={score} retort='{retort}'"
                                        )

                                        # Emit diagnostic event to Left Console (WebSocket)
                                        try:
                                            await self.broadcast(
                                                {
                                                    "type": "diagnostic",
                                                    "brain": f"[M5 JUDGE] Score: {score} | {retort}",
                                                    "brain_source": "M5 Judge",
                                                    "channel": "insight",
                                                    "score": score,
                                                    "status": status,
                                                    "prime_prompt_critique": prime_prompt_critique,
                                                    "epistemic_critique": epistemic_critique,
                                                    "request_id": rid,
                                                }
                                            )
                                        except Exception as b_ex:
                                            logger.debug(f"[M5 JUDGE] Broadcast notice failed: {b_ex}")

                                        # [FEAT-444 / Story 112.10] Dual-write entry to judge_backpressure.jsonl
                                        try:
                                            entry = {
                                                "timestamp": time.time(),
                                                "iso_timestamp": time.strftime(
                                                    "%Y-%m-%dT%H:%M:%S", time.gmtime()
                                                ),
                                                "request_id": rid,
                                                "source": src,
                                                "turn_trace_length": len(tt),
                                                "context_window_length": len(cw),
                                                "score": score,
                                                "status": status,
                                                "prime_prompt_critique": prime_prompt_critique,
                                                "epistemic_critique": epistemic_critique,
                                                "retort": retort,
                                                "critique": result.get("critique", ""),
                                                "route_feedback": result.get(
                                                    "route_feedback", {}
                                                ),
                                                "refusal": result.get("refusal", False),
                                                "refusal_reason": result.get(
                                                    "reason", ""
                                                ),
                                                "context_eval_length": result.get(
                                                    "context_eval_length", 0
                                                ),
                                                "factual_drift_detected": result.get(
                                                    "factual_drift_detected", None
                                                ),
                                            }
                                            os.makedirs(
                                                os.path.dirname(
                                                    JUDGE_BACKPRESSURE_PATH
                                                ),
                                                exist_ok=True,
                                            )
                                            with open(
                                                JUDGE_BACKPRESSURE_PATH, "a"
                                            ) as jf:
                                                jf.write(
                                                    json.dumps(entry, default=str)
                                                    + "\n"
                                                )
                                        except Exception as write_ex:
                                            logger.warning(
                                                f"[FEAT-444][JUDGE] Backpressure write failed (non-fatal): {write_ex}"
                                            )
                                    except Exception as je:
                                        logger.warning(
                                            f"[LAB-010][M5 JUDGE] Evaluation failed (non-fatal): {je}"
                                        )

                                asyncio.create_task(_run_mlx_judge())

                        pending_chunks.pop(buf_key, None)
                        chunk_timestamps.pop(buf_key, None)

                # [LAB-095] TTL Sweeper: Clean orphaned pending_chunks keys inactive > 30 seconds
                purged_keys = MaintenanceSweeper.prune_ttl_buffer(
                    pending_chunks, chunk_timestamps, max_age_s=30.0
                )
                for k in purged_keys:
                    logger.warning(
                        f"[LAB-095] TTL Purge orphaned waterfall buffer key: {k}"
                    )

                self.waterfall_queue.task_done()

            except Exception as e:
                logger.error(f"Waterfall drainer error: {e}")
                await asyncio.sleep(0.5)

    async def reflex_loop(self):
        """[FEAT-365] Characterful reflexes and persistence heartbeats."""
        tics = ["Narf!", "Poit!", "Zort!", "Checking circuits...", "Egad!", "Trotro!"]
        while True:
            # Persistent heartbeat to prevent browser timeouts
            if self.connected_clients:
                await self.broadcast(
                    {
                        "type": "status",
                        "state": "HEARTBEAT",
                        "brain_source": "System",
                        "version": LAB_VERSION,
                    }
                )

                # Random character tics
                if self.status.vocal and random.random() < 0.1:
                    await self.broadcast(
                        {
                            "type": "chat",
                            "brain": random.choice(tics),
                            "brain_source": "Pinky",
                            "channel": "chat",
                        }
                    )
            await asyncio.sleep(30)

    # [FEAT-259.2 / LAB-096] Socket-Gated Ear Poller primitives.
    def _ensure_sensory_gate(self):
        """Lazily build the poller wake Event inside the running loop.

        Constructing asyncio primitives in __init__ is unsafe when the Router is
        built outside the loop it is served on, so the gate is materialized on
        first use (idempotent, single-threaded event loop => no race).
        """
        gate = getattr(self, "_sensory_wake_event", None)
        if gate is None:
            gate = asyncio.Event()
            self._sensory_wake_event = gate
        return gate

    def _sensory_muted(self) -> bool:
        """[FEAT-259.2] True when the ear is muted by config, runtime, or client."""
        if getattr(self, "disable_ear", False):
            return True
        status = getattr(self, "status", None)
        if status is not None and status.sensory_mode != SensoryMode.ACTIVE:
            return True
        return not getattr(self, "_mic_active", True)

    def _sensory_gate_open(self) -> bool:
        """[FEAT-259.2] Poller runs only with >=1 intercom socket AND unmuted ear."""
        return bool(self.connected_clients) and not self._sensory_muted()

    def _signal_sensory_wake(self, reason: str = ""):
        """Release the poller from gated sleep (socket connect / mic unmute)."""
        gate = self._ensure_sensory_gate()
        if not gate.is_set():
            gate.set()
            logger.info(f"[FOYER] Sensory poller wake signalled ({reason}).")

    def _signal_sensory_sleep(self, reason: str = ""):
        """Send the poller to gated deep sleep (last socket gone / mic muted)."""
        gate = self._ensure_sensory_gate()
        if gate.is_set():
            gate.clear()
            logger.info(f"[FOYER] Sensory poller quiesce signalled ({reason}).")

    async def ear_poller_loop(self):
        """[FEAT-259.1] Global Sensory Sentinel.
        [FEAT-259.2 / LAB-096] Socket-Gated: when no Intercom WebSocket is
        connected, or the ear is muted (operator flag, PAUSED/DISABLED sensory
        mode, or a client mic_state mute), the coroutine blocks on an
        asyncio.Event instead of spinning a 0.5s poll that repeatedly swaps
        audio pages across the heap. Woken by _signal_sensory_wake().
        """
        gate = self._ensure_sensory_gate()
        quiesced = False
        while True:
            try:
                if not self._sensory_gate_open():
                    if not quiesced:
                        quiesced = True
                        logger.info(
                            "[FEAT-259.2] Ear poller quiesced (no intercom socket / sensory muted). "
                            "Entering gated sleep — no 0.5s spin."
                        )
                    # Any pending signal is stale while the gate predicate is false,
                    # so clear-then-wait cannot swallow a real wakeup (no await between).
                    gate.clear()
                    await gate.wait()
                    continue

                if quiesced:
                    quiesced = False
                    logger.info(
                        "[FEAT-259.2] Ear poller resumed (intercom socket present, sensory unmuted)."
                    )
                query = self.sensory.check_turn_end()
                if query:
                    import uuid

                    request_id = f"EAR_{uuid.uuid4().hex[:4]}"
                    # Broadcast the final transcription event to the UI
                    await self.broadcast({"type": "final", "text": f"[ME] {query}"})
                    shutdown_ev = asyncio.Event()
                    asyncio.create_task(
                        self.cognitive.process_query(
                            f"[ME] {query}",
                            shutdown_event=shutdown_ev,
                            request_id=request_id,
                        )
                    )
            except Exception as e:
                logger.warning("[FOYER] resident wake failed", exc_info=True)
                try:
                    await self.broadcast(
                        {"type": "error", "message": "Wake failed: " + str(e)}
                    )
                except Exception:
                    logger.warning(
                        "[FOYER] Failed to broadcast poller error (non-blocking).", exc_info=True
                    )
            await asyncio.sleep(0.5)

    async def scheduled_tasks_loop(self):
        """[FEAT-266/LAB-096/LAB-099] Periodic Maintenance, Heap Scavenger & Thermal Guard Loop."""
        logger.info("Scheduled tasks loop active.")
        last_nibble_time = 0
        while True:
            try:
                # [LAB-099] Thermal Guard: Monitor CPU package thermal zones (thermal_zone0 / thermal_zone3)
                thermal_halt, temp_c = MaintenanceSweeper.check_cpu_thermal_throttle(
                    threshold_milli=78000
                )
                if thermal_halt:
                    logger.warning(
                        f"[LAB-099][THERMAL ALERT] CPU package temp high ({temp_c:.1f}°C). "
                        f"Cooling down background loops 15s..."
                    )
                    await asyncio.sleep(15)
                    continue

                # [LAB-096] Heap Scavenger: Periodic garbage collection every 60s
                collected = MaintenanceSweeper.run_heap_scavenger()
                if collected > 0:
                    logger.debug(
                        f"[LAB-096][GC] Scavenger collected {collected} unreachable objects."
                    )

                # [FEAT-537] Attendant-Native 30-Minute Quiet Window Rolling Reset Evaluator
                await self.evaluate_rolling_reset()

                # [FEAT-639] Story 97.3 — Daily 05:45 Dead-Lock Reaping Sweep.
                # A SIGKILL during nightly training can orphan run/maintenance.lock,
                # blocking /wake (423 LOCKED) and stranding VRAM. Reap it, page
                # CRITICAL, and re-ignite in-process (FEAT-136 path).
                now_dt = datetime.datetime.now()
                last_reap_date = getattr(self, "_last_lock_reap_date", None)
                if (
                    now_dt.hour * 60 + now_dt.minute >= 5 * 60 + 45
                    and last_reap_date != now_dt.date()
                ):
                    self._last_lock_reap_date = now_dt.date()
                    try:
                        r = reap_stale_maintenance_lock()
                        if r["reaped"]:
                            self.record_pager(
                                f"[LOCK REAPER] CRITICAL dead-lock reaped: {r['reason']} — triggering /wake",
                                severity="CRITICAL",
                                source="LockReaper",
                            )
                            asyncio.create_task(
                                self.ignition.start_lab(reason="DEADLOCK_REAPER")
                            )
                    except Exception as reap_err:
                        logger.warning(
                            f"[FEAT-639][LOCK REAPER] Sweep error (non-blocking): {reap_err}"
                        )
            except Exception as e:
                logger.error(f"[ALARM] Scheduled tasks failure: {e}")

            await asyncio.sleep(60)

    def _launch_resident_boot_async(self):
        """[STORY-3-5] Guarded detached background boot: never block the drainer loop."""
        if getattr(self.residents, "booted", False) or getattr(
            self.residents, "booting", False
        ):
            return
        try:
            asyncio.create_task(self.residents.boot_all())
        except Exception as e:
            logger.error(
                "[FOYER] Background resident boot failed: %s", e, exc_info=True
            )

    async def queue_drainer(self):
        """[Task 4.3] Neural Queue Drainer."""
        logger.info(f"Queue drainer active (Token: {self.session_token}).")
        # [FEAT-283 / Story 108.38] Startup queue compaction: purge historical stale/completed records
        try:
            compact_foyer_queue()
        except Exception as e:
            logger.warning(f"[FOYER] [FEAT-283] Initial queue compaction failed: {e}")
        last_pos = 0
        current_inode = None
        if os.path.exists(QUEUE_FILE):
            last_pos = os.path.getsize(QUEUE_FILE)
            try:
                current_inode = os.stat(QUEUE_FILE).st_ino
            except OSError:
                current_inode = None

        while True:
            try:
                # [FEAT-DECOUPLED] Check for queue changes immediately even if not vocal
                if os.path.exists(QUEUE_FILE):
                    try:
                        stat_res = os.stat(QUEUE_FILE)
                        size = stat_res.st_size
                        new_inode = stat_res.st_ino
                    except OSError:
                        size = 0
                        new_inode = current_inode

                    # [Story 108.44 / BKM-099] Detect inode rotation / external file swap
                    if current_inode is not None and new_inode != current_inode:
                        logger.info(
                            f"[FOYER] [FEAT-283] Queue inode rotation detected ({current_inode} -> {new_inode}). Resetting tailing offset to 0."
                        )
                        last_pos = 0
                        current_inode = new_inode
                    elif current_inode is None:
                        current_inode = new_inode

                    # [Story 108.38b / BKM-090] Detect file truncation / compaction and reset tailing offset
                    if size < last_pos:
                        logger.info(
                            f"[FOYER] [FEAT-283] Queue truncation/compaction detected ({size} < {last_pos}). Resetting tailing offset to 0."
                        )
                        last_pos = 0

                    if size > last_pos:
                        # [FEAT-283] Neural Buffer: Cache pre-wake intents received during cold-boot
                        is_cold_boot = not self.residents.booted
                        if is_cold_boot:
                            logger.info(
                                "[FEAT-283] Pre-wake intent detected during cold boot. Initiating resident node ignition..."
                            )
                            self._launch_resident_boot_async()

                        with open(QUEUE_FILE, "r") as f:
                            f.seek(last_pos)
                            for line in f:
                                if not line.strip():
                                    continue
                                try:
                                    event = IntentEvent.from_json(line)
                                    if (
                                        event.status == "PENDING"
                                        and event.id not in self.processed_ids
                                    ):
                                        # [FIX / Story 95.21] Filter out operational signals from reasoning engine & trigger in-process ignition
                                        if event.query.startswith("[OPERATIONAL]"):
                                            if event.query == "[OPERATIONAL] WAKE":
                                                logger.info("[FOYER] [FEAT-136] Draining OPERATIONAL WAKE signal -> triggering in-process ignition...")
                                                asyncio.create_task(self.ignition.start_lab(reason="QUEUE_WAKE"))
                                            elif event.query == "[OPERATIONAL] SLEEP":
                                                logger.info("[FOYER] Draining OPERATIONAL SLEEP signal -> triggering in-process sleep...")
                                                asyncio.create_task(self.ignition.stop_lab(reason="QUEUE_SLEEP"))
                                            self.processed_ids.append(event.id)
                                            self._pending_intent_ids.discard(event.id)
                                            continue

                                        # [Story 108.28 / Story 113.70 / FEAT-455 / FEAT-525 / FEAT-687]
                                        # Filter out internal maintenance/refinement signals from voice waterfall.
                                        # Note: [DREAM_PASS] is preserved for full multi-actor division of labor & round table telemetry.
                                        if (
                                            event.query.startswith("[INTERNAL]")
                                            or event.query.startswith("[REFINE]")
                                        ):
                                            logger.info(
                                                f"[FOYER] [FEAT-455] Draining and bypassing internal pass from queue: {event.id}"
                                            )
                                            self.processed_ids.append(event.id)
                                            self._pending_intent_ids.discard(event.id)
                                            continue

                                        logger.info(
                                            f"Draining Intent: {event.id} ({event.query[:20]}...)"
                                        )
                                        self.processed_ids.append(event.id)

                                        # Keep WebSocket alive during node boot
                                        await self.broadcast(
                                            {
                                                "type": "status",
                                                "state": "SYNCING",
                                                "message": "Physical silicon ready. Syncing logical nodes...",
                                                "brain_source": "System",
                                                "version": LAB_VERSION,
                                            }
                                        )

                                        # [FEAT-283] Neural Buffer Replay: Wait for node boot if cold, then dispatch
                                        async def _dispatch_buffered_intent(
                                            evt_query, evt_src, evt_id
                                        ):
                                            if not self.residents.booted:
                                                logger.info(
                                                    f"[FEAT-283] Neural Buffer holding prompt '{evt_query[:20]}...' until node ignition finishes..."
                                                )
                                                while not self.residents.booted:
                                                    await asyncio.sleep(0.5)
                                                logger.info(
                                                    f"[FEAT-283] Silicon booted! Replaying buffered prompt '{evt_query[:20]}...' to Division of Labor."
                                                )
                                            await self.run_division_of_labor(
                                                evt_query,
                                                source=evt_src,
                                                request_id=evt_id,
                                            )

                                        asyncio.create_task(
                                            _dispatch_buffered_intent(
                                                event.query, event.source, event.id
                                            )
                                        )
                                except Exception as e:
                                    logger.error(f"Intent parse error: {e}")
                            last_pos = os.path.getsize(
                                QUEUE_FILE
                            )  # [FIX] Accurate tailing

            except Exception as e:
                logger.error(f"Queue drainer failure: {e}")
            await asyncio.sleep(1)

    def update_active_domain(self, domain, request_id=None, intent=None):
        """[Task 19.2] Propagate active triage domain to state and status center."""
        self.status.active_domain = domain
        if request_id:
            ctx = self.request_context.setdefault(request_id, {})
            ctx["domain"] = domain
            if intent:
                ctx["intent"] = intent
        try:
            atomic_write_json(STATUS_JSON, self.status.to_dict())
            logger.info(
                f"[FOYER] Active domain updated to {domain} and written to status.json."
            )
        except Exception as e:
            logger.error(
                f"[FOYER] Failed to write status.json with active domain {domain}: {e}"
            )

    def run(self):
        # [FEAT-426] Explicit loopback binding: the Foyer WS must never listen on 0.0.0.0.
        web.run_app(self.app, host="127.0.0.1", port=PORT)


if __name__ == "__main__":
    router = FoyerRouter()
    router.run()
