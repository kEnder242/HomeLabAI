# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import asyncio
import fcntl
import json
import logging
import os
import subprocess
import sys
import time

import psutil

# Add src to path for common imports
V5_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.dirname(V5_DIR)
LAB_DIR = os.path.dirname(SRC_DIR)
if SRC_DIR not in sys.path:
    sys.path.append(SRC_DIR)

from infra.pager_relay import trigger_pager

from v5.common.types import IntentEvent, LabStatus, get_active_model_name

# [Task 4.4] V5 Ignition: The physical Hardware Guardian
# Objective: Manage silicon state and certify ALARM tasks.

VRAM_LOCK_FILE = "/tmp/lab_vram.lock"
WORKSPACE_DIR = os.path.expanduser("~/Dev_Lab/Portfolio_Dev")
DATA_DIR = os.path.join(WORKSPACE_DIR, "field_notes/data")
STATUS_JSON = os.path.join(DATA_DIR, "status.json")
QUEUE_FILE = os.path.join(DATA_DIR, "foyer_queue.jsonl")
MAINTENANCE_LOCK = os.path.join(DATA_DIR, "maintenance.lock")
GEM_REFINER = os.path.join(WORKSPACE_DIR, "field_notes/refine_gem.py")

INFRA_CONFIG = os.path.expanduser("~/Dev_Lab/HomeLabAI/config/infrastructure.json")


def get_unified_base_model():
    """[FEAT-030 / LAB-003] Read config/infrastructure.json and resolve the active unified base model."""
    try:
        if os.path.exists(INFRA_CONFIG):
            with open(INFRA_CONFIG, "r") as f:
                data = json.load(f)
                eng = data.get("inference_engine", {})
                mode = eng.get("mode", "moe-cuda-rpc")
                if mode != "vllm":
                    mode_model = eng.get(mode.replace("-", "_"), {}).get("model")
                    if mode_model:
                        return mode_model
                manifest = data.get("model_manifest", {})
                unified_key = manifest.get(
                    "local-unified-base",
                    manifest.get("unified-base", "MiniCPM5-15B-A2.5B"),
                )
                return manifest.get(unified_key, unified_key)
    except Exception:
        pass
    return "MiniCPM5-15B-A2.5B"


# [FEAT-122] Kernel-Level Visibility
try:
    import setproctitle
except ImportError:
    setproctitle = None


