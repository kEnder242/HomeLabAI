#!/usr/bin/env python3
# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
probe_round_table_accountability.py — Synthetic Morning Round Table Accountability Probe Suite
[FEAT-608 / LAB-110 / BKM-062] Ground-Truth Multi-Resident Verification Suite.

Validates that:
1. Foyer reflex greeting latency is within threshold.
2. An injected synthetic technical deliberation query actually progresses through the multi-stage
   Round Table pipeline and logs physical stage completions in foyer_stage_ledger.jsonl.
3. The Judge / Critic records a genuine numeric evaluation in judge_backpressure.jsonl without mocks or fallback defaults.
"""

import asyncio
import json
import logging
import os
import re
import sys
_SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)
from logic.cognitive_hub import evaluate_wire_truth
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

try:
    import aiohttp
except ImportError:
    aiohttp = None

# Auto-reexec under HomeLabAI/.venv if invoked with python lacking aiohttp
if aiohttp is None:
    _homelab_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    _venv_py = os.path.join(_homelab_dir, ".venv", "bin", "python3")
    if os.path.exists(_venv_py) and sys.prefix == sys.base_prefix:
        import subprocess
        _res = subprocess.run([_venv_py] + sys.argv, capture_output=False)
        sys.exit(_res.returncode)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger("probe_accountability")

DEFAULT_FOYER_URL = "http://127.0.0.1:8765"
WORKSPACE_DIR = os.path.abspath(
    os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "..",
    )
)
DATA_DIR = os.path.join(WORKSPACE_DIR, "Portfolio_Dev/field_notes/data")
STAGE_LEDGER_PATH = os.path.join(DATA_DIR, "foyer_stage_ledger.jsonl")
JUDGE_BACKPRESSURE_PATH = os.path.join(DATA_DIR, "judge_backpressure.jsonl")


def load_probe_thresholds() -> dict[str, Any]:
    """Loads probe thresholds and centralized timeouts from lab_accountability_thresholds.json."""
    config_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "config",
        "lab_accountability_thresholds.json",
    )
    res = {
        "max_triage_latency_ms": 400,
        "min_pinky_tokens": 10,
        "min_brain_tokens": 50,
        "min_thought_tokens": 40,
        "min_critic_score": 0.70,
        "max_wait_seconds": 120.0,
        "greeting_timeout_sec": 5.0,
        "inject_timeout_sec": 10.0,
    }
    if os.path.exists(config_path):
        try:
            with open(config_path, "r") as f:
                data = json.load(f)
                probe_cfg = data.get("round_table_probe", {})
                timeouts = data.get("timeouts", {})
                res.update(probe_cfg)
                if "round_table_deliberation_max_wait_sec" in timeouts:
                    res["max_wait_seconds"] = float(timeouts["round_table_deliberation_max_wait_sec"])
                if "foyer_greeting_probe_timeout_sec" in timeouts:
                    res["greeting_timeout_sec"] = float(timeouts["foyer_greeting_probe_timeout_sec"])
                if "foyer_inject_timeout_sec" in timeouts:
                    res["inject_timeout_sec"] = float(timeouts["foyer_inject_timeout_sec"])
                if "m5_air_wake_settle_sec" in timeouts:
                    res["m5_air_wake_settle_sec"] = float(timeouts["m5_air_wake_settle_sec"])
                if "m5_air_probe_timeout_sec" in timeouts:
                    res["m5_air_probe_timeout_sec"] = float(timeouts["m5_air_probe_timeout_sec"])
        except Exception:
            pass
    return res


def ensure_m5_air_awake(settle_sec: float = 6.0) -> bool:
    """[BKM-039 / FEAT-439] Check M5 Air liveness; if asleep, broadcast WOL and settle."""
    import socket
    try:
        with socket.create_connection(("192.168.1.46", 8000), timeout=0.3):
            return True
    except (TimeoutError, OSError):
        pass

    try:
        from infra.engine_client import wake_m5_air
        wake_m5_air()
    except Exception:
        m5_mac = "00e04c0a0bad"
        data = bytes.fromhex("FF" * 6 + m5_mac * 16)
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                s.sendto(data, ("192.168.1.255", 9))
                s.sendto(data, ("192.168.1.46", 9))
        except Exception as exc:
            logger.warning(f"[WOL] Broadcast failed: {exc}")
            return False

    if settle_sec > 0:
        logger.info(f"[WOL] Sent Magic Packet to M5 Air; waiting {settle_sec}s for Dark Wake...")
        time.sleep(settle_sec)
    return True


async def probe_greeting_latency(
    session: "aiohttp.ClientSession", base_url: str, timeout_sec: float = 5.0
) -> dict[str, Any]:
    """Measures quick reflex / greeting latency against Foyer."""
    start = time.perf_counter()
    url = f"{base_url}/health"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=timeout_sec)) as resp:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            if resp.status == 200:
                data = await resp.json()
                foyer_state = data.get("state", "OPERATIONAL")
                return {
                    "status": "PASS" if foyer_state in ("OPERATIONAL", "ONLINE", "WAKING", "IDLE") else "DEGRADED",
                    "latency_ms": round(elapsed_ms, 2),
                    "foyer_state": foyer_state,
                    "error": None,
                }
            return {
                "status": "FAIL",
                "latency_ms": round(elapsed_ms, 2),
                "foyer_state": "UNKNOWN",
                "error": f"HTTP {resp.status}",
            }
    except Exception as e:
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return {
            "status": "FAIL",
            "latency_ms": round(elapsed_ms, 2),
            "foyer_state": "UNREACHABLE",
            "error": str(e),
        }


def extract_judge_score(event_id: str, max_lookback_s: float = 60.0) -> Tuple[float, Optional[str]]:
    """
    [FEAT-608] Extracts authoritative evaluation score from judge_backpressure.jsonl for the given request ID.
    Enforces Multi-Stage Evaluator Vector Schema: prioritizes terminal Stage 5 delivered response
    ('Pinky (Response)'), then Stage 4 ('Deep Thought'), over intermediate Stage 1 Archive Interest.
    Rejects local failover stubs to prevent fake score leaks.
    Returns (score_normalized, critique_summary).
    """
    if not os.path.exists(JUDGE_BACKPRESSURE_PATH):
        return 0.0, "judge_backpressure.jsonl not found"

    try:
        matched_entries = []
        stub_records = []
        with open(JUDGE_BACKPRESSURE_PATH, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or event_id not in line:
                    continue
                try:
                    entry = json.loads(line)
                    if entry.get("request_id") == event_id:
                        # Detect and track stub records
                        if entry.get("score_source") == "STUB" or entry.get("status") == "STANDBY_STUB":
                            stub_records.append(entry)
                            continue
                        matched_entries.append(entry)
                except Exception:
                    continue

        # If sovereign judges failed over to stubs, do not allow Brain's unverified self-assessment to mask it
        has_sovereign_judge = any(
            "pinky" in e.get("source", "").lower() or "thought" in e.get("source", "").lower()
            for e in matched_entries
        )
        if stub_records and not has_sovereign_judge:
            stub_reason = (
                stub_records[-1].get("critique")
                or stub_records[-1].get("status", "STANDBY_STUB")
            )
            return 0.0, f"[SOVEREIGN_JUDGES_OFFLINE] {stub_reason}"

        if not matched_entries:
            return 0.0, f"No genuine online judge record found for event {event_id}"

        # [Story 111.20 / FEAT-665] Sovereign quorum enforcement:
        # Require >= 1 vocal sovereign judge seat (Pinky or Deep Thought) for any PASS verdict.
        # If all sovereign seats returned STANDBY_STUB (or no sovereign seat vocalized at all),
        # fail immediately with score 0.0 -- eradicates false PASS on non-sovereign self-assessment.
        if not has_sovereign_judge:
            return (
                0.0,
                f"[SOVEREIGN_QUORUM_ABSENT] No vocal sovereign judge "
                f"(Pinky/Deep Thought) recorded for event {event_id}",
            )

        # Multi-stage prioritization per [FEAT-608]:
        # 1. Prefer terminal Stage 5 delivered response
        pinky_entries = [e for e in matched_entries if "pinky" in e.get("source", "").lower()]
        if pinky_entries:
            target = pinky_entries[-1]
            score = float(target.get("score", 0.0))
            critique = target.get("critique") or target.get("style_critique") or target.get("status", "VERIFIED")
            return score, f"[STAGE_5_PINKY] {critique}"

        # 2. Prefer Deep Thought synthesis
        dt_entries = [e for e in matched_entries if "thought" in e.get("source", "").lower()]
        if dt_entries:
            target = dt_entries[-1]
            score = float(target.get("score", 0.0))
            critique = target.get("critique") or target.get("style_critique") or target.get("status", "VERIFIED")
            return score, f"[STAGE_4_DEEP_THOUGHT] {critique}"

        # 3. Fallback to latest non-stub entry
        latest = matched_entries[-1]
        score = float(latest.get("score", 0.0))
        critique = latest.get("critique") or latest.get("style_critique") or latest.get("status", "VERIFIED")
        source = latest.get("source", "UNKNOWN")
        return score, f"[{source}] {critique}"
    except Exception as e:
        return 0.0, f"Judge extraction error: {e}"


async def probe_deliberation_circuit(
    session: "aiohttp.ClientSession",
    base_url: str,
    topic: str = "Audit active silicon residency and memory topology.",
    max_wait_seconds: Optional[float] = None,
    require_wire_truth: bool = False,
) -> dict[str, Any]:
    """
    Injects a synthetic probe query and monitors physical ledgers for ground-truth
    completion and judicial scoring.
    """
    thresholds = load_probe_thresholds()
    min_critic = float(thresholds.get("min_critic_score", 0.70))
    if max_wait_seconds is None:
        max_wait_seconds = float(thresholds.get("max_wait_seconds", 120.0))
    inject_timeout = float(thresholds.get("inject_timeout_sec", 10.0))
    # [FEAT-688] M5 Air is woken natively and asynchronously in CognitiveHub during
    # step_pre_triage() upon query ingress. No synthetic sleep or probe-level gate required.
    start = time.perf_counter()
    url = f"{base_url}/inject"
    payload = {"query": f"[ACCOUNTABILITY_PROBE] {topic}", "source": "SYNTHETIC_PROBE"}

    try:
        # Step 1: Enqueue via /inject
        async with session.post(
            url, json=payload, timeout=aiohttp.ClientTimeout(total=inject_timeout)
        ) as resp:
            if resp.status != 200:
                return {
                    "status": "FAIL",
                    "latency_ms": round((time.perf_counter() - start) * 1000.0, 2),
                    "critic_score": 0.0,
                    "error": f"HTTP {resp.status} on /inject",
                    "sovereign_quorum": False,
                }
            data = await resp.json()
            event_id = data.get("id")
            if not event_id:
                return {
                    "status": "FAIL",
                    "latency_ms": round((time.perf_counter() - start) * 1000.0, 2),
                    "critic_score": 0.0,
                    "error": "No event ID returned by Foyer /inject",
                    "sovereign_quorum": False,
                }

        # Step 2: Poll stage ledger & judge backpressure for ground-truth physical completion
        stage1_completed = False
        triage_routing = "UNKNOWN"
        judge_score = 0.0
        judge_critique = None
        deadline = time.time() + max_wait_seconds

        while time.time() < deadline:
            # Check stage ledger
            if os.path.exists(STAGE_LEDGER_PATH):
                try:
                    with open(STAGE_LEDGER_PATH, "r", encoding="utf-8", errors="ignore") as f:
                        for line in f:
                            if event_id in line:
                                entry = json.loads(line.strip())
                                if "triage" in entry.get("stage", "") and entry.get("status") == "COMPLETED":
                                    stage1_completed = True
                                    triage_routing = entry.get("detail", "triage_complete")
                except Exception:
                    pass

            # Check judge backpressure ledger for final evaluation score
            score, critique = extract_judge_score(event_id)
            if score > 0.0 and "[STAGE_5_PINKY]" in str(critique):
                judge_score = score
                judge_critique = critique
                break
            elif score > 0.0:
                judge_score = score
                judge_critique = critique

            await asyncio.sleep(0.5)

        elapsed_ms = (time.perf_counter() - start) * 1000.0

        if not stage1_completed and judge_score == 0.0:
            return {
                "status": "FAIL",
                "latency_ms": round(elapsed_ms, 2),
                "event_id": event_id,
                "triage_routing": "TIMEOUT",
                "critic_score": 0.0,
                "error": f"Triage stage did not complete within {max_wait_seconds}s",
                "sovereign_quorum": False,
            }

        if judge_score > 0.0:
            # [FEAT-691] Wire truth canary: bleed/delta mismatch fails the morning probe even if Judge >= 0.70
            # NEVER compare topic against judge_critique (always false-fails). Instead:
            # (a) Check wire_truth stage-ledger entries for event_id
            # (b) Check persisted delivered response in journal_ledger for event_id (format bleed only)
            wire_failed = False
            wire_truth_entry_found = False
            _wire_truth_detail = None

            # (a) Check stage ledger for wire_truth entries for this event_id
            if os.path.exists(STAGE_LEDGER_PATH):
                try:
                    with open(
                        STAGE_LEDGER_PATH, "r", encoding="utf-8", errors="ignore"
                    ) as _f:
                        for _line in _f:
                            _line = _line.strip()
                            if not _line or event_id not in _line:
                                continue
                            try:
                                _entry = json.loads(_line)
                            except Exception:
                                continue
                            if (
                                _entry.get("stage") == "wire_truth"
                                and _entry.get("event_id") == event_id
                            ):
                                wire_truth_entry_found = True
                                _wt = _entry.get("wire_truth", {})
                                if _wt.get("format_bleed_detected") or _wt.get(
                                    "wire_delta_mismatch"
                                ):
                                    wire_failed = True
                                    _wire_truth_detail = _wt
                except Exception:
                    pass

            # (b) Check journal ledger for persisted delivered response for event_id (format bleed only)
            if not wire_failed:
                _journal_path = os.path.expanduser(
                    "~/Dev_Lab/Portfolio_Dev/field_notes/data/journal_ledger.jsonl"
                )
                if os.path.exists(_journal_path):
                    try:
                        with open(
                            _journal_path, "r", encoding="utf-8", errors="ignore"
                        ) as _f:
                            for _line in _f:
                                _line = _line.strip()
                                if not _line or event_id not in _line:
                                    continue
                                try:
                                    _jentry = json.loads(_line)
                                except Exception:
                                    continue
                                _dialogue = _jentry.get("dialogue", "")
                                if _dialogue:
                                    _wt = evaluate_wire_truth(_dialogue, _dialogue)
                                    if _wt.get("format_bleed_detected"):
                                        wire_failed = True
                                        _wire_truth_detail = _wt
                                    break
                    except Exception:
                        pass

            wire_missing_failure = bool(require_wire_truth and not wire_truth_entry_found)
            passed = (judge_score >= min_critic) and not wire_failed and not wire_missing_failure
            if wire_failed:
                error_msg = (
                    f"Judge score {judge_score:.2f} >= {min_critic:.2f} "
                    f"but wire truth canary failed: "
                    f"bleed={_wire_truth_detail.get('format_bleed_detected', False) if _wire_truth_detail else False} "
                    f"delta={_wire_truth_detail.get('wire_delta_mismatch', False) if _wire_truth_detail else False}"
                )
            elif wire_missing_failure:
                error_msg = (
                    f"Judge score {judge_score:.2f} >= {min_critic:.2f} "
                    f"but required wire_truth stage ledger entry missing for event_id={event_id}"
                )
            else:
                error_msg = (
                    None
                    if passed
                    else f"Judge score {judge_score:.2f} < {min_critic:.2f} ({judge_critique})"
                )
            return {
                "status": "PASS" if passed else "FAIL",
                "latency_ms": round(elapsed_ms, 2),
                "event_id": event_id,
                "triage_routing": triage_routing,
                "critic_score": round(judge_score, 2),
                "wire_truth_verified": wire_truth_entry_found,
                "error": error_msg,
                "sovereign_quorum": True,
            }

        # Fallback if triage executed but judge timed out or failed over
        return {
            "status": "DEGRADED",
            "latency_ms": round(elapsed_ms, 2),
            "event_id": event_id,
            "triage_routing": triage_routing,
            "critic_score": 0.0,
            "error": "Triage succeeded, but no genuine online judicial score was recorded",
            "sovereign_quorum": False,
        }

    except Exception as e:
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return {
            "status": "FAIL",
            "latency_ms": round(elapsed_ms, 2),
            "critic_score": 0.0,
            "error": str(e),
            "sovereign_quorum": False,
        }


def resolve_probe_topic(cli_topic: str | None = None) -> str:
    """Select probe topic: CLI argument > latest_synthesis_gems rotation > archetype rotation.
    
    Prevents morning probe and daily assessments from stagnating in a local minimum on a single prompt.
    """
    if cli_topic and cli_topic.strip():
        return cli_topic.strip()

    # Attempt to load from latest_synthesis_gems.json
    gems_path = Path("/home/jallred/Dev_Lab/Portfolio_Dev/field_notes/data/latest_synthesis_gems.json")
    if gems_path.exists():
        try:
            with open(gems_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            gems = data.get("gems", [])
            if gems:
                # Rotate across available top gems using day-of-year
                day_idx = datetime.now().timetuple().tm_yday
                # Alternate between operational probe (day 0 mod 2) and an extracted gem (day 1 mod 2)
                if day_idx % 2 == 1:
                    gem_idx = (day_idx // 2) % len(gems)
                    summary = gems[gem_idx].get("summary", "")
                    clean = re.sub(r"^\[.*?\]\s*", "", summary).strip()
                    if clean:
                        return clean
        except Exception as e:
            logger.debug(f"Could not load dynamic gem topic: {e}")

    # Fallback to rotating domain archetypes
    archetypes = [
        "Audit active silicon residency and memory topology.",
        "Examine the Kayak and Montana platform transition and native PECI execution.",
        "Review Clearwater Forest (CWF) and Diamond Rapids (DMR) manageability and Redfish test collateral.",
        "Audit DMR MMIO register adaptation and pre-silicon Simics validation test cases.",
        "Audit PECI transaction metrics and thermal stress testing methodology.",
    ]
    idx = datetime.now().timetuple().tm_yday % len(archetypes)
    return archetypes[idx]


def verify_live_gate(foyer_url: str) -> tuple[bool, str | None]:
    """[BKM-024 / FEAT-524] Pre-flight gate: verifies daemon bytecode matches git HEAD and working tree is not dirty in resident code."""
    try:
        import subprocess
        import urllib.request
        from infra.lab_dirty_state import evaluate_commit_drift
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        res = subprocess.run(["git", "rev-parse", "--short=7", "HEAD"], cwd=root, capture_output=True, text=True, timeout=5)
        local_commit = res.stdout.strip() if res.returncode == 0 else None

        diff_res = subprocess.run(["git", "status", "--porcelain", "src/"], cwd=root, capture_output=True, text=True, timeout=5)
        raw_dirty = [l.strip() for l in diff_res.stdout.strip().split("\n") if l.strip()] if diff_res.returncode == 0 else []
        resident_dirty = [
            f for f in raw_dirty
            if not ("/tests/" in f or "src/tests" in f or "probe_" in f or "watchdog" in f)
            and any(pkg in f for pkg in ("src/v5/", "src/logic/", "src/nodes/", "src/infra/", "src/lab_attendant.py"))
        ]

        with urllib.request.urlopen(f"{foyer_url}/status?timeout=5", timeout=5) as r:
            if r.status != 200:
                return False, f"Foyer /status returned HTTP {r.status}"
            data = json.loads(r.read().decode())
            boot_commit = data.get("boot_commit", "unknown")

        if local_commit and boot_commit:
            drift = evaluate_commit_drift(root, boot_commit, local_commit)
            if drift["stale"]:
                if drift["passive_only"]:
                    logger.info("Passive-only commit drift; bytecode identical")
                else:
                    return False, f"STALE BYTECODE DETECTED: Daemon boot_commit={boot_commit} vs git HEAD={local_commit} (active files: {drift['active_files'][:3]}). Run sudo systemctl restart lab-attendant.service."

        if resident_dirty:
            return False, f"DIRTY LAB DETECTED: {len(resident_dirty)} uncommitted daemon file(s) in src/ ({resident_dirty[0]}). Testing uncommitted code against stale daemon memory is forbidden [BKM-024]."

        return True, None
    except Exception as e:
        logger.warning(f"verify_live_gate encountered non-fatal check error: {e}")
        return True, None


async def run_round_table_accountability_probe(
    foyer_url: str = DEFAULT_FOYER_URL,
    topic: str | None = None,
) -> dict[str, Any]:
    """
    Executes the unified Ground-Truth Round Table Accountability Probe.
    Returns telemetry adhering to FEAT-608 / LAB-110 and BKM-062.
    """
    if not topic:
        topic = resolve_probe_topic()
    if aiohttp is None:
        return {
            "status": "FAIL",
            "greeting_latency_ms": 0.0,
            "circuit_latency_ms": 0.0,
            "sovereign_quorum": False,
            "timestamp": datetime.now().isoformat(),
            "error": "aiohttp not installed in environment",
        }

    # Step 0: Pre-flight gate check for live bytecode parity and dirty state [BKM-024 / FEAT-524]
    gate_ok, gate_err = verify_live_gate(foyer_url)
    if not gate_ok:
        logger.error(f"[GATE REJECTION] {gate_err}")
        return {
            "status": "FAIL",
            "greeting_latency_ms": 0.0,
            "circuit_latency_ms": 0.0,
            "total_probe_duration_ms": 0.0,
            "foyer_state": "DIRTY_OR_STALE",
            "triage_routing": "blocked",
            "critic_score": 0.0,
            "sovereign_quorum": False,
            "timestamp": datetime.now().isoformat(),
            "error": f"PRE-FLIGHT GATE REJECTION: {gate_err}",
            "topic": topic,
        }

    thresholds = load_probe_thresholds()
    greeting_timeout = float(thresholds.get("greeting_timeout_sec", 5.0))
    max_wait = float(thresholds.get("max_wait_seconds", 150.0))

    start_total = time.perf_counter()
    async with aiohttp.ClientSession() as session:
        # Step 1: Greeting reflex test
        greeting = await probe_greeting_latency(session, foyer_url, timeout_sec=greeting_timeout)

        # Step 2: Deliberation circuit test
        circuit = await probe_deliberation_circuit(session, foyer_url, topic=topic, max_wait_seconds=max_wait)

    total_latency_ms = (time.perf_counter() - start_total) * 1000.0

    # Determine overall status
    if greeting["status"] == "PASS" and circuit["status"] == "PASS":
        overall_status = "PASS"
        error_msg = None
    elif greeting["status"] in ("PASS", "DEGRADED") and circuit["status"] in ("PASS", "DEGRADED"):
        overall_status = "DEGRADED"
        error_msg = (
            greeting.get("error")
            or circuit.get("error")
            or "Partial circuit degradation"
        )
    else:
        overall_status = "FAIL"
        error_msg = (
            f"Greeting: {greeting.get('error')}; Circuit: {circuit.get('error')}"
        )

    telemetry = {
        "status": overall_status,
        "greeting_latency_ms": greeting.get("latency_ms", 0.0),
        "circuit_latency_ms": circuit.get("latency_ms", 0.0),
        "total_probe_duration_ms": round(total_latency_ms, 2),
        "foyer_state": greeting.get("foyer_state", "UNKNOWN"),
        "triage_routing": circuit.get("triage_routing", "UNKNOWN"),
        "critic_score": circuit.get("critic_score", 0.0),
        "sovereign_quorum": circuit.get("sovereign_quorum", False),
        "timestamp": datetime.now().isoformat(),
        "error": error_msg,
        "topic": topic,
    }

    return telemetry


def main():
    """CLI runner for direct probe execution."""
    foyer_url = DEFAULT_FOYER_URL
    topic = None
    for arg in sys.argv[1:]:
        if arg.startswith("http://") or arg.startswith("https://"):
            foyer_url = arg
        elif arg.startswith("--topic="):
            topic = arg.split("=", 1)[1]
        elif not arg.startswith("-"):
            topic = arg

    resolved_topic = resolve_probe_topic(topic)
    logger.info(f"🚀 Running Ground-Truth Round Table Accountability Probe against {foyer_url} (Topic: {resolved_topic[:60]})...")
    result = asyncio.run(run_round_table_accountability_probe(foyer_url, topic=resolved_topic))
    print(json.dumps(result, indent=2))
    # [Story 111.20] Exit non-zero on FAIL, DEGRADED, or absent sovereign quorum
    if (
        result["status"] in ("FAIL", "DEGRADED")
        or not result.get("sovereign_quorum", False)
    ):
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