class IgnitionManager:
    def __init__(self, status=None, residents=None):
        # Rename process only if running standalone
        if setproctitle and status is None:
            setproctitle.setproctitle("acme_ignition_v5")

        self.status = status if status is not None else LabStatus()
        self.residents = residents
        self._vram_lock_fd = None
        from collections import deque

        self.processed_ids = deque(
            maxlen=1000
        )  # [Task 6.3] Hygiene: Prevent memory leaks
        self.last_induction = None
        self.last_induction_date = None  # [FEAT-289] Atomic Induction
        self.last_activity_time = time.time()  # [Task 4.1] Idle tracking
        # [FEAT-302] & [FEAT-323] Recovery backoff attributes
        self.recovery_attempts = 0
        self.cooldown_until = 0.0
        self.operational_start_time = 0.0
        self.recovery_in_progress = False
        self._ignition_lock = asyncio.Lock()
        self._consecutive_engine_misses = 0
        # [LAB-120 / SPR-116.15] Server-start silicon sanity state (zero green lies)
        self.silicon_health = "UNKNOWN"
        self.arc_rebar_gb = None
        self.silicon_warnings = []

    def verify_silicon_rebar_and_initrd(self) -> dict:
        """[LAB-120 / SPR-116.15] Run Arc B580 ReBAR + next-boot initrd DSDT check on every server start.

        Sets self.status.state = 'DEGRADED' (never green-lying OPERATIONAL) if live BAR2 < 16 GiB,
        and populates self.silicon_warnings for status.json / status.html Discrepancy Sentry.
        """
        warnings = []
        rebar_ok = True
        rebar_gb = None

        # 1. Live Arc B580 BAR2 >= 16 GiB check
        try:
            from infra.standalone_accountability_watchdog import check_arc_b580_rebar

            res = check_arc_b580_rebar()
            bar2_mb = float(res.get("bar2_mb", 0.0) or 0.0)
            rebar_gb = round(bar2_mb / 1024.0, 2)
            rebar_ok = bool(res.get("passed", False))
            if not rebar_ok:
                msg = f"[SILICON_REGRESSION] {res.get('detail', 'Arc B580 Small BAR detected')}"
                warnings.append(msg)
                logging.error(f"[IGNITION] {msg}")
                self.record_pager(msg, severity="CRITICAL", source="IgnitionManager")
        except Exception as e:
            logging.debug(f"[IGNITION] Arc B580 ReBAR startup check skipped: {e}")

        # 2. Pre-reboot initrd DSDT check (only on hosts carrying /boot/acpi_override.cpio)
        try:
            if os.path.exists("/boot/acpi_override.cpio"):
                kver = os.uname().release
                initrd_path = f"/boot/initrd.img-{kver}"
                if os.path.exists(initrd_path):
                    with open(initrd_path, "rb") as f_in:
                        proc = subprocess.run(
                            ["cpio", "-it"],
                            stdin=f_in,
                            capture_output=True,
                            text=True,
                            timeout=5,
                        )
                    has_dsdt = "kernel/firmware/acpi/DSDT.aml" in (proc.stdout or "").splitlines()
                    if not has_dsdt:
                        msg = (
                            f"[SILICON_REGRESSION] Next-boot {initrd_path} is missing "
                            "kernel/firmware/acpi/DSDT.aml — run /etc/initramfs/post-update.d/99-acpi-override-rebar before rebooting [LAB-120]"
                        )
                        warnings.append(msg)
                        logging.warning(f"[IGNITION] {msg}")
                        self.record_pager(msg, severity="WARNING", source="IgnitionManager")
        except Exception as e:
            logging.debug(f"[IGNITION] Next-boot initrd DSDT check skipped: {e}")

        self.arc_rebar_gb = rebar_gb
        self.silicon_warnings = warnings
        self.silicon_health = "DEGRADED" if (not rebar_ok or warnings) else "NOMINAL"
        self.status.arc_rebar_gb = self.arc_rebar_gb
        self.status.silicon_warnings = list(self.silicon_warnings)
        self.status.silicon_health = self.silicon_health

        if not rebar_ok and self.status.state == "OPERATIONAL":
            self.status.state = "DEGRADED"

        return {
            "silicon_health": self.silicon_health,
            "arc_rebar_gb": self.arc_rebar_gb,
            "silicon_warnings": list(self.silicon_warnings),
            "rebar_ok": rebar_ok,
        }

    def record_pager(self, message, severity="INFO", source="LabAttendant"):
        """[Task 9.9] Centralized Pager Logging."""
        trigger_pager(message, severity=severity, source=source)

    async def journal_monitor(self):
        """[Task 9.10] Interleaved System Logs: Bridges journalctl to Pager."""
        logging.info("[IGNITION] Journal monitor started.")
        # Filter for interesting non-lab services
        cmd = ["journalctl", "-f", "-n", "0", "--no-pager"]

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )

            while True:
                line = await process.stdout.readline()
                if not line:
                    break
                text = line.decode().strip()

                # Pattern Matching for "Interleaved" logs
                # [USER DIRECTIVE] Show what the lab is doing - do NOT filter out
                # internal lab chatter (python3/acme_foyer/acme_ignition).
                if any(
                    x in text
                    for x in [
                        "Started",
                        "Stopped",
                        "error",
                        "failed",
                        "offline",
                        "online",
                    ]
                ):
                    # Extract source (crude heuristic)
                    try:
                        parts = text.split("z87-Linux ")
                        if len(parts) > 1:
                            content = parts[1]
                            source = content.split("[")[0].split(":")[0].strip()
                            msg = (
                                content.split(": ", 1)[1] if ":" in content else content
                            )
                            self.record_pager(msg[:200], source=source)
                    except Exception:
                        pass
        except Exception as e:
            logging.error(f"[IGNITION] Journal monitor failed: {e}")

    def _acquire_vram_lock(self):
        """[FEAT-287] Mutual Exclusion (Ignition Mutex)."""
        try:
            if self._vram_lock_fd is None:
                self._vram_lock_fd = open(VRAM_LOCK_FILE, "w")
            fcntl.flock(self._vram_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            logging.info("[IGNITION] VRAM Mutex acquired.")
            return True
        except OSError:
            logging.warning("[IGNITION] VRAM Mutex busy (locked by another process).")
            return False

    def _release_vram_lock(self):
        if self._vram_lock_fd is not None:
            try:
                fcntl.flock(self._vram_lock_fd, fcntl.LOCK_UN)
                logging.info("[IGNITION] VRAM Mutex released.")
            except Exception:
                pass

    def _kill_stale_vllm(self):
        """[Story 111.11] Symmetrically stop inference engine and RPC servers via engine_ctl.sh."""
        engine_script = os.path.join(LAB_DIR, "src/engine_ctl.sh")
        if os.path.exists(engine_script):
            try:
                subprocess.run(["bash", engine_script, "stop"], cwd=LAB_DIR, check=False)
            except Exception as e:
                logging.debug(f"[IGNITION] engine_ctl.sh stop failed in stale cleanup: {e}")
        else:
            # Fallback legacy kill if engine_ctl.sh not present
            pid_file = os.path.join(LAB_DIR, "run/vllm.pid")
            if os.path.exists(pid_file):
                try:
                    with open(pid_file, "r") as f:
                        pid = int(f.read().strip())
                    if psutil.pid_exists(pid):
                        subprocess.run(["sudo", "kill", "-9", str(pid)], check=False)
                    os.remove(pid_file)
                except Exception:
                    pass
            subprocess.run(["sudo", "pkill", "-9", "-f", "vllm.entrypoints.openai.api_server"], check=False)
            subprocess.run(["sudo", "pkill", "-9", "-f", "VLLM::EngineCore"], check=False)
            subprocess.run(["sudo", "pkill", "-9", "-f", "llama-server"], check=False)
            subprocess.run(["sudo", "pkill", "-9", "-f", "ggml-rpc-server"], check=False)

        # Verify port 8088 is free
        import time
        time.sleep(1)
        try:
            import urllib.request
            import urllib.error
            req = urllib.request.Request("http://localhost:8088/v1/models", method="HEAD")
            with urllib.request.urlopen(req, timeout=2) as resp:
                logging.debug(f"[IGNITION] Port 8088 may still be in use after kill (status {resp.status})")
        except (urllib.error.URLError, ConnectionRefusedError, TimeoutError):
            logging.debug("[IGNITION] Port 8088 verified free after kill")
        except Exception as e:
            logging.debug(f"[IGNITION] Port check error after kill: {e}")


    async def start_lab(self, reason="INTENT"):
        """[FEAT-265.8] Ignition sequence."""
        # [FEAT-690] Concurrency guard: serialize all ignition attempts so
        # start_lab can never overlap with itself (e.g. main_loop boot task vs
        # ZOMBIE_8088_RECOVERY task).
        async with self._ignition_lock:
            return await self._start_lab_impl(reason)

    async def _start_lab_impl(self, reason="INTENT"):
        """[FEAT-265.8] Ignition sequence implementation (lock held by caller)."""
        # [Task 1.4] Concurrency guard: Do not double-boot while an ignition is actively in-flight
        if self.status.state == "WAKING":
            return True

        # [FEAT-125] Smart-Reuse Protocol (Warm Start): Probe physical port 8088 before trusting in-memory state
        try:
            req = urllib.request.Request("http://localhost:8088/v1/models")
            with urllib.request.urlopen(req, timeout=1) as resp:
                if resp.status == 200:
                    self.status.state = "OPERATIONAL"
                    self.status.engine_up = True
                    self.status.vocal = True
                    self.operational_start_time = time.time()
                    self.recovery_in_progress = False
                    self.verify_silicon_rebar_and_initrd()
                    self.update_status_file()
                    logging.info(
                        f"[IGNITION] [FEAT-125] vLLM already active on port 8088. Warm-start transition to {self.status.state} (silicon={self.silicon_health})."
                    )
                    return True
        except Exception:
            pass

        # [FEAT-125] Zombie Operational Guard: If status was OPERATIONAL but vLLM port 8088 is dead, re-initiate physical ignition
        if self.status.state == "OPERATIONAL":
            logging.warning(
                "[IGNITION] [FEAT-125] Status was OPERATIONAL but vLLM port 8088 is unreachable. Resetting to COLD for physical ignition."
            )
            self.status.state = "COLD"
            self.status.engine_up = False

        # [FEAT-302] Adaptive Cooldown Tracking
        now = time.time()
        if now < self.cooldown_until:
            remaining = int(self.cooldown_until - now)
            logging.warning(
                f"[IGNITION] Ignition request rejected. Cooldown active. Try again in {remaining}s."
            )
            return False

        if not self._acquire_vram_lock():
            # [FEAT-125] Fallback check: If lock acquisition failed because another process is managing silicon, verify if vLLM is active
            try:
                import urllib.request
                req = urllib.request.Request("http://localhost:8088/v1/models")
                with urllib.request.urlopen(req, timeout=1) as resp:
                    if resp.status == 200:
                        self.status.state = "OPERATIONAL"
                        self.status.engine_up = True
                        self.status.vocal = True
                        self.operational_start_time = time.time()
                        self.recovery_in_progress = False
                        self.verify_silicon_rebar_and_initrd()
                        self.update_status_file()
                        logging.info(
                            f"[IGNITION] [FEAT-125] VRAM Mutex held by companion, but vLLM active on port 8088. Warm-start transition to {self.status.state} (silicon={self.silicon_health})."
                        )
                        return True
            except Exception:
                pass
            return False

        self.recovery_in_progress = True
        self.status.state = "WAKING"
        self.update_status_file()
        logging.info(f"[IGNITION] Waking physical silicon for: {reason}")
        self.record_pager(f"IGNITION_START ({reason})", severity="INFO")

        # [Task 12.1] KENDER Parallel Warmup
        async def _bg_prime_kender():
            try:
                import json

                import aiohttp

                kender_ip = "192.168.1.26"
                try:
                    infra_path = os.path.join(LAB_DIR, "config/infrastructure.json")
                    if os.path.exists(infra_path):
                        with open(infra_path, "r") as f:
                            infra = json.load(f)
                            kender_ip = (
                                infra.get("hosts", {})
                                .get("KENDER", {})
                                .get("ip_hint", kender_ip)
                            )
                except Exception:
                    pass

                # Ping KENDER with qwen3.8:nothink to force VRAM load [FEAT-582 / FEAT-586]
                payload = {
                    "model": "qwen3.8:nothink",
                    "prompt": "ping",
                    "stream": False,
                    "options": {"num_predict": 1},
                }
                async with aiohttp.ClientSession() as session:
                    t_prime_start = time.perf_counter()
                    async with session.post(
                        f"http://{kender_ip}:11434/api/generate",
                        json=payload,
                        timeout=aiohttp.ClientTimeout(sock_connect=1.0, total=30),
                    ) as r:
                        t_prime_elapsed = round((time.perf_counter() - t_prime_start) * 1000, 1)
                        if r.status == 200:
                            logging.info(
                                f"[IGNITION] KENDER Parallel Warmup SUCCESS (model=qwen3.8:nothink, latency={t_prime_elapsed}ms)."
                            )
                        else:
                            logging.info(
                                f"[IGNITION] Backup KENDER offline/unreachable (status {r.status}); skipping optional Ollama warmup."
                            )
            except Exception as e:
                logging.info(
                    f"[IGNITION] Backup KENDER offline/unreachable ({type(e).__name__}: {e or 'timeout'}); skipping optional Ollama warmup."
                )

        asyncio.create_task(_bg_prime_kender())

        # [Story 116.9] Nudge the primary M5 Air awake in parallel with the Kender warmup (fire-and-forget, never awaited).
        try:
            from infra.engine_client import wake_m5_air

            wake_m5_air()
        except Exception:
            pass

        try:
            # Physical hardware ignition via canonical engine_ctl.sh
            engine_script = os.path.join(LAB_DIR, "src/engine_ctl.sh")
            if not os.path.exists(engine_script):
                engine_script = os.path.join(LAB_DIR, "src/start_vllm.sh")
            env = os.environ.copy()
            env["LAB_ATTENDANT_SPAWN"] = "1"
            logging.info(
                f"[IGNITION] Spawning inference engine via {engine_script} (Attendant Authorized)..."
            )

            subprocess.Popen(["bash", engine_script, "start"], cwd=LAB_DIR, env=env)

            # Poll for API readiness and perform cognitive vocality check
            api_ready = False
            for _ in range(360):  # Up to 30 minutes at 5s polling intervals
                try:
                    import json
                    import urllib.request

                    # 1. Basic model list check (port binding check)
                    req_models = urllib.request.Request(
                        "http://localhost:8088/v1/models"
                    )
                    with urllib.request.urlopen(req_models, timeout=2) as resp_models:
                        if resp_models.status != 200:
                            raise Exception(
                                f"Model list returned status {resp_models.status}"
                            )

                    # 2. Cognitive probe: Force-check real text generation
                    payload = {
                        "model": "unified-base",
                        "messages": [
                            {
                                "role": "user",
                                "content": "Respond with the word SUCCESS.",
                            }
                        ],
                        "max_tokens": 10,
                        "temperature": 0.0,
                    }
                    data_bytes = json.dumps(payload).encode("utf-8")
                    req_chat = urllib.request.Request(
                        "http://localhost:8088/v1/chat/completions",
                        data=data_bytes,
                        headers={"Content-Type": "application/json"},
                    )
                    with urllib.request.urlopen(req_chat, timeout=5) as response:
                        if response.status == 200:
                            api_ready = True
                            logging.info(
                                "[IGNITION] Cognitive probe SUCCESS. Engine is vocal."
                            )
                            break
                        else:
                            raise Exception(
                                f"Cognitive probe returned status {response.status}"
                            )
                except Exception as e:
                    logging.debug(f"[IGNITION] API probe failed (retrying): {e}")
                    await asyncio.sleep(5)

            if not api_ready:
                logging.error(
                    "[IGNITION] vLLM failed to bind port 8088 within 5 minutes."
                )
                self.record_pager(
                    "[VLLM_BIND_FAIL] vLLM failed to bind port 8088 within 5 minutes. Silicon in ERROR state.",
                    severity="CRITICAL",
                    source="IgnitionManager",
                )
                self.recovery_attempts += 1
                cooldown = 5 + (self.recovery_attempts * 120)
                self.cooldown_until = time.time() + cooldown
                self.status.state = "ERROR"
                self.recovery_in_progress = False
                self._kill_stale_vllm()  # Kill any remaining vLLM processes
                self._release_vram_lock()  # Release on failure
                self.update_status_file()
                return False


            self.status.state = "OPERATIONAL"
            self.status.engine_up = True
            self.status.vocal = True
            self.operational_start_time = time.time()
            self.recovery_in_progress = False
            self.verify_silicon_rebar_and_initrd()
            logging.info(f"[IGNITION] Physical silicon is READY (state={self.status.state}, silicon={self.silicon_health}).")

            # [FEAT-629 / BKM-066] Verify active inference engine on port 8088 and report status to Pager
            try:
                import urllib.request
                import json

                engine_mode = "vllm"
                if os.path.exists(INFRA_CONFIG):
                    try:
                        with open(INFRA_CONFIG, "r") as f:
                            engine_mode = json.load(f).get("inference_engine", {}).get("mode", "vllm")
                    except Exception:
                        pass

                req = urllib.request.Request("http://localhost:8088/v1/models")
                with urllib.request.urlopen(req, timeout=2) as r:
                    if r.status == 200:
                        m_data = json.loads(r.read().decode("utf-8"))
                        loaded_ids = [m.get("id") for m in m_data.get("data", [])]
                        if engine_mode == "vllm":
                            expected_adapters = ["cli_voice_v1", "lab_history_v1", "triage_v1", "reviewer_v1"]
                            missing_adapters = [a for a in expected_adapters if a not in loaded_ids]
                            if missing_adapters:
                                loaded_str = ", ".join([a for a in loaded_ids if a in expected_adapters]) or "none"
                                self.record_pager(
                                    f"[VLLM_LORA_DEGRADED] Missing or failed LoRA adapters on ignition: {', '.join(missing_adapters)} (Loaded: {loaded_str})",
                                    severity="WARNING",
                                    source="vLLM",
                                )
                            else:
                                self.record_pager(
                                    f"[VLLM_LORA_READY] All {len(expected_adapters)} canonical LoRA adapters loaded successfully.",
                                    severity="INFO",
                                    source="vLLM",
                                )
                        else:
                            # [LAB-122] Heterogeneous MoE / Native Engine check
                            unified_model = get_unified_base_model()
                            active_model_name = get_active_model_name()
                            has_base = any(
                                m in loaded_ids
                                for m in [active_model_name, "MiniCPM5-15B-A2.5B", "unified-base", "local", unified_model]
                            )
                            if has_base:
                                self.record_pager(
                                    f"[ENGINE_READY] Unified inference engine active on port 8088 (mode: {engine_mode}, model: {loaded_ids[0] if loaded_ids else 'unified-base'}).",
                                    severity="INFO",
                                    source="IgnitionManager",
                                )
                            else:
                                self.record_pager(
                                    f"[ENGINE_DEGRADED] Engine active on port 8088 but base model not found (Loaded: {', '.join(loaded_ids) or 'none'})",
                                    severity="WARNING",
                                    source="IgnitionManager",
                                )
            except Exception as le:
                logging.debug(f"[IGNITION] Adapter audit probe note: {le}")

            # [Task 6.6] Lock is NOT released here; it is held while OPERATIONAL
            self.update_status_file()
            return True
        except Exception:
            self.recovery_attempts += 1
            cooldown = 5 + (self.recovery_attempts * 120)
            self.cooldown_until = time.time() + cooldown
            self.recovery_in_progress = False
            self.status.state = "ERROR"
            self._release_vram_lock()  # Release on crash
            self.update_status_file()
            raise

    def check_operational_engine_liveness(self) -> bool:
        """[FEAT-690] Verify the inference engine is truly live on port 8088."""
        import urllib.request
        import urllib.error

        try:
            req = urllib.request.Request("http://127.0.0.1:8088/v1/models")
            with urllib.request.urlopen(req, timeout=2) as resp:
                if resp.status != 200:
                    return False
        except (urllib.error.URLError, ConnectionRefusedError, TimeoutError, OSError):
            return False
        except Exception:
            return False

        # PID-reuse guard: if a pid file exists, the process must be the engine.
        pid_candidates = [
            os.path.join(LAB_DIR, "run/vllm.pid"),
            "/tmp/vllm.pid",
        ]
        pid_file = next((p for p in pid_candidates if os.path.exists(p)), None)
        if pid_file is not None:
            try:
                with open(pid_file, "r") as f:
                    pid = int(f.read().strip())
                if psutil.pid_exists(pid):
                    cmdline = psutil.Process(pid).cmdline()
                    if not any(
                        "llama-server" in c or "vllm" in c for c in cmdline
                    ):
                        return False
                else:
                    return False
            except Exception:
                return False

        return True

    async def handle_operational_liveness_tick(self):
        """[FEAT-690] Operational-state liveness watchdog tick (30s cadence)."""
        if self.check_operational_engine_liveness():
            self._consecutive_engine_misses = 0
            return

        self._consecutive_engine_misses += 1
        if self._consecutive_engine_misses < 3:
            return

        self._consecutive_engine_misses = 0
        self.status.engine_up = False
        self.status.vocal = False
        self.status.state = "DEGRADED"
        self.update_status_file()
        logging.warning(
            "[FEAT-035] [FEAT-690] Engine :8088 unreachable for 3 consecutive ticks"
        )

        maintenance_lock = os.path.join(DATA_DIR, "maintenance.lock")
        if not os.path.exists(maintenance_lock) and not self.recovery_in_progress:
            asyncio.create_task(self.start_lab(reason="ZOMBIE_8088_RECOVERY"))

    def update_status_file(self):
        """[FEAT-265] Multi-host status synchronization."""
        self.status.timestamp = time.time()

        # [Task 9.7] Live Telemetry Polling
        try:
            vm = psutil.virtual_memory()
            self.status.ram_pct = vm.percent
            self.status.available_ram = round(vm.available / (1024**3), 2)
            import pynvml

            try:
                pynvml.nvmlInit()
                handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                info = pynvml.nvmlDeviceGetMemoryInfo(handle)
                self.status.vram_used = int(info.used // 1024**2)
                self.status.vram_total = int(info.total // 1024**2)
            except Exception:
                pass
        except Exception:
            pass

        # [FEAT-323] Expose recovery info to status
        self.status.recovery_level = self.recovery_attempts
        self.status.recovery_in_progress = self.recovery_in_progress

        # [LAB-120 / SPR-116.16] Never publish silicon_health=UNKNOWN when operational
        if self.silicon_health == "UNKNOWN":
            self.verify_silicon_rebar_and_initrd()
        self.status.silicon_health = self.silicon_health
        self.status.arc_rebar_gb = self.arc_rebar_gb
        self.status.silicon_warnings = list(self.silicon_warnings)

        try:
            payload = self.status.to_dict()
            # [LAB-120 / SPR-116.15] Expose silicon ReBAR/initrd health to status.json & status.html (zero green lies)
            payload["silicon_health"] = self.silicon_health
            payload["arc_rebar_gb"] = self.arc_rebar_gb
            payload["silicon_warnings"] = list(self.silicon_warnings)
            if isinstance(payload.get("vitals"), dict):
                payload["vitals"]["silicon_health"] = self.silicon_health
                payload["vitals"]["arc_rebar_gb"] = self.arc_rebar_gb
                if self.silicon_health == "DEGRADED" and payload["vitals"].get("mode") == "OPERATIONAL":
                    payload["vitals"]["mode"] = "DEGRADED"
            try:
                from infra.live_telemetry import merge_live_benchmarks

                merge_live_benchmarks(payload)
            except Exception:
                pass
            tmp_status = STATUS_JSON + ".tmp"
            with open(tmp_status, "w") as f:
                json.dump(payload, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_status, STATUS_JSON)

            # [Task 6.2] Latency: Async status push
            def _push_update():
                try:
                    import requests

                    requests.post(
                        "http://localhost:8765/status_update",
                        json=self.status.to_dict(),
                        timeout=0.5,
                    )
                except Exception:
                    pass

            loop = asyncio.get_event_loop()
            if loop.is_running():
                loop.run_in_executor(None, _push_update)
            else:
                _push_update()
        except Exception as e:
            logging.warning(f"[IGNITION] Failed to update status.json: {e}")

    async def stop_lab(self, reason="AFK", target_state="HIBERNATING"):
        """[Task 4.1] Stable Hibernation: Strict subprocess termination."""
        logging.info(f"[IGNITION] Initiating Deep Sleep: {reason}")
        self.record_pager(f"HIBERNATION_START ({reason})", severity="INFO")

        # 1. Clean shutdown of logical nodes & engine
        try:
            if hasattr(self, "residents") and self.residents:
                # Direct non-blocking teardown if resident manager reference exists
                import asyncio

                if asyncio.iscoroutinefunction(
                    getattr(self.residents, "shutdown", None)
                ):
                    asyncio.create_task(self.residents.shutdown())
        except Exception as e:
            logging.debug(f"[IGNITION] Resident shutdown error: {e}")

        # 2. Symmetrical teardown of engine & RPC via engine_ctl.sh
        engine_script = os.path.join(LAB_DIR, "src/engine_ctl.sh")
        if os.path.exists(engine_script):
            try:
                logging.info(f"[IGNITION] Symmetrically stopping engine via {engine_script}...")
                subprocess.run(["bash", engine_script, "stop"], cwd=LAB_DIR, check=False)
            except Exception as e:
                logging.warning(f"[IGNITION] engine_ctl.sh stop failed: {e}")
        else:
            # Fallback legacy kill if engine_ctl.sh not found
            try:
                pid_file = os.path.join(LAB_DIR, "run/vllm.pid")
                if os.path.exists(pid_file):
                    with open(pid_file, "r") as f:
                        pid = int(f.read().strip())
                    logging.info(f"[IGNITION] Sending SIGKILL to legacy PID: {pid}")
                    subprocess.run(["sudo", "kill", "-9", str(pid)], check=False)
                    os.remove(pid_file)
            except Exception as e:
                logging.debug(f"[IGNITION] PID-based kill failed: {e}")
            subprocess.run(["sudo", "pkill", "-9", "-f", "vllm.entrypoints.openai.api_server"], check=False)
            subprocess.run(["sudo", "pkill", "-9", "-f", "VLLM::EngineCore"], check=False)
            subprocess.run(["sudo", "pkill", "-9", "-f", "llama-server"], check=False)
            subprocess.run(["sudo", "pkill", "-9", "-f", "ggml-rpc-server"], check=False)

        # 3. Generic Physical Telemetry Verification (VRAM < 500 MB)
        try:
            res = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, check=False
            )
            vram_mb = int(res.stdout.strip().split("\n")[0]) if res.stdout.strip() else 0
            logging.info(f"[IGNITION] Post-hibernation RTX 2080 Ti VRAM: {vram_mb} MiB")
        except Exception:
            pass

        # 4. Reset Status
        self.status.state = target_state
        self.status.engine_up = False
        self.status.vocal = False
        self._release_vram_lock()  # [Task 6.6] Release silicon lock on deep sleep
        self.update_status_file()
        logging.info("[IGNITION] Deep Sleep confirmed. VRAM released.")
        return True

    async def queue_watcher(self):
        """[Task 4.3] Monitors the foyer queue for new intent."""
        logging.info("[IGNITION] Queue watcher started.")
        last_pos = 0

        while True:
            try:
                if os.path.exists(QUEUE_FILE):
                    size = os.path.getsize(QUEUE_FILE)
                    if size < last_pos:
                        logging.info(f"[IGNITION] Queue file compacted/truncated ({size} < {last_pos}); resetting read offset to 0.")
                        last_pos = 0
                    if size > last_pos:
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
                                        logging.info(
                                            f"[IGNITION] New Intent Detected: {event.id} (State: {self.status.state})"
                                        )
                                        self.processed_ids.append(event.id)
                                        self.last_activity_time = (
                                            time.time()
                                        )  # Reset idle timer

                                        # Handle remote control operational intents
                                        if event.query.startswith("[OPERATIONAL]"):
                                            op = event.query.split(" ")[1]
                                            if op == "SLEEP":
                                                asyncio.create_task(
                                                    self.stop_lab(
                                                        reason="REMOTE_SLEEP",
                                                        target_state="HIBERNATING",
                                                    )
                                                )
                                            elif op == "SHUTDOWN":
                                                asyncio.create_task(
                                                    self.stop_lab(
                                                        reason="REMOTE_SHUTDOWN",
                                                        target_state="OFFLINE",
                                                    )
                                                )
                                            elif op == "LOCK":
                                                # [FEAT-639] Create maintenance lock file with PID payload
                                                try:
                                                    with open(MAINTENANCE_LOCK, "w") as f:
                                                        f.write(f"pid={os.getpid()}\ntimestamp={int(time.time())}\nservice=ignition_manager\n")
                                                except Exception:
                                                    pass
                                                self.status.state = "MAINTENANCE"
                                                self.update_status_file()
                                            elif op == "WAKE":
                                                self.last_activity_time = (
                                                    time.time()
                                                )  # [Task 15.3] Reset timer for ALL wake attempts
                                                if os.path.exists(MAINTENANCE_LOCK):
                                                    try:
                                                        os.remove(MAINTENANCE_LOCK)
                                                    except Exception:
                                                        pass
                                                if self.status.state not in [
                                                    "OPERATIONAL",
                                                    "WAKING",
                                                ]:
                                                    logging.info(
                                                        f"[IGNITION] Triggering wake task for {event.id}..."
                                                    )
                                                    asyncio.create_task(
                                                        self.start_lab(
                                                            reason=f"INTENT_{event.id}"
                                                        )
                                                    )
                                                else:
                                                    logging.info(
                                                        f"[IGNITION] Lab already {self.status.state}. Skipping ignition."
                                                    )
                                        # Normal intents
                                        elif self.status.state not in [
                                            "OPERATIONAL",
                                            "WAKING",
                                        ]:
                                            logging.info(
                                                f"[IGNITION] Triggering ignition task for {event.id}..."
                                            )
                                            asyncio.create_task(
                                                self.start_lab(
                                                    reason=f"INTENT_{event.id}"
                                                )
                                            )
                                        else:
                                            logging.info(
                                                f"[IGNITION] Lab already {self.status.state}. Skipping ignition."
                                            )
                                except Exception as e:
                                    logging.error(
                                        f"[IGNITION] Intent processing error: {e}"
                                    )

                            last_pos = f.tell()
            except Exception as e:
                logging.warning(f"[IGNITION] Queue watcher error: {e}")
            await asyncio.sleep(1)

    def get_foyer_clients_sync(self) -> int:
        """Query Foyer status to get active client count (Synchronous)."""
        import json
        import urllib.request

        try:
            url = "http://127.0.0.1:8765/status"
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=1.0) as response:
                if response.status == 200:
                    data = json.loads(response.read().decode("utf-8"))
                    return data.get("connected_clients", 0)
        except Exception:
            pass
        return 0

    async def get_foyer_clients(self) -> int:
        """Query Foyer status to get active client count."""
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self.get_foyer_clients_sync)

    async def is_engine_active(self) -> bool:
        """
        [FEAT-374] Tiered Idle Verification Pattern
        Checks Tier 1 (TCP connections on port 8088) and Tier 2 (vLLM metrics).
        Returns True if active, False if idle.
        """
        if self.operational_start_time > 0:
            uptime = time.time() - self.operational_start_time
            if uptime < 60:  # 60s settle window
                logging.info("[IGNITION] Settle window active. Deferring idle check.")
                return True

        pid_file = os.path.join(LAB_DIR, "run/vllm.pid")
        if not os.path.exists(pid_file):
            return False

        try:
            with open(pid_file, "r") as f:
                vllm_pid = int(f.read().strip())

            if not psutil.pid_exists(vllm_pid):
                return False

            vllm_proc = psutil.Process(vllm_pid)
            conns = vllm_proc.connections(kind="tcp")

            # Look for established connections on local port 8088
            active_conns = [
                c for c in conns if c.status == "ESTABLISHED" and c.laddr.port == 8088
            ]

            if not active_conns:
                logging.info(
                    "[IGNITION] Tier 1: Zero connections on port 8088. Engine is idle."
                )
                return False

            logging.info(
                f"[IGNITION] Tier 1: {len(active_conns)} connections detected on port 8088. Escalating to Tier 2..."
            )

        except Exception as e:
            logging.warning(
                f"[IGNITION] Tier 1 check failed: {e}. Escalating to Tier 2."
            )

        # Tier 2: Check vLLM metrics
        import urllib.request

        try:
            url = "http://localhost:8088/metrics"
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=3) as response:
                content = response.read().decode("utf-8")

            num_running = 0.0
            num_waiting = 0.0

            for line in content.splitlines():
                if line.startswith("vllm:num_requests_running") or line.startswith(
                    "vllm_num_requests_running"
                ):
                    parts = line.rsplit(" ", 1)
                    if len(parts) == 2:
                        num_running = float(parts[1])
                elif line.startswith("vllm:num_requests_waiting") or line.startswith(
                    "vllm_num_requests_waiting"
                ):
                    parts = line.rsplit(" ", 1)
                    if len(parts) == 2:
                        num_waiting = float(parts[1])

            if num_running > 0 or num_waiting > 0:
                logging.info(
                    f"[IGNITION] Tier 2: Active requests detected (running={num_running}, waiting={num_waiting}). Keeping awake."
                )
                return True

            logging.info(
                "[IGNITION] Tier 2: No running or waiting requests in vLLM. Engine is idle."
            )
            return False

        except Exception as e:
            logging.warning(
                f"[IGNITION] Tier 2 metrics check failed: {e}. Assuming active to be safe."
            )
            return True

    async def continuous_burn_loop(self):
        """[FEAT-266] Periodic Maintenance (ALARM tasks)."""
        import datetime

        logging.info("[IGNITION] Continuous Burn loop active.")
        while True:
            try:
                now = datetime.datetime.now()
                today = now.date()

                # 1. AFK Hibernation (Task 4.1)
                # [FEAT-517] Master Hibernation Gate: bypass AFK shutdown if disabled
                _hib_enabled = True
                if os.path.exists(INFRA_CONFIG):
                    try:
                        with open(INFRA_CONFIG, "r") as _icf:
                            _hib_enabled = (
                                json.load(_icf)
                                .get("hibernation", {})
                                .get("enabled", True)
                            )
                    except Exception:
                        pass

                if not _hib_enabled:
                    # Hibernation disabled: stay operational and skip AFK stop
                    idle_time = 0
                else:
                    idle_time = time.time() - self.last_activity_time
                    foyer_clients = await self.get_foyer_clients()

                    # [FEAT-455] Extended Idle Window: 600s (10 min) base timeout
                    # Extra 5 minutes (300s) if there is an active client connection (total 900s / 15 min)
                    effective_timeout = 600
                    if foyer_clients > 0:
                        effective_timeout += 300

                    if (
                        idle_time > effective_timeout
                        and self.status.state == "OPERATIONAL"
                    ):
                        if await self.is_engine_active():
                            # Reset idle timer because engine is active
                            self.last_activity_time = time.time()
                            logging.info(
                                f"[IGNITION] Resetting idle timer (foyer_clients={foyer_clients}) due to active engine."
                            )
                        else:
                            logging.info(
                                f"[IGNITION] Idle timeout reached ({idle_time:.1f}s > {effective_timeout}s, foyer_clients={foyer_clients}). Hibernating..."
                            )
                            await self.stop_lab(reason="AFK_TIMEOUT")

                # 2. Daily Induction Window (02:00 - 04:00)
                disable_lock_path = "/home/jallred/Dev_Lab/Portfolio_Dev/field_notes/data/disable_induction.lock"
                is_window = (2 <= now.hour < 4) and not os.path.exists(
                    disable_lock_path
                )
                if is_window and self.last_induction_date != today:
                    # [FEAT-289] Atomic Induction: Mark today as started
                    self.last_induction_date = today
                    logging.info("[ALARM] Entering Daily Induction Window...")
                    self.record_pager(
                        "Daily Induction Window [OPEN]", source="Induction"
                    )

                    # Try to acquire silicon mutex
                    if self._acquire_vram_lock():
                        try:
                            # [Task 1.2] Pre-Forge Dataset Refresh
                            logging.info("[ALARM] Step 0: Pre-Forge Dataset Refresh...")
                            self.record_pager(
                                "Step 0: Pre-Forge Dataset Refresh [START]",
                                source="Induction",
                            )

                            # Sequential dataset prep runs
                            subprocess.run(
                                [
                                    sys.executable,
                                    os.path.join(
                                        LAB_DIR, "src/forge/extract_gemini_prompts.py"
                                    ),
                                ],
                                env=os.environ.copy(),
                            )
                            subprocess.run(
                                [
                                    sys.executable,
                                    os.path.join(
                                        LAB_DIR, "src/forge/refine_prompts.py"
                                    ),
                                ],
                                env=os.environ.copy(),
                            )
                            subprocess.run(
                                [
                                    sys.executable,
                                    os.path.join(LAB_DIR, "src/forge/dream_voice.py"),
                                ],
                                env=os.environ.copy(),
                            )
                            subprocess.run(
                                [
                                    sys.executable,
                                    os.path.join(
                                        LAB_DIR, "src/forge/build_lora_datasets.py"
                                    ),
                                ],
                                env=os.environ.copy(),
                            )

                            # Step 1: Nightly Recruiter
                            logging.info("[ALARM] Step 1: Nightly Recruiter...")
                            self.record_pager(
                                "Step 1: Nightly Recruiter [START]", source="Induction"
                            )
                            subprocess.run(
                                [
                                    sys.executable,
                                    os.path.join(LAB_DIR, "src/acme_lab.py"),
                                    "--trigger-task",
                                    "recruiter",
                                ],
                                env=os.environ.copy(),
                            )

                            # Step 2: Hierarchy Refactor
                            logging.info("[ALARM] Step 2: Hierarchy Refactor...")
                            self.record_pager(
                                "Step 2: Hierarchy Refactor [START]", source="Induction"
                            )
                            subprocess.run(
                                [
                                    sys.executable,
                                    os.path.join(LAB_DIR, "src/acme_lab.py"),
                                    "--trigger-task",
                                    "lab",
                                ],
                                env=os.environ.copy(),
                            )

                            # Step 3: Sequenced Batch Forge
                            logging.info("[ALARM] Step 3: Sequenced Batch Forge...")
                            self.record_pager(
                                "Step 3: Sequenced Batch Forge [START]",
                                source="Induction",
                            )
                            subprocess.run(
                                [
                                    sys.executable,
                                    os.path.join(LAB_DIR, "src/acme_lab.py"),
                                    "--trigger-task",
                                    "forge",
                                ],
                                env=os.environ.copy(),
                            )

                            self.record_pager(
                                "Full Induction Cycle [COMPLETE]", source="Induction"
                            )
                        finally:
                            self._release_vram_lock()
                            self.status.timestamp = time.time()
                    else:
                        logging.warning(
                            "[ALARM] Silicon busy (Mutex Locked). Deferring induction."
                        )
                        self.last_induction_date = None

                # 3. Slow Burn: Idle GEM Refinement
                idle_time = time.time() - self.status.timestamp
                if idle_time > 3600 and self.status.state == "HIBERNATING":
                    logging.info(
                        "[IGNITION] System Idle > 1hr. Triggering Quiet Refinement..."
                    )
                    if self._acquire_vram_lock():
                        try:
                            refiner = GEM_REFINER
                            if os.path.exists(refiner):
                                logging.info(f"[IGNITION] Running {refiner}...")
                                subprocess.run(
                                    [sys.executable, refiner, "--one-turn"],
                                    env=os.environ.copy(),
                                )
                            else:
                                logging.warning(
                                    f"[IGNITION] Refiner script not found at {refiner}"
                                )
                        finally:
                            self._release_vram_lock()
                            self.status.timestamp = time.time()

            except Exception as e:
                logging.error(f"[ALARM] Continuous Burn failure: {e}")

            await asyncio.sleep(300)

    async def main_loop(self):
        logging.info("[IGNITION] V5 Ignition Manager Active.")
        # [LAB-120 / SPR-116.16] Populate silicon health immediately on boot
        self.verify_silicon_rebar_and_initrd()
        # [LAB-110B] Direct-to-Online Boot Ignition
        try:
            if os.path.exists(INFRA_CONFIG):
                with open(INFRA_CONFIG, "r") as f:
                    _cfg = json.load(f)
                _hib_enabled = _cfg.get("hibernation", {}).get("enabled", True)
                _residency = _cfg.get(
                    "daytime_node_residency",
                    _cfg.get("hibernation", {}).get("daytime_node_residency", ""),
                )
                if not _hib_enabled or _residency == "PERMANENT_RESIDENT":
                    logging.info(
                        f"[IGNITION] Permanent residency detected (hibernation={_hib_enabled}, residency='{_residency}'). Scheduling direct-to-online start_lab."
                    )
                    asyncio.create_task(
                        self.start_lab(reason="BOOT_PERMANENT_RESIDENT")
                    )
        except Exception as e:
            logging.error(
                f"[IGNITION] Failed to evaluate direct-to-online boot condition: {e}"
            )

        asyncio.create_task(self.queue_watcher())
        asyncio.create_task(self.continuous_burn_loop())
        asyncio.create_task(self.journal_monitor())
        while True:
            # [FEAT-125] Background silicon liveness probe: If engine is up on 8088, ensure state reflects OPERATIONAL
            if self.status.state not in ["OPERATIONAL", "WAKING"]:
                try:
                    import urllib.request
                    req = urllib.request.Request("http://localhost:8088/v1/models")
                    with urllib.request.urlopen(req, timeout=1) as resp:
                        if resp.status == 200:
                            self.status.state = "OPERATIONAL"
                            self.status.engine_up = True
                            self.status.vocal = True
                            if self.operational_start_time == 0:
                                self.operational_start_time = time.time()
                            self.recovery_in_progress = False
                            self.verify_silicon_rebar_and_initrd()
                            logging.info(
                                f"[IGNITION] [FEAT-125] Live vLLM detected on port 8088. Synchronized state to {self.status.state} (silicon={self.silicon_health})."
                            )
                except Exception:
                    pass
            elif self.status.state == "OPERATIONAL":
                await self.handle_operational_liveness_tick()

            # [FEAT-302] Stability Latch: Reset backoff if stable for >5m
            if self.status.state == "OPERATIONAL" and self.operational_start_time > 0:
                stable_dur = time.time() - self.operational_start_time
                if stable_dur > 300 and self.recovery_attempts > 0:
                    logging.info(
                        f"[IGNITION] Silicon Stability Verified ({int(stable_dur)}s). Resetting recovery backoff."
                    )
                    self.recovery_attempts = 0
            self.update_status_file()
            await asyncio.sleep(30)


if __name__ == "__main__":
    manager = IgnitionManager()
    asyncio.run(manager.main_loop())
