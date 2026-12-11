# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[BKM-034 Point 12] OpenAgent Swarm REST Dispatcher & Cloud Quota Sentinel
Formalized launcher script for orchestrator-to-OpenAgent story delegation.
Dispatches dispatches through Atlas (Plan Executor, Groq 70b) and Sisyphus (Lead Orchestrator),
creating a clean REST session on port 4097, pre-checking cloud rate limits, and dispatching story prompts.
"""

import argparse
import atexit
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Optional


def _detect_active_blocker(full_text: str) -> Optional[str]:
    """[Sprint 118 Ph5] Detect an active top-level blocker report without false-matching
    retrospective quotes inside [HANDOVER REFLECTION] or inline backticks."""
    if not full_text:
        return None
    # Strip trailing handover reflection commentary so quoting a resolved retry never triggers BLOCKER_HALT
    body = re.split(
        r"(?im)^\s*(?:\*\*)?\[HANDOVER REFLECTION\](?:\*\*)?",
        full_text,
        maxsplit=1,
    )[0]
    m = re.search(
        r"(?im)^\s*(?:[-*•>#]\s*)?(?:\[BLOCKER REPORT:\s*(.+?)\]|\*\*Blocker Report:\*\*\s*(.+))",
        body,
    )
    if not m:
        return None
    return (m.group(1) or m.group(2) or "").strip()


def _resolve_verification_cwd(verification: str, target_dir: Optional[str]) -> str:
    """[Sprint 118 Ph5] Resolve verification subprocess working directory.
    Honor explicit --dir unless verification references a RELATIVE sub-repo path
    (ignoring absolute paths like /home/jallred/Dev_Lab/HomeLabAI/.venv/bin/python3)."""
    monorepo_root = os.path.expanduser("~/Dev_Lab")
    has_relative_subrepo = bool(
        re.search(r'(?:^|[\s"\'])(?:Portfolio_Dev|HomeLabAI|www_deploy)/', verification or "")
    )
    if has_relative_subrepo and os.path.exists(monorepo_root):
        return monorepo_root
    if target_dir and os.path.exists(target_dir):
        return target_dir
    return monorepo_root if os.path.exists(monorepo_root) else os.getcwd()

# [LAB-099] Thermal & Thread Safety: Limit C-extension worker threads to prevent 8-core CPU thermal overload
os.environ["OMP_NUM_THREADS"] = "2"
os.environ["OPENBLAS_NUM_THREADS"] = "2"
os.environ["MKL_NUM_THREADS"] = "2"
os.environ["TORCH_NUM_THREADS"] = "2"

OPENCODE_REST_PORT = 4097
OPENCODE_WEB_PORT = 4096
OPENCODE_ATTACH_URL = f"http://127.0.0.1:{OPENCODE_REST_PORT}/"
OPENCODE_WEB_URL = f"http://127.0.0.1:{OPENCODE_WEB_PORT}/"
M5_AIR_HOST = os.environ.get("M5_AIR_HOST", "Jasons-MacBook-Air.local")
KENDER_HOST = os.environ.get("KENDER_HOST", "kender.local")

_ACTIVE_SESSION_ID = None
SESSION_BREADCRUMB_FILE = "/tmp/active_openagent_sessions.json"
WARM_SESSION_FILE = "/tmp/active_warm_sessions.json"


def save_warm_session(agent: str, session_id: str):
    """[FEAT-648] Persist latest warm session ID for an agent across adjacent stories."""
    data = {}
    if os.path.exists(WARM_SESSION_FILE):
        try:
            with open(WARM_SESSION_FILE, "r") as f:
                data = json.load(f)
        except Exception:
            data = {}
    data[agent] = {
        "session_id": session_id,
        "timestamp": time.time(),
    }
    try:
        with open(WARM_SESSION_FILE, "w") as f:
            json.dump(data, f)
    except Exception:
        pass


def get_warm_session(agent: str, max_age_seconds: float = 1800.0) -> str | None:
    """[FEAT-648] Retrieve valid unexpired warm session ID for an agent."""
    if not os.path.exists(WARM_SESSION_FILE):
        return None
    try:
        with open(WARM_SESSION_FILE, "r") as f:
            data = json.load(f)
        entry = data.get(agent)
        if entry and isinstance(entry, dict):
            if time.time() - entry.get("timestamp", 0) <= max_age_seconds:
                return entry.get("session_id")
    except Exception:
        pass
    return None


def _register_active_session(session_id: str, title: str = "", agent: str = ""):
    """[FEAT-556 / BKM-049 / FEAT-648] Register active PID and session ID in breadcrumbs & warm session cache."""
    global _ACTIVE_SESSION_ID
    _ACTIVE_SESSION_ID = session_id
    if agent:
        save_warm_session(agent, session_id)
    try:
        data = {}
        if os.path.exists(SESSION_BREADCRUMB_FILE):
            try:
                with open(SESSION_BREADCRUMB_FILE, "r") as f:
                    data = json.load(f)
            except Exception:
                data = {}
        data[str(os.getpid())] = {
            "session_id": session_id,
            "title": title,
            "timestamp": time.time(),
        }
        with open(SESSION_BREADCRUMB_FILE, "w") as f:
            json.dump(data, f)
    except Exception:
        pass


def _unregister_active_session():
    """Remove current PID from breadcrumbs on clean exit."""
    global _ACTIVE_SESSION_ID
    _ACTIVE_SESSION_ID = None
    try:
        if os.path.exists(SESSION_BREADCRUMB_FILE):
            with open(SESSION_BREADCRUMB_FILE, "r") as f:
                data = json.load(f)
            pid_str = str(os.getpid())
            if pid_str in data:
                del data[pid_str]
                with open(SESSION_BREADCRUMB_FILE, "w") as f:
                    json.dump(data, f)
    except Exception:
        pass


def _reap_orphaned_sessions():
    """[FEAT-556 / BKM-049] Check breadcrumbs for dead PIDs and abort their orphaned OpenCode sessions."""
    if not os.path.exists(SESSION_BREADCRUMB_FILE):
        return
    try:
        with open(SESSION_BREADCRUMB_FILE, "r") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return

        reaped = []
        remaining = {}
        for pid_str, entry in data.items():
            try:
                pid = int(pid_str)
                # Check if process is still alive
                os.kill(pid, 0)
                remaining[pid_str] = entry
            except (OSError, ProcessLookupError, ValueError):
                # Process is dead! Reap its session on port 4097
                sid = entry.get("session_id")
                if sid:
                    try:
                        req_abort = urllib.request.Request(
                            f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/{sid}/abort",
                            method="POST",
                        )
                        urllib.request.urlopen(req_abort, timeout=0.8)
                        reaped.append(sid)
                    except Exception:
                        pass

        with open(SESSION_BREADCRUMB_FILE, "w") as f:
            json.dump(remaining, f)

        if reaped:
            print(f"🧹 [ORPHAN REAPER] Aborted {len(reaped)} orphaned OpenAgent session(s) from dead tasks: {reaped}", flush=True)
    except Exception:
        pass


def _trigger_ambient_hook_telemetry(
    story_num: str, title: str, duration: float, status: str = "SUCCESS"
) -> dict:
    """[FEAT-650] Execute ambient hook telemetry at the conclusion of story delegation.
    Surfaces Grounding Header and JITC memory state even in headless / non-interactive runs.
    """
    hook_script = os.path.expanduser("~/.gemini/config/scripts/ambient_hook.sh")
    if not os.path.exists(hook_script):
        hook_script = os.path.abspath(
            os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                "config/scripts/ambient_hook.sh",
            )
        )
    
    if not os.path.exists(hook_script):
        return {"status": "SKIPPED", "reason": "hook_script_not_found"}

    payload = {
        "invocationNum": 1,
        "userMessage": f"Story {story_num}: {title} ({status}, {duration:.1f}s)",
    }
    try:
        p = subprocess.run(
            [hook_script],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=3.0,
        )
        if p.returncode == 0:
            res = json.loads(p.stdout)
            steps = res.get("injectSteps", [])
            for step in steps:
                text = step.get("ephemeralMessage") or step.get("text") or ""
                if "🧬" in text or "Grounding" in text:
                    print("\n" + "-" * 70, flush=True)
                    print(f"📡 [AMBIENT HOOK TELEMETRY] Story {story_num} Memory Reflection:", flush=True)
                    print(text.strip(), flush=True)
                    print("-" * 70 + "\n", flush=True)
                    try:
                        log_step(story_num, "AMBIENT_TELEMETRY", f"Ambient Hook Reflection:\n{text.strip()[:600]}")
                    except Exception:
                        pass
            return {"status": "SUCCESS", "injectSteps": steps, "raw": res}
    except Exception as e:
        return {"status": "ERROR", "error": str(e)}
    return {"status": "FAILED"}


def _fetch_cloud_ambient_grounding(story_num: int, title: str, details: str, agent: str) -> str:
    """[Story 116.26A] POST Cloud/Oracle ambient_recall with invocationNum>=2 (NON-WAKEUP).

    invocationNum MUST be >= 2 so ambient_recall runs ChromaDB semantic DNA recall
    instead of Turn-1 ICM Session Wake-Up. Wraps injected context in a HISTORICAL
    CONTEXT ONLY fence so ambient DNA never overrides the assigned story target.
    Returns "" on any exception or empty steps (silent no-op).
    """
    try:
        req_payload = json.dumps(
            {
                "prompt": f"{title} {details[:300]}",
                "invocationNum": 2,
                "agent": agent,
            }
        ).encode("utf-8")
        amb_req = urllib.request.Request(
            "http://127.0.0.1:8765/ambient_recall",
            data=req_payload,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(amb_req, timeout=0.50) as amb_resp:
            amb_data = json.loads(amb_resp.read().decode("utf-8"))
            steps = amb_data.get("injectSteps", [])
            if steps and "ephemeralMessage" in steps[0]:
                return (
                    "[HISTORICAL CONTEXT ONLY — DO NOT OVERRIDE ASSIGNED STORY TARGET]\n"
                    f"{steps[0]['ephemeralMessage']}\n"
                    "---\n\n"
                )
    except Exception:
        pass
    return ""



def _nuke_all_sessions():
    """[BKM-034] Unconditionally abort all in-flight and orphaned sessions on OpenCode REST port 4097."""
    try:
        req_list = urllib.request.Request(
            f"http://127.0.0.1:{OPENCODE_REST_PORT}/session"
        )
        with urllib.request.urlopen(req_list, timeout=1.5) as resp:
            sessions = json.loads(resp.read().decode("utf-8"))
        if isinstance(sessions, list):
            for s in sessions:
                sid = s.get("id")
                if sid:
                    try:
                        req_abort = urllib.request.Request(
                            f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/{sid}/abort",
                            method="POST",
                        )
                        urllib.request.urlopen(req_abort, timeout=0.8)
                    except Exception:
                        pass
    except Exception:
        pass


def _cleanup_active_session():
    """Auto-abort and delete all in-flight REST sessions on task termination or exit."""
    global _ACTIVE_SESSION_ID
    if _ACTIVE_SESSION_ID:
        try:
            req_abort = urllib.request.Request(
                f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/{_ACTIVE_SESSION_ID}/abort",
                method="POST",
            )
            urllib.request.urlopen(req_abort, timeout=0.8)
        except Exception:
            pass
    _unregister_active_session()


def _sig_term_handler(signum, frame):
    _cleanup_active_session()
    sys.exit(1)


_CURRENT_DISPATCH_CONTEXT = {}
_ORACLE_ESCALATION_TRIGGERED = False
_WATCHDOG_ABORT_TRIGGERED = False


def _should_trigger_oracle_file_fallback(
    oracle_file: str | None,
    dispatch_start_time: float,
    agent: str | None,
    max_age_s: float = 120.0,
) -> bool:
    """[SPR-118 Phase 2 / B.4] Epoch- and agent-gated fallback check for .jit_cache/oracle_request.json.

    1. Only L2 'atlas' holds ask_oracle permission; Cloud/Oracle parallel runs must never be
       cross-killed by a concurrent Atlas session writing oracle_request.json.
    2. Require mtime >= dispatch_start_time so stale oracle_request.json files left from an
       earlier session remain inspectable on disk without false-triggering a new dispatch.
    """
    if str(agent or "").strip().lower() != "atlas":
        return False
    req_path = oracle_file or os.path.expanduser("~/Dev_Lab/.jit_cache/oracle_request.json")
    try:
        if not os.path.exists(req_path):
            return False
        mtime = os.path.getmtime(req_path)
        if mtime < float(dispatch_start_time):
            return False
        return (time.time() - mtime) < max_age_s
    except Exception:
        return False


def _save_paused_session(paused_data: dict, cache_dir: str | None = None) -> str:
    """[SPR-118 Phase 2 / B.5] Persist paused_session metadata both session-keyed and as latest pointer."""
    cdir = cache_dir or os.path.expanduser("~/Dev_Lab/.jit_cache")
    os.makedirs(cdir, exist_ok=True)
    latest_path = os.path.join(cdir, "paused_session.json")
    with open(latest_path, "w", encoding="utf-8") as pf:
        json.dump(paused_data, pf, indent=2)
    sid = str(paused_data.get("session_id") or "").strip()
    if sid:
        safe_sid = re.sub(r"[^A-Za-z0-9_.-]", "_", sid)
        keyed_path = os.path.join(cdir, f"paused_session_{safe_sid}.json")
        with open(keyed_path, "w", encoding="utf-8") as kf:
            json.dump(paused_data, kf, indent=2)
        return keyed_path
    return latest_path


def _load_paused_session_for_resume(resume_sid: str | None = None, cache_dir: str | None = None) -> dict:
    """[SPR-118 Phase 2 / B.5] Load paused metadata only when it matches the requested session_id."""
    cdir = cache_dir or os.path.expanduser("~/Dev_Lab/.jit_cache")
    if resume_sid:
        safe_sid = re.sub(r"[^A-Za-z0-9_.-]", "_", str(resume_sid).strip())
        keyed_path = os.path.join(cdir, f"paused_session_{safe_sid}.json")
        if os.path.exists(keyed_path):
            try:
                with open(keyed_path, "r", encoding="utf-8") as kf:
                    data = json.load(kf)
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
    latest_path = os.path.join(cdir, "paused_session.json")
    if os.path.exists(latest_path):
        try:
            with open(latest_path, "r", encoding="utf-8") as pf:
                data = json.load(pf)
            if isinstance(data, dict):
                if not resume_sid or data.get("session_id") == resume_sid:
                    return data
        except Exception:
            pass
    return {}


def _merge_resume_params(paused_data: dict, cli_overrides: dict) -> dict:
    """[SPR-118 Phase 2 / B.5] Merge paused session metadata with explicit CLI flags (CLI wins)."""
    merged = dict(paused_data or {})
    for k, v in (cli_overrides or {}).items():
        if v is not None and v != "":
            merged[k] = v
    return merged


def _is_oracle_escalation_abort(
    api_err,
    oracle_file: str | None = None,
    max_age_s: float = 120.0,
    dispatch_start_time: float | None = None,
) -> bool:
    """[Story 117.27 / BKM-080 / SPR-118 B.3-B.4] Detect whether an Aborted provider error was caused by a clean ask_oracle handback."""
    if _WATCHDOG_ABORT_TRIGGERED:
        return False
    if _ORACLE_ESCALATION_TRIGGERED:
        return True
    if not api_err:
        return False
    err_msg = api_err.get("data", {}).get("message", "") if isinstance(api_err, dict) else str(api_err)
    if "aborted" not in str(err_msg).lower():
        return False
    req_path = oracle_file or os.path.expanduser("~/Dev_Lab/.jit_cache/oracle_request.json")
    try:
        if os.path.exists(req_path):
            mtime = os.path.getmtime(req_path)
            if dispatch_start_time is not None and mtime < float(dispatch_start_time):
                return False
            if (time.time() - mtime) < max_age_s:
                return True
    except Exception:
        pass
    return False


def _compute_session_activity_metric(msgs) -> tuple[int, int, int, int]:
    """[Story 117.26 / BKM-060] Pure activity tuple (msg_count, part_count, text_chars, tool_progress) for dead-air detection."""
    if not isinstance(msgs, list):
        return (0, 0, 0, 0)
    total_parts = 0
    total_text_chars = 0
    tool_progress = 0
    for m in msgs:
        if not isinstance(m, dict):
            continue
        parts = m.get("parts", [])
        if not isinstance(parts, list):
            continue
        total_parts += len(parts)
        for p in parts:
            if not isinstance(p, dict):
                continue
            txt = p.get("text")
            if isinstance(txt, str):
                total_text_chars += len(txt)
            if p.get("type") == "tool":
                st = p.get("state")
                if isinstance(st, dict):
                    if st.get("status") in ("completed", "error"):
                        tool_progress += 1
                    out = st.get("output")
                    if isinstance(out, str):
                        tool_progress += len(out)
    return (len(msgs), total_parts, total_text_chars, tool_progress)


def _inspect_child_sessions(
    rest_port: int,
    parent_session_id: str,
    child_activity_metrics: dict,
    last_child_state: str,
) -> tuple[bool, str, list[str], str | None]:
    """[Story 117.26 / BKM-049 / BKM-060] Inspect active child sessions for REAL token/message progress.

    Unlike the legacy unconditional reset, returns progressed=True ONLY when a child session is newly
    discovered or its message/part/text/tool metric actually advances. Keeps child state tracking
    independent of parent state to eliminate 3-second log spam.
    """
    progressed = False
    new_child_state = last_child_state
    active_child_ids: list[str] = []
    transition_log: str | None = None

    cs_req = urllib.request.Request(f"http://127.0.0.1:{rest_port}/session")
    with urllib.request.urlopen(cs_req, timeout=1.5) as cs_resp:
        all_sessions = json.loads(cs_resp.read().decode("utf-8"))

    if not isinstance(all_sessions, list):
        return (False, last_child_state, [], None)

    for s_info in all_sessions:
        if not isinstance(s_info, dict) or s_info.get("parentID") != parent_session_id:
            continue
        cid = s_info.get("id")
        if not cid:
            continue
        active_child_ids.append(cid)

        child_agent = s_info.get("agent", "subagent")
        child_model = (s_info.get("model") or {}).get("providerID", "unknown") if isinstance(s_info.get("model"), dict) else "unknown"
        child_title = s_info.get("title", "child task")
        child_state = f"{child_agent} ({child_model}): {str(child_title)[:50]}"
        if child_state != new_child_state:
            new_child_state = child_state
            transition_log = f"Child task active: [{child_state}]"

        # Probe real progress inside child session messages
        try:
            cm_req = urllib.request.Request(
                f"http://127.0.0.1:{rest_port}/session/{cid}/message"
            )
            with urllib.request.urlopen(cm_req, timeout=1.5) as cm_resp:
                cmsgs = json.loads(cm_resp.read().decode("utf-8"))
            metric = _compute_session_activity_metric(cmsgs)
            prev_metric = child_activity_metrics.get(cid)
            if prev_metric is None or metric != prev_metric:
                child_activity_metrics[cid] = metric
                progressed = True
        except Exception:
            # Never fake progress on a failed/hung child REST probe
            pass

    return (progressed, new_child_state, active_child_ids, transition_log)


def _abort_session_tree(rest_port: int, parent_session_id: str, child_session_ids: list[str] | None = None) -> list[str]:
    """[Story 117.26 / BKM-049 §2.3] Abort all active child sessions before aborting the parent session."""
    aborted: list[str] = []
    targets = list(child_session_ids or [])
    if parent_session_id and parent_session_id not in targets:
        targets.append(parent_session_id)
    for sid in targets:
        try:
            abort_req = urllib.request.Request(
                f"http://127.0.0.1:{rest_port}/session/{sid}/abort",
                data=b"{}",
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(abort_req, timeout=5.0)
            aborted.append(sid)
        except Exception:
            pass
    return aborted


def resolve_dispatch_mode(
    mode: str,
    force_oracle: bool = False,
    force_cloud: bool = False,
    force_local: bool = False,
) -> tuple[str, bool, bool]:
    """[Story 117.27] Deterministically resolve (mode, local_only, cloud_only) without silent oracle downgrades.

    - Explicit --mode oracle or --oracle ALWAYS takes precedence over --cloud/--cloud-only.
    - Conflicting --local with --cloud, --oracle, --mode cloud, or --mode oracle raises ValueError.
    """
    if force_local and (force_cloud or force_oracle or mode in ("cloud", "oracle")):
        raise ValueError(
            f"Conflicting delegation mode flags: cannot combine --local with mode='{mode}', --cloud, or --oracle."
        )
    if force_oracle or mode == "oracle":
        resolved_mode = "oracle"
    elif force_cloud or mode == "cloud":
        resolved_mode = "cloud"
    elif force_local or mode == "local":
        resolved_mode = "local"
    else:
        resolved_mode = mode
    return (resolved_mode, resolved_mode == "local", resolved_mode in ("cloud", "oracle"))


def _sig_oracle_handler(signum, frame):
    """[FEAT-656 / BKM-080] Immediate synchronous clean-kill on Atlas ask_oracle escalation."""
    global _ACTIVE_SESSION_ID, _CURRENT_DISPATCH_CONTEXT, _ORACLE_ESCALATION_TRIGGERED
    _ORACLE_ESCALATION_TRIGGERED = True
    cache_dir = os.path.expanduser("~/Dev_Lab/.jit_cache")
    req_file = os.path.join(cache_dir, "oracle_request.json")
    paused_file = os.path.join(cache_dir, "paused_session.json")

    o_question = "Architectural guidance requested"
    o_hypo = ""
    o_code = ""
    if os.path.exists(req_file):
        try:
            with open(req_file, "r", encoding="utf-8") as f:
                rdata = json.load(f)
                o_question = rdata.get("question", o_question)
                o_hypo = rdata.get("current_hypothesis", "")
                o_code = rdata.get("code_inspected", "")
        except Exception:
            pass

    ctx = _CURRENT_DISPATCH_CONTEXT or {}
    fb_round = int(ctx.get("feedback_round", 1))
    paused_data = {
        "session_id": _ACTIVE_SESSION_ID,
        "story_num": ctx.get("story_num", "ORACLE"),
        "title": ctx.get("title", ""),
        "reference_file": ctx.get("reference_file", ""),
        "target_files": ctx.get("target_files", ""),
        "details": ctx.get("details", ""),
        "verification": ctx.get("verification", ""),
        "sprint_num": ctx.get("sprint_num", 108),
        "target_dir": ctx.get("target_dir"),
        "mode": ctx.get("mode", "local"),
        "agent": ctx.get("agent", "atlas"),
        "local_only": ctx.get("local_only", True),
        "cloud_only": ctx.get("cloud_only", False),
        "profile": ctx.get("profile", "auto"),
        "feedback_round": fb_round,
        "question": o_question,
        "hypothesis": o_hypo,
        "code_inspected": o_code,
    }
    try:
        _save_paused_session(paused_data, cache_dir=cache_dir)
    except Exception:
        pass

    log_step(
        paused_data.get("story_num", "ORACLE"),
        "ORACLE_CONSULTATION_REQUESTED",
        f"Atlas escalated to Tier 1 Oracle (AGY) [Feedback Round {fb_round}/3]: {o_question}",
        severity="CRITICAL",
    )
    print("\n" + "=" * 80, flush=True)
    print(
        f"🔮 [ORACLE CONSULTATION — DIRECT ATLAS ESCALATION ON STORY {paused_data.get('story_num', '')} (Feedback Round {fb_round}/3)]",
        flush=True,
    )
    print("=" * 80, flush=True)
    print(f"QUESTION: {o_question}", flush=True)
    if o_hypo:
        print(f"HYPOTHESIS: {o_hypo}", flush=True)
    if o_code:
        print(f"CODE INSPECTED: {o_code}", flush=True)
    print("\nTo resume with Oracle guidance, simply run:", flush=True)
    print('  python3 HomeLabAI/src/tests/delegate.py --feedback "<guidance>"', flush=True)
    print("=" * 80 + "\n", flush=True)

    _cleanup_active_session()
    sys.exit(3)


signal.signal(signal.SIGINT, _sig_term_handler)
signal.signal(signal.SIGTERM, _sig_term_handler)
signal.signal(signal.SIGUSR1, _sig_oracle_handler)
atexit.register(_cleanup_active_session)

# Automatic startup orphan sweep on port 4097
_reap_orphaned_sessions()


def _log_pager_event(message: str, severity: str = "WARNING"):
    """Log telemetry event to pager_activity.json for real-time status.html/pager.html visibility."""
    pager_path = os.path.expanduser(
        "~/Dev_Lab/Portfolio_Dev/field_notes/data/pager_activity.json"
    )
    if not os.path.exists(os.path.dirname(pager_path)):
        return
    try:
        events = []
        if os.path.exists(pager_path):
            with open(pager_path, "r") as f:
                events = json.load(f)
        events.insert(
            0,
            {
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "message": message,
                "severity": severity,
                "source": "delegate.py",
            },
        )
        tmp_path = pager_path + ".tmp"
        with open(tmp_path, "w") as f:
            json.dump(events[:50], f, indent=2)
        os.replace(tmp_path, pager_path)
    except Exception:
        pass


def log_step(story_num: int, step_name: str, message: str, severity: str = "INFO"):
    """Log a step with timestamp to stdout, /tmp/delegate_story_<N>.log, and pager telemetry."""
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    formatted = f"[{ts}] [STORY {story_num}] [{step_name}] {message}"
    print(formatted, flush=True)

    # Append to step log file
    try:
        log_file = f"/tmp/delegate_story_{story_num}.log"
        with open(log_file, "a") as f:
            f.write(formatted + "\n")
    except Exception:
        pass

    if severity in ("WARNING", "CRITICAL"):
        _log_pager_event(f"[{step_name}] {message}", severity=severity)


def _extract_telemetry_knobs(
    target_scope: str = "",
    model_name: str = "",
    status: str = "",
    error_reason: str = "",
    agent_role: str = "",
) -> dict:
    """[FEAT-552] Extract OpenCode, OpenAgent, Infrastructure, Headroom, and Task configuration knobs for matrix scorecard."""
    knobs = {
        "compaction_auto": False,
        "compaction_prune": False,
        "routes_through_headroom": False,
        "model_configured_context": 0,
        "active_mcp_servers": [],
        "active_plugins": [],
        "disabled_tools": [],
        "disabled_agents": [],
        "agent_role": agent_role or "unknown",
        "agent_role_model": "unknown",
        "primary_thought_node": "unknown",
        "active_thought_lora": None,
        "server_kv_mode": "unknown",
        "server_drafter": "none",
        "server_chunked_prefill": False,
        "task_archetype": "safe_patch",
        "language_target": "python",
        "failure_bucket": "SUCCESS" if status.upper() == "SUCCESS" else "UNKNOWN",
    }

    # 1. Parse client configuration from opencode.json
    opencode_cfg_path = os.path.expanduser("~/Dev_Lab/opencode.json")
    if os.path.exists(opencode_cfg_path):
        try:
            with open(opencode_cfg_path, "r") as cf:
                content = cf.read()
                clean_lines = [
                    l for l in content.splitlines() if not l.strip().startswith("//")
                ]
                cfg = json.loads("\n".join(clean_lines))

                comp = cfg.get("compaction", {})
                knobs["compaction_auto"] = comp.get("auto", True)
                knobs["compaction_prune"] = comp.get("prune", True)
                knobs["active_plugins"] = cfg.get("plugin", [])

                mcp = cfg.get("mcp", {})
                knobs["active_mcp_servers"] = [
                    k
                    for k, v in mcp.items()
                    if isinstance(v, dict) and v.get("enabled", True)
                ]

                providers = cfg.get("provider", {})
                for p_name, p_info in providers.items():
                    base_url = p_info.get("options", {}).get("baseURL", "")
                    if "8002" in base_url and (
                        "m5" in model_name.lower() or "mlx" in model_name.lower()
                    ):
                        knobs["routes_through_headroom"] = True
                    models = p_info.get("models", {})
                    for m_id, m_data in models.items():
                        if m_id in model_name or model_name in m_id:
                            knobs["model_configured_context"] = m_data.get(
                                "limit", {}
                            ).get("context", 0)
        except Exception:
            pass

    # 2. Parse OpenAgent swarm configuration from oh-my-openagent.json
    omo_cfg_paths = [
        os.path.expanduser("~/.config/opencode/oh-my-openagent.json"),
        os.path.expanduser("~/Dev_Lab/oh-my-openagent.json"),
    ]
    for omo_path in omo_cfg_paths:
        if os.path.exists(omo_path):
            try:
                with open(omo_path, "r") as omo_f:
                    omo_cfg = json.load(omo_f)
                    knobs["disabled_tools"] = omo_cfg.get("disabled_tools", [])
                    knobs["disabled_agents"] = omo_cfg.get("disabled_agents", [])
                    if agent_role and agent_role in omo_cfg.get("agents", {}):
                        knobs["agent_role_model"] = omo_cfg["agents"][agent_role].get(
                            "model", "unknown"
                        )
                break
            except Exception:
                pass

    # 3. Parse Infrastructure configuration from infrastructure.json
    infra_path = os.path.expanduser("~/Dev_Lab/HomeLabAI/config/infrastructure.json")
    if os.path.exists(infra_path):
        try:
            with open(infra_path, "r") as inf_f:
                inf_cfg = json.load(inf_f)
                knobs["primary_thought_node"] = (
                    inf_cfg.get("nodes", {})
                    .get("thought", {})
                    .get("primary", "unknown")
                )
                knobs["active_thought_lora"] = (
                    inf_cfg.get("nodes", {}).get("thought", {}).get("lora_name")
                )
        except Exception:
            pass

    # 4. Probe server-side Headroom state (Port 8002)
    try:
        req = urllib.request.Request(f"http://{M5_AIR_HOST}:8002/status")
        with urllib.request.urlopen(req, timeout=0.5) as resp:
            hdata = json.loads(resp.read().decode("utf-8"))
            knobs["server_kv_mode"] = hdata.get("mode", "unknown")
            knobs["server_drafter"] = hdata.get("drafter") or "none"
            knobs["server_chunked_prefill"] = hdata.get("chunked_prefill", False)
    except Exception:
        pass

    # 5. Derive task archetype & language target
    if target_scope:
        targets = [t.strip() for t in target_scope.split(",") if t.strip()]
        if any("test" in t.lower() for t in targets):
            knobs["task_archetype"] = "test_suite"
        elif any(not os.path.exists(t) for t in targets):
            knobs["task_archetype"] = "greenfield"
        else:
            knobs["task_archetype"] = "safe_patch"

        if any(t.endswith(".js") for t in targets):
            knobs["language_target"] = "javascript"
        elif any(t.endswith(".html") or t.endswith(".css") for t in targets):
            knobs["language_target"] = "html_css"
        elif any(t.endswith(".md") for t in targets):
            knobs["language_target"] = "markdown"

    # 6. Classify failure bucket
    if status.upper() != "SUCCESS":
        err_lower = (error_reason or "").lower()
        if "context" in err_lower or "exceed" in err_lower or "n_ctx" in err_lower:
            knobs["failure_bucket"] = "CONTEXT_OVERFLOW"
        elif "timeout" in err_lower or "504" in err_lower:
            knobs["failure_bucket"] = "SOCKET_TIMEOUT"
        elif "compaction" in err_lower:
            knobs["failure_bucket"] = "COMPACTION_LOOP"
        elif (
            "gateway" in err_lower
            or "502" in err_lower
            or "forwarding failed" in err_lower
        ):
            knobs["failure_bucket"] = "GATEWAY_DISCONNECT"
        elif "reject" in err_lower or "tool" in err_lower:
            knobs["failure_bucket"] = "TOOL_REJECTION"
        else:
            knobs["failure_bucket"] = "PROVIDER_ERROR"

    return knobs


def _log_delegation_ledger(
    sprint_num: int,
    story_num: any,
    title: str,
    mode: str,
    tier: str,
    target_scope: str,
    session_id: str,
    duration_s: float,
    tokens: dict,
    status: str,
    attempts: int = 1,
    verification_cmd: str = "",
    verification_passed: bool = False,
    error_reason: str = "",
    model_name: str = "",
    agent_role: str = "",
    reflection: str = "",
    live_gate_status: str = "UNSPECIFIED",
    live_gate_details: str = "",
):
    """[FEAT-552 / BKM-049 / FEAT-654] Record structured delegation execution to persistent delegation_ledger.jsonl and ICM."""
    knobs = _extract_telemetry_knobs(
        target_scope, model_name, status, error_reason, agent_role=agent_role
    )

    ledger_entry = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "sprint": sprint_num,
        "story": str(story_num),
        "title": title,
        "mode": mode,
        "tier": tier,
        "target_scope": target_scope or "",
        "session_id": session_id or "",
        "duration_s": round(duration_s, 2),
        "tokens": tokens or {},
        "status": status,
        "attempts": attempts,
        "verification_cmd": verification_cmd or "",
        "verification_passed": verification_passed,
        "error_reason": error_reason or "",
        "model": model_name or "unknown",
        "reflection": reflection or "",
        "live_gate_status": live_gate_status,
        "live_gate_details": live_gate_details,
        "knobs": knobs,
    }
    line = json.dumps(ledger_entry) + "\n"
    paths = [
        os.path.expanduser("~/Dev_Lab/HomeLabAI/data/delegation_ledger.jsonl"),
        os.path.expanduser(
            "~/Dev_Lab/Portfolio_Dev/field_notes/data/delegation_ledger.jsonl"
        ),
    ]
    for p in paths:
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "a") as f:
                f.write(line)
        except Exception:
            pass

    # [BKM-049 Feedback Loop] Ingest handover reflection into persistent ICM
    if reflection and reflection.strip():
        try:
            icm_bin = os.path.expanduser("~/.local/bin/icm")
            if not os.path.exists(icm_bin):
                icm_bin = "icm"
            icm_content = f"Story {story_num} ({title}) [{tier} via {model_name}]: {reflection.strip()}"
            subprocess.run(
                [icm_bin, "store", "-t", "delegation_feedback", "-c", icm_content],
                capture_output=True,
                timeout=5,
            )
        except Exception:
            pass

    # [FEAT-552] Auto-Live Web Feed Hook: Refresh delegation_runs.json immediately upon execution completion
    try:
        from infra.sprint_telemetry import export_web_telemetry

        export_web_telemetry()
    except Exception:
        pass


def show_delegation_ledger(limit: int = 20):
    """Display the recent delegation history ledger from delegation_ledger.jsonl."""
    ledger_path = os.path.expanduser("~/Dev_Lab/HomeLabAI/data/delegation_ledger.jsonl")
    if not os.path.exists(ledger_path):
        ledger_path = os.path.expanduser(
            "~/Dev_Lab/Portfolio_Dev/field_notes/data/delegation_ledger.jsonl"
        )
    if not os.path.exists(ledger_path):
        print("ℹ️ No delegation ledger entries recorded yet.")
        return

    entries = []
    try:
        with open(ledger_path, "r") as f:
            for line in f:
                line = line.strip()
                if line:
                    entries.append(json.loads(line))
    except Exception as e:
        print(f"❌ Error reading delegation ledger: {e}")
        return

    if not entries:
        print("ℹ️ Delegation ledger is empty.")
        return

    recent = entries[-limit:]
    print("=" * 110)
    print(
        f"📜 DELEGATION EXECUTION LEDGER (Showing last {len(recent)} of {len(entries)} entries)"
    )
    print("=" * 110)
    print(
        f"{'TIMESTAMP':<19} | {'SPR':<6} | {'STORY':<8} | {'TIER':<10} | {'STATUS':<16} | {'LIVE_GATE':<12} | {'DUR(s)':<7} | {'MODEL'}"
    )
    print("-" * 115)

    local_total = 0
    local_success = 0
    cloud_total = 0
    cloud_success = 0

    for e in entries:
        tier = e.get("tier", "")
        status = e.get("status", "")
        is_success = status == "SUCCESS"
        if "LOCAL" in tier:
            local_total += 1
            if is_success:
                local_success += 1
        elif "CLOUD" in tier:
            cloud_total += 1
            if is_success:
                cloud_success += 1

    for r in recent:
        ts = r.get("timestamp", "")[:19]
        spr = f"SPR-{r.get('sprint', '?')}"
        sty = str(r.get("story", "?"))[:8]
        tier = r.get("tier", "?")[:10]
        status = r.get("status", "?")[:16]
        lg_status = r.get("live_gate_status", "UNSPECIFIED")[:12]
        dur = f"{r.get('duration_s', 0):.1f}"
        model = str(r.get("model", "?"))[:25]
        print(
            f"{ts:<19} | {spr:<6} | {sty:<8} | {tier:<10} | {status:<16} | {lg_status:<12} | {dur:<7} | {model}"
        )

    print("=" * 110)
    print("📊 HISTORICAL AGGREGATE SUMMARY:")
    l_rate = (local_success / local_total * 100) if local_total else 0.0
    c_rate = (cloud_success / cloud_total * 100) if cloud_total else 0.0
    print(
        f"  [SWARM:LOCAL] Runs: {local_total:<4} | Successes: {local_success:<4} | Success Rate: {l_rate:.1f}%"
    )
    print(
        f"  [SWARM:CLOUD] Runs: {cloud_total:<4} | Successes: {cloud_success:<4} | Success Rate: {c_rate:.1f}%"
    )
    print("=" * 110)


def _load_agent_rules(agent_name: str) -> str:
    """[Story 99.0 / BKM-049] Dynamically load and inline the appropriate AGENTS_L*.md rule file."""
    rule_file = "AGENTS_L2.md" if agent_name in ["atlas", "Atlas"] else "AGENTS_L3.md"
    search_paths = [
        os.path.expanduser(f"~/Dev_Lab/{rule_file}"),
        os.path.join(os.getcwd(), rule_file),
        os.path.abspath(os.path.join(os.path.dirname(__file__), f"../../../{rule_file}")),
    ]
    for p in search_paths:
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return f.read().strip()
            except Exception:
                pass
    return ""


def _probe_mcp_server() -> tuple[bool, str]:
    """[Story 99.0 / BKM-024 / FEAT-486 / FEAT-658] Fast stdio JSON-RPC + OpenCode REST /mcp verification with auto-healing."""
    canonical_paths = [
        os.path.expanduser("~/Dev_Lab/HomeLabAI/src/mcp/clara_dna_mcp_server.py"),
        "/home/jallred/AcmeLab/src/clara_dna_mcp_server.py",
    ]
    mcp_script = next((p for p in canonical_paths if os.path.exists(p)), canonical_paths[0])
    py_bin = "/home/jallred/Dev_Lab/HomeLabAI/.venv/bin/python3"
    if not os.path.exists(mcp_script) or not os.path.exists(py_bin):
        return False, f"MCP script or Python binary missing ({mcp_script})"
    try:
        proc = subprocess.Popen(
            [py_bin, mcp_script],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        init_req = json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "delegate_probe", "version": "1.0"}},
        }) + "\n"
        proc.stdin.write(init_req)
        proc.stdin.flush()
        resp_line = proc.stdout.readline()
        proc.terminate()
        if not (resp_line and "result" in json.loads(resp_line)):
            return False, f"Unexpected response from MCP server: {resp_line}"
    except Exception as e:
        return False, f"MCP subprocess probe error: {e}"

    # Verify OpenCode REST /mcp endpoint status
    def _check_opencode_mcp():
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{OPENCODE_REST_PORT}/mcp", headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=3.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                clara_entry = data.get("clara_dna") or data.get("clara-dna") or {}
                clara_status = clara_entry.get("status")
                return clara_status == "connected", clara_status
        except Exception as e:
            return False, str(e)

    is_connected, status_val = _check_opencode_mcp()
    if is_connected:
        return True, "OK"

    # Auto-heal: restart opencode-core.service if connection dropped or failed
    try:
        log_step(0, "MCP_AUTO_HEAL", f"OpenCode MCP status is '{status_val}'. Restarting opencode-core.service...", severity="WARNING")
        subprocess.run(["systemctl", "--user", "restart", "opencode-core.service"], check=False)
        for _ in range(6):
            time.sleep(1.0)
            is_conn, stat = _check_opencode_mcp()
            if is_conn:
                return True, "OK (auto-healed opencode-core.service)"
        return False, f"OpenCode MCP status remained '{stat}' after auto-heal restart"
    except Exception as e:
        return False, f"Auto-heal failed: {e}"


def check_cloud_quota(provider="opencode"):
    """
    [FEAT-Q01] Quick cloud quota & rate limit sentinel check.
    Pings provider status and notifies orchestrator of rate-limit reset windows.
    """
    print(
        f"[*] Pre-flight check: Probing {provider} cloud endpoint status...", flush=True
    )
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{OPENCODE_REST_PORT}/session",
            data=json.dumps({"directory": "/tmp"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            session_id = data.get("id")
            if session_id:
                print(
                    f"[+] OpenCode core engine listening on port {OPENCODE_REST_PORT}. Temp session: {session_id}",
                    flush=True,
                )
                # [CLEANUP] Purge temporary probe session so it does not leave an empty "New session" entry in OpenCode dashboard
                try:
                    del_req = urllib.request.Request(
                        f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/{session_id}",
                        method="DELETE",
                    )
                    with urllib.request.urlopen(del_req, timeout=3):
                        pass
                except Exception:
                    pass
                return True
    except Exception as e:
        print(f"[!] Warning: OpenCode core engine check failed: {e}", flush=True)
        _log_pager_event(
            f"OpenCode core engine pre-flight probe failed: {e}", severity="WARNING"
        )
        return False
    return True


DEFAULT_TARGET_DIR = os.path.expanduser("~/Dev_Lab")
OPENCODE_BIN = os.path.expanduser("~/.opencode/bin/opencode")


def wake_m5_air():
    """[BKM-039] Send Wake-on-LAN Magic Packet to macOS M5-Air to prevent sleep timeouts."""
    import socket

    m5_mac = "00:e0:4c:0a:0b:ad".replace(":", "").replace("-", "")
    data = bytes.fromhex("FF" * 6 + m5_mac * 16)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.sendto(data, ("192.168.1.255", 9))
            s.sendto(data, ("192.168.1.46", 9))
        print(
            "[*] [WOL] Sent Wake-on-LAN Magic Packet to M5-Air (192.168.1.46).",
            flush=True,
        )
    except Exception as e:
        print(f"[!] [WOL] Magic Packet broadcast failed (non-fatal): {e}", flush=True)


def wake_web_ui():
    """
    [BKM-034 Socket Wakeup] opencode.socket is a user-level systemd socket unit
    (StopWhenUnneeded=true) that proxies 0.0.0.0:4096 -> 127.0.0.1:4097.
    A TCP connect to port 4096 triggers the socket activation chain:
      opencode.socket -> opencode-proxy.service -> codex backend on 4097.
    Without this touch, the web UI at http://192.168.1.238:4096/ is unreachable.
    """
    wake_m5_air()
    print(
        f"[*] Waking web UI via socket touch on port {OPENCODE_WEB_PORT}...", flush=True
    )
    try:
        req = urllib.request.Request(OPENCODE_WEB_URL)
        with urllib.request.urlopen(req, timeout=10):
            pass
        print(
            f"[+] Web UI live at http://192.168.1.240:{OPENCODE_WEB_PORT}/ (Ethernet) | http://192.168.1.238:{OPENCODE_WEB_PORT}/ (Wi-Fi)", flush=True
        )
    except Exception as e:
        print(f"[~] Web UI touch attempted (may need a moment): {e}", flush=True)


def _extract_sprint_summary(sprint_doc_path: str) -> str:
    """[BKM-034 Tier 1] Extract the Executive Summary & Architectural Contract from a sprint plan."""
    if not sprint_doc_path or not os.path.exists(sprint_doc_path):
        return ""
    try:
        with open(sprint_doc_path, "r", encoding="utf-8") as f:
            content = f.read()
        match = re.search(
            r"## 🧭 Executive Summary & Architectural Contract(.*?)(?=## 📋 Granular Story Breakdown|\Z)",
            content,
            re.DOTALL,
        )
        if match:
            summary = match.group(1).strip()
            if len(summary) > 2500:
                summary = (
                    summary[:2500]
                    + "\n...(truncated for prompt efficiency, see full doc on disk)"
                )
            return summary
    except Exception:
        pass


def _format_error_context(exc) -> str:
    """Extracts deep diagnostic context from HTTP errors, systemd journal, and silicon ping."""
    details = []
    if isinstance(exc, urllib.error.HTTPError):
        details.append(f"HTTP Status: {exc.code} {exc.reason}")
        try:
            raw_body = exc.read().decode("utf-8", errors="replace")
            if raw_body:
                try:
                    body_json = json.loads(raw_body)
                    err_name = body_json.get("name") or body_json.get("error", {}).get(
                        "type", "Error"
                    )
                    err_msg = (
                        body_json.get("data", {}).get("message")
                        or body_json.get("error", {}).get("message")
                        or str(body_json)
                    )
                    err_ref = body_json.get("data", {}).get("ref") or body_json.get(
                        "ref", ""
                    )
                    details.append(f"  ├─ Error Name: {err_name}")
                    details.append(f"  ├─ Server Message: {err_msg}")
                    if err_ref:
                        details.append(f"  ├─ Reference: {err_ref}")
                except Exception:
                    details.append(f"  ├─ Response Body: {raw_body[:250]}")
        except Exception:
            pass

        if exc.code == 500:
            try:
                res = subprocess.run(
                    [
                        "journalctl",
                        "--user",
                        "-u",
                        "opencode-core.service",
                        "-n",
                        "3",
                        "--no-pager",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=2.0,
                )
                if res.stdout:
                    jlines = [
                        line.strip()
                        for line in res.stdout.strip().splitlines()
                        if line.strip()
                    ]
                    if jlines:
                        details.append("  ├─ Core Service Journal (tail):")
                        for jl in jlines[-2:]:
                            details.append(f"  │    {jl}")
            except Exception:
                pass
    else:
        details.append(f"Exception: {exc}")

    m5_status = "UNKNOWN"
    w4090_status = "UNKNOWN"
    try:
        import socket

        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.3)
        m5_status = (
            "UP" if s.connect_ex((M5_AIR_HOST, 8002)) == 0 else "DOWN/REFUSED"
        )
        s.close()
    except Exception:
        m5_status = "ERROR"

    try:
        import socket

        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.3)
        w4090_status = (
            "UP" if s.connect_ex((KENDER_HOST, 11434)) == 0 else "DOWN/REFUSED"
        )
        s.close()
    except Exception:
        w4090_status = "ERROR"

    details.append(
        f"  └─ Silicon Reachability: M5(8002)={m5_status} | 4090(11434)={w4090_status}"
    )
    return "\n".join(details)


def _ping_host(host: str, port: int, timeout: float = 0.5) -> bool:
    """Fast socket reachability probe for federated silicon endpoints."""
    import socket

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        ok = s.connect_ex((host, port)) == 0
        s.close()
        return ok
    except Exception:
        return False


def aggregate_sub_inference_tokens(since_timestamp: float = 0.0) -> dict:
    """[Story 100.5 / FEAT-649] Ingest sub-inference receipts from .jit_cache/sub_inference_ledger.jsonl.

    Returns aggregated token breakdown: {
        'prompt_tokens': int,
        'completion_tokens': int,
        'total_tokens': int,
        'entries_count': int
    }
    """
    ledger_path = os.path.expanduser("~/Dev_Lab/.jit_cache/sub_inference_ledger.jsonl")
    totals = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "entries_count": 0,
    }
    if not os.path.exists(ledger_path):
        return totals
    try:
        with open(ledger_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    ts = entry.get("timestamp", 0)
                    if ts >= since_timestamp:
                        totals["prompt_tokens"] += entry.get("prompt_tokens", 0)
                        totals["completion_tokens"] += entry.get("completion_tokens", 0)
                        totals["total_tokens"] += entry.get("total_tokens", 0)
                        totals["entries_count"] += 1
                except Exception:
                    continue
    except Exception:
        pass
    return totals


def record_swarm_telemetry(
    story_num: int,
    sprint_num: int,
    title: str,
    model_obj: dict,
    duration: float,
    tokens: dict,
    text_len: int,
    start_time: float = 0.0,
    raw_tp: float = None,
):
    """[Story 100.5 / FEAT-649] Unified Swarm Telemetry blending OpenCode direct LLM tokens with M5 Air sub-inference receipts."""
    sub_inf = aggregate_sub_inference_tokens(since_timestamp=start_time)
    if sub_inf["total_tokens"] > 0:
        if isinstance(tokens, dict):
            tokens["sub_inference"] = sub_inf
            tokens["blended_total"] = tokens.get("total", 0) + sub_inf["total_tokens"]
        try:
            from infra.cumulative_telemetry import log_telemetry_event
            sub_duration = max(1.0, float(duration)) if duration else 1.0
            log_telemetry_event(
                source=f"delegate.py (Sub-Inference Story {story_num})",
                task_title=f"{title} [M5 Air Map-Reduce]",
                seat="Apple M5 Air",
                provider="mlx_headroom",
                model=sub_inf.get("model") or "my-m5-mlx/default",
                tokens_generated=sub_inf["completion_tokens"],
                duration_seconds=sub_duration,
            )
        except Exception:
            pass

    _log_live_usage_telemetry(
        story_num, sprint_num, title, model_obj, duration, tokens, text_len, raw_tp=raw_tp
    )


def _log_live_usage_telemetry(
    story_num: int,
    sprint_num: int,
    title: str,
    model_obj: dict,
    duration: float,
    tokens: dict,
    text_len: int,
    raw_tp: float = None,
):
    """[FEAT-498] Unified Swarm Telemetry Tap for live_usage_stream.jsonl & cumulative_tokens.json"""
    try:
        from infra.cumulative_telemetry import log_telemetry_event

        out_tokens = tokens.get("output", 0) if isinstance(tokens, dict) else 0
        if out_tokens == 0 and text_len > 0:
            out_tokens = max(1, int(text_len / 4.0))

        provider_id = (
            model_obj.get("providerID", "unknown")
            if isinstance(model_obj, dict)
            else "unknown"
        )
        model_id = (
            model_obj.get("modelID", "unknown")
            if isinstance(model_obj, dict)
            else str(model_obj)
        )

        seat = "Cloud Swarm"
        if "4090" in provider_id or "kender" in provider_id or "windows" in provider_id:
            seat = "Windows 4090RTX"
        elif "m5" in provider_id or "mlx" in provider_id:
            seat = "Apple M5 Air"
        elif "z87" in provider_id or "vllm" in provider_id:
            seat = "Linux 2080ti"

        safe_dur = max(1.0, float(duration)) if duration else 1.0
        log_telemetry_event(
            source=f"delegate.py (Story {story_num})",
            task_title=title,
            seat=seat,
            provider=provider_id,
            model=model_id,
            tokens_generated=out_tokens,
            duration_seconds=safe_dur,
            raw_throughput_tok_s=raw_tp,
        )
    except Exception:
        pass


def _is_provider_reachable(provider_id: str) -> bool:
    """Pre-probes local silicon endpoints (0.8s timeout) to avoid 60s OpenCode HTTP socket stalls."""
    if "4090" in provider_id or "kender" in provider_id or "windows" in provider_id:
        return _ping_host(KENDER_HOST, 11434, timeout=0.5)
    if "m5" in provider_id or "mlx" in provider_id:
        return _ping_host(M5_AIR_HOST, 8000, timeout=0.5) or _ping_host(M5_AIR_HOST, 8002, timeout=0.5)
    return True


def _run_bkm049_diagnostics(
    story_num: int, feedback_round: int, reason: str = "", session_id: str | None = None
) -> dict:
    """[BKM-049] Mandatory Three-Tier Diagnostic Probes between execution feedback rounds (Remediation Rounds).
    1. Server & Silicon State (Port 4097, Port 8002/8000, GPU/sockets)
    2. Session Transcripts & Messages (OpenCode REST messages, compaction loops, tool rejections)
    3. Harness & Configuration Audit
    """
    sid = session_id or _ACTIVE_SESSION_ID
    diag = {
        "story": story_num,
        "feedback_round": feedback_round,
        "reason": reason,
        "session_id": sid,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "opencode_rest": _ping_host("127.0.0.1", OPENCODE_REST_PORT),
        "m5_silicon": _ping_host(M5_AIR_HOST, 8002)
        or _ping_host(M5_AIR_HOST, 8000),
        "w4090_silicon": _ping_host(KENDER_HOST, 11434),
        "session_turns": 0,
        "session_errors": [],
    }

    # Deep Session Message Inspection via REST
    if sid and diag["opencode_rest"]:
        try:
            m_req = urllib.request.Request(
                f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/{sid}/message"
            )
            with urllib.request.urlopen(m_req, timeout=3.0) as m_resp:
                msgs = json.loads(m_resp.read().decode("utf-8"))
                diag["session_turns"] = len(msgs)

                # Scan messages for compaction loops, provider errors, and tool failures
                for m in msgs[-15:]:
                    for p in m.get("parts", []):
                        t = p.get("text", "")
                        if (
                            "exceeded" in t.lower()
                            or "limit" in t.lower()
                            or "error" in t.lower()
                            or "compaction" in t.lower()
                        ):
                            snip = t.strip()[:180]
                            if snip not in diag["session_errors"]:
                                diag["session_errors"].append(snip)
        except Exception:
            pass

    try:
        j_res = subprocess.run(
            [
                "journalctl",
                "--user",
                "-u",
                "opencode-core.service",
                "-n",
                "3",
                "--no-pager",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
        )
        diag["journal_tail"] = (
            j_res.stdout.strip().splitlines()[-2:] if j_res.stdout else []
        )
    except Exception:
        diag["journal_tail"] = []

    err_summary = (
        f" | Errors: {diag['session_errors'][:2]}" if diag["session_errors"] else ""
    )
    summary_str = (
        f"[BKM-049 DIAGNOSTIC] Feedback Round {feedback_round} ({reason}): "
        f"REST:4097={'UP' if diag['opencode_rest'] else 'DOWN'} | "
        f"M5:8002={'UP' if diag['m5_silicon'] else 'DOWN'} | "
        f"W4090:11434={'UP' if diag['w4090_silicon'] else 'DOWN'} | "
        f"Turns: {diag['session_turns']}{err_summary}"
    )
    log_step(story_num, "BKM049_DIAGNOSTICS", summary_str, severity="WARNING")
    print(f"\n🩺 {summary_str}", flush=True)
    if diag["session_errors"]:
        print(
            f"   └─ Subagent Internal Errors Detected ({len(diag['session_errors'])}):",
            flush=True,
        )
        for se in diag["session_errors"]:
            print(f"      • {se}", flush=True)
    print(
        "   💡 [PLAYBOOK AUDIT]: Review OPENAGENT_HANDOVER_PLAYBOOK.md to avoid common pitfalls (MCP bloat, agent inversion, root indexing, concurrency deadlocks).",
        flush=True,
    )

    try:
        subprocess.run(
            [
                "icm",
                "store",
                "-t",
                "errors-resolved",
                "-c",
                f"BKM-049 Diagnostics for Story {story_num} (Feedback Round {feedback_round}, {reason}): {summary_str}",
                "-i",
                "medium",
                "-k",
                f"bkm049,diagnostics,feedback-round,story-{story_num}",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except Exception:
        pass
    return diag


def _verify_and_sync_service_freshness(story_num):
    """[FEAT-553] Verify opencode-core.service PID was started after latest config mtime. Auto-restart if stale."""
    configs = [
        os.path.expanduser("~/Dev_Lab/opencode.json"),
        os.path.expanduser("~/.config/opencode/oh-my-openagent.json"),
    ]
    existing_configs = [c for c in configs if os.path.exists(c)]
    if not existing_configs:
        return

    try:
        res = subprocess.run(
            [
                "systemctl",
                "--user",
                "show",
                "opencode-core.service",
                "--property=MainPID",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        pid_str = res.stdout.strip().split("=")[-1]
        if not pid_str or pid_str == "0":
            return
        pid = int(pid_str)
        proc_stat = os.stat(f"/proc/{pid}")
        proc_start_time = proc_stat.st_mtime

        stale_configs = [
            c for c in existing_configs if os.path.getmtime(c) > proc_start_time
        ]
        if stale_configs:
            log_step(
                story_num,
                "STALE_SERVICE_SYNC",
                f"Config modification detected after service start ({', '.join(os.path.basename(c) for c in stale_configs)}). Hot-restarting opencode-core.service...",
            )
            subprocess.run(
                ["systemctl", "--user", "restart", "opencode-core.service"], check=False
            )
            time.sleep(2.0)
    except Exception:
        pass


def _prewarm_target_context(target_files: str | None, story_num: int | str, title: str, details: str):
    """[FEAT-643] Pre-warm semantic context cache in .jit_cache via M5 Air Neural Map-Reduce asynchronously."""
    if not target_files:
        return
    import threading

    def _worker():
        try:
            homelab_src = os.path.expanduser("~/Dev_Lab/HomeLabAI/src")
            if homelab_src not in sys.path:
                sys.path.insert(0, homelab_src)
            from v5.cognition.context_prewarmer import prewarm_files
            files = [f.strip() for f in target_files.split(",") if f.strip()]
            if files:
                prewarm_files(files, max_workers=4)
        except Exception as e:
            sys.stderr.write(f"[*] Async pre-warm warning: {e}\n")

    t = threading.Thread(target=_worker, name=f"prewarm_{story_num}", daemon=True)
    t.start()


def _write_conductor_notes(target_files: str | None, sprint_num: int, story_num: any, title: str):
    """[FEAT-647 / DISC-012 / Story 100.3] Pre-compute conductor patch notes for $L_3$ JITC grounding.

    Writes AST anchors, diff directives, and story directives to
    .jit_cache/clara_conductor_notes.json (with /tmp fallback), which the `jit_research` / `research`
    tool serves back to workers as "empirical findings" instead of letting them
    unconstrainedly wander the repo.

    [Story 116.26A] Resume guard: if the conductor notes already contain a staged
    blueprint for this story (non-empty), do NOT overwrite — preserve Atlas's
    staged blueprint across session resume.
    """
    if not target_files:
        return
    # [Story 116.26A] Preserve staged notes on resume: never overwrite existing staged blueprint.
    jit_cache_dir = os.path.expanduser("~/Dev_Lab/.jit_cache")
    _existing_notes_path = os.path.join(jit_cache_dir, "clara_conductor_notes.json")
    if os.path.isfile(_existing_notes_path):
        try:
            with open(_existing_notes_path, "r", encoding="utf-8") as _ef:
                _existing = json.load(_ef)
            if isinstance(_existing, dict) and _existing:
                for _f in [f.strip() for f in target_files.split(",") if f.strip()]:
                    _entry = _existing.get(_f)
                    if isinstance(_entry, dict) and (
                        _entry.get("plan_content")
                        or _entry.get("patch_blueprint")
                        or (str(_entry.get("story", "")) == str(story_num) and _entry.get("notes"))
                    ):
                        sys.stderr.write(
                            f"[*] Conductor notes preserved on resume for story {story_num} (skipping overwrite)\n"
                        )
                        return
        except Exception:
            pass
    jit_cache_dir = os.path.expanduser("~/Dev_Lab/.jit_cache")
    os.makedirs(jit_cache_dir, exist_ok=True)
    notes_paths = [
        os.path.join(jit_cache_dir, "clara_conductor_notes.json"),
        "/tmp/clara_conductor_notes.json",
    ]
    notes = {}
    try:
        for path in [f.strip() for f in target_files.split(",") if f.strip()]:
            ast_anchor_lines = []
            try:
                with open(os.path.expanduser(path), "r", encoding="utf-8") as f:
                    src = f.read()
                    for i, line in enumerate(src.splitlines(), 1):
                        if re.match(r"^(def |class |@)", line.strip()):
                            ast_anchor_lines.append(f"L{i}: {line.strip()}")
            except Exception:
                ast_anchor_lines = []
            notes[path] = {
                "sprint": sprint_num,
                "story": str(story_num),
                "story_title": title,
                "notes": f"Conductor directive for Sprint {sprint_num} Story {story_num}: {title}.",
                "ast_anchors": ast_anchor_lines,
                "diff_directives": [f"Apply story {story_num} edits to {path}"],
            }
        for n_path in notes_paths:
            try:
                with open(n_path, "w", encoding="utf-8") as f:
                    json.dump(notes, f, indent=2)
            except Exception:
                pass
    except Exception as e:
        sys.stderr.write(f"[*] Conductor cache write failed: {e}\n")


# [FEAT-440] Taxonomy Separation: Agent DNA vs. User Work History
def delegate(
    story_num,
    title,
    reference_file,
    details,
    verification,
    sprint_num=50,
    target_dir=None,
    agent=None,
    mode="local",
    target_files=None,
    session_id=None,
    sprint_doc=None,
    local_only=True,
    cloud_only=False,
    profile="auto",
    feedback_prompt=None,
    feedback_round=1,
):
    """Dispatch a single-shot story specification to OpenAgent swarm via REST session attachment (BKM-049)."""
    import random
    import threading

    # [Directory Protection Pre-Check]
    # Automatically infer target_dir if omitted, and verify .opencodeignore exists.
    if (
        not target_dir
        or target_dir == DEFAULT_TARGET_DIR
        or target_dir == os.path.expanduser("~")
    ):
        probe = target_files or reference_file or ""
        candidate = None
        for part in probe.replace(",", " ").split():
            clean_part = part.strip()
            if not clean_part:
                continue
            # Try path itself or parent dirs if file does not exist yet
            p_dir = clean_part
            if os.path.exists(clean_part) and not os.path.isdir(clean_part):
                p_dir = os.path.dirname(clean_part)
            elif not os.path.exists(clean_part):
                p_dir = os.path.dirname(clean_part)

            curr = os.path.abspath(p_dir) if p_dir else ""
            while curr and curr != "/" and curr != os.path.expanduser("~"):
                if os.path.exists(
                    os.path.join(curr, ".opencodeignore")
                ) and not os.path.exists(os.path.join(curr, ".gitmodules")):
                    candidate = curr
                    break
                curr = os.path.dirname(curr)
            if candidate:
                break

        if not candidate:
            if "Portfolio_Dev" in probe:
                candidate = os.path.expanduser("~/Dev_Lab/Portfolio_Dev")
            else:
                candidate = os.path.expanduser("~/Dev_Lab/HomeLabAI")
        target_dir = candidate

    # Pre-check protection: target_dir must contain .opencodeignore and must not be root monorepo
    if not os.path.exists(os.path.join(target_dir, ".opencodeignore")):
        print(
            f"\n❌ [DELEGATION REJECTED]: Target directory '{target_dir}' is unprotected (missing .opencodeignore).",
            file=sys.stderr,
        )
        print(
            "   Scoping to an unprotected directory risks severe workspace token bloat.",
            file=sys.stderr,
        )
        print(
            "   Specify a valid project directory via --dir or ensure .opencodeignore exists.",
            file=sys.stderr,
        )
        sys.exit(1)

    if os.path.exists(os.path.join(target_dir, ".gitmodules")):
        print(
            f"\n❌ [DELEGATION REJECTED]: Target directory '{target_dir}' is the top-level monorepo root.",
            file=sys.stderr,
        )
        print(
            "   Direct monorepo root indexing is forbidden by playbook (causes multi-repo context explosion).",
            file=sys.stderr,
        )
        print(
            "   Scope delegation to a child submodule directory (e.g. --dir HomeLabAI).",
            file=sys.stderr,
        )
        sys.exit(1)

    # [BKM-049 / BKM-061] Canonical Topology Gate
    if mode == "oracle":
        cloud_only = True
        local_only = False
        agent = "oracle"
    elif mode == "cloud" or cloud_only:
        cloud_only = True
        local_only = False
        if agent and agent not in ("sisyphus", "default"):
            print(
                f"\n❌ [DELEGATION REJECTED]: Agent '{agent}' is invalid for --cloud mode.",
                file=sys.stderr,
            )
            print(
                "   Cloud execution strictly routes to Sisyphus (Executor) or Oracle (Synthesizer).",
                file=sys.stderr,
            )
            print(
                "   See OPENAGENT_HANDOVER_PLAYBOOK.md for topology specifications.",
                file=sys.stderr,
            )
            sys.exit(1)
        agent = agent if agent else "sisyphus"
    elif mode == "local" or local_only:
        local_only = True
        cloud_only = False
        if agent and agent not in (
            "atlas",
            "sisyphus-junior",
            "junior",
            "hephaestus",
            "daedalus",
            "default",
        ):
            print(
                f"\n❌ [DELEGATION REJECTED]: Agent '{agent}' is invalid for --local mode.",
                file=sys.stderr,
            )
            print(
                "   Local execution strictly routes to Atlas (KENDER 4090 Conductor) or Junior (M5 Air Leaf Worker).",
                file=sys.stderr,
            )
            print(
                "   See OPENAGENT_HANDOVER_PLAYBOOK.md for topology specifications.",
                file=sys.stderr,
            )
            sys.exit(1)
        agent = agent if agent else "atlas"
    else:
        agent = agent if agent else "atlas"

    _target_display = target_files if target_files else reference_file
    live_gate_status = "UNSPECIFIED"
    live_gate_details = ""
    global _CURRENT_DISPATCH_CONTEXT, _ORACLE_ESCALATION_TRIGGERED, _WATCHDOG_ABORT_TRIGGERED
    _ORACLE_ESCALATION_TRIGGERED = False
    _CURRENT_DISPATCH_CONTEXT = {
        "story_num": str(story_num),
        "title": title,
        "reference_file": reference_file,
        "target_files": target_files,
        "details": details,
        "verification": verification,
        "sprint_num": sprint_num,
        "target_dir": target_dir,
        "mode": mode,
        "agent": agent,
        "local_only": local_only,
        "cloud_only": cloud_only,
        "profile": profile,
        "feedback_round": int(feedback_round),
    }
    log_step(
        story_num,
        "START",
        f"Initiating delegation ({mode.upper()}) for Sprint {sprint_num} '{title}' (agent: {agent}, reference: {reference_file}, target: {_target_display})",
    )

    # 1. Pre-flight quota check & service ignition
    check_cloud_quota()
    _verify_and_sync_service_freshness(story_num)
    _prewarm_target_context(target_files, story_num, title, details)
    _write_conductor_notes(target_files, sprint_num, story_num, title)

    # Auto-start opencode-core.service if inactive (Scale-to-Zero resilience)
    try:
        subprocess.run(
            ["systemctl", "--user", "start", "opencode-core.service"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(1.5)
    except Exception:
        pass

    # [BKM-049 / Anti-Parallel Execution Gate]
    # Check if any prior session is still actively running in OpenCode.
    # If a live execution is in progress and we are not explicitly attaching via --session-id, REJECT to prevent parallel race conditions.
    if not session_id:
        try:
            status_req = urllib.request.Request(
                f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/status"
            )
            with urllib.request.urlopen(status_req, timeout=3) as st_resp:
                st_data = json.loads(st_resp.read().decode("utf-8"))
                active_sessions = []
                if isinstance(st_data, dict):
                    active_sessions = [
                        s_id
                        for s_id, s_info in st_data.items()
                        if isinstance(s_info, dict)
                        and s_info.get("status") in ("running", "busy")
                    ]
                elif isinstance(st_data, list):
                    active_sessions = [
                        s.get("id")
                        for s in st_data
                        if isinstance(s, dict)
                        and s.get("status") in ("running", "busy")
                    ]

                if active_sessions:
                    log_step(
                        story_num,
                        "ACTIVE_SESSION_GATE_REJECTED",
                        f"REJECTED: Session {active_sessions[0]} is still actively running. Parallel delegation is strictly forbidden per BKM-049.",
                        severity="CRITICAL",
                    )
                    print(
                        f"\n[!!!] ANTI-PARALLEL GATE TRIGGERED: Session {active_sessions[0]} is still active.",
                        file=sys.stderr,
                    )
                    print(
                        f"[!!!] Wait for it to complete or terminate it before launching Story {story_num}.",
                        file=sys.stderr,
                    )
                    sys.exit(1)
        except Exception:
            pass

    session_title = f"Sprint {sprint_num} Story {story_num} (Run {int(time.time())}) — [{mode.upper()}:{agent.upper()}] {title}"

    # Dynamically resolve agent model bindings from oh-my-openagent.json (declarative source of record)
    agent_model_bindings = {}
    omo_config_path = os.path.expanduser("~/.config/opencode/oh-my-openagent.json")
    if os.path.exists(omo_config_path):
        try:
            with open(omo_config_path, "r", encoding="utf-8") as f:
                omo_cfg = json.load(f)
                agents_cfg = omo_cfg.get("agents", {})
                for a_name, a_info in agents_cfg.items():
                    raw_model = a_info.get("model", "")
                    if "/" in raw_model:
                        prov, mod = raw_model.split("/", 1)
                        agent_model_bindings[a_name] = {
                            "providerID": prov,
                            "modelID": mod,
                        }
                if "sisyphus-junior" in agent_model_bindings and "junior" not in agent_model_bindings:
                    agent_model_bindings["junior"] = agent_model_bindings["sisyphus-junior"]
        except Exception:
            pass

    # 2. Attach to existing session or create a fresh session via REST API on port 4097
    active_session_valid = False
    if session_id:
        try:
            check_req = urllib.request.Request(
                f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/{session_id}"
            )
            with urllib.request.urlopen(check_req, timeout=3) as c_resp:
                if c_resp.status == 200:
                    active_session_valid = True
                    log_step(
                        story_num,
                        "SESSION_REUSED",
                        f"Reusing verified REST session {session_id}",
                    )
        except Exception:
            active_session_valid = False

    if not active_session_valid:
        # Pre-flight Live MCP Server Probe
        mcp_ok, mcp_msg = _probe_mcp_server()
        if not mcp_ok:
            log_step(
                story_num,
                "MCP_PREFLIGHT_FAILED",
                f"Canonical MCP server probe failed: {mcp_msg}",
                severity="CRITICAL",
            )
            sys.exit(1)
        else:
            log_step(
                story_num,
                "MCP_PREFLIGHT_OK",
                "Canonical MCP server (:stdio) verified live with all mandatory tools",
            )

        try:
            session_payload = {
                "directory": target_dir,
                "title": session_title,
                "agent": agent,
            }
            if agent in agent_model_bindings:
                session_payload["model"] = {
                    "providerID": agent_model_bindings[agent]["providerID"],
                    "id": agent_model_bindings[agent]["modelID"],
                }
            req = urllib.request.Request(
                f"http://127.0.0.1:{OPENCODE_REST_PORT}/session",
                data=json.dumps(session_payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                session_id = data["id"]
                log_step(
                    story_num, "SESSION_CREATED", f"Created REST session {session_id}"
                )
                # Also send explicit PATCH to ensure title overrides background auto-namer
                try:
                    title_req = urllib.request.Request(
                        f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/{session_id}",
                        data=json.dumps({"title": session_title}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="PATCH",
                    )
                    with urllib.request.urlopen(title_req, timeout=5):
                        pass
                except Exception:
                    pass
        except Exception as e:
            log_step(
                story_num,
                "SESSION_FAILED",
                f"Failed to create session via REST on port {OPENCODE_REST_PORT}: {e}",
                severity="CRITICAL",
            )
            sys.exit(1)

    # 3. Poke Web UI (socket activation) AFTER session creation so Web GUI discovers new session
    global _ACTIVE_SESSION_ID
    _ACTIVE_SESSION_ID = session_id
    _register_active_session(session_id, session_title, agent)
    wake_web_ui()
    log_step(
        story_num,
        "WEB_UI_LINK",
        f"Direct Web UI Link: http://192.168.1.240:{OPENCODE_WEB_PORT}/#/session/{session_id} | http://192.168.1.238:{OPENCODE_WEB_PORT}/#/session/{session_id}",
    )

    # Build dynamic prompt blueprint based on mode
    if mode == "oracle":
        mandate_block = """[LONG-CONTEXT SYNTHESIS & INSIGHT ORACLE DIRECTIVE — READ-ONLY]
You are the Cloud Oracle (Powered by Nemotron-120B / Command-A+ / Groq-70B).
You are strictly an advisory synthesizer. You MUST NOT edit files or emit file edit tool calls.
Your goal is high-level conceptual structuring, thematic clustering, and adversarial review:
  1. THEMATIC CLUSTERING & RECURRING AXIOMS: Group raw notes without altering verbatim origin quotes.
  2. SEQUENCED OUTLINE PROPOSAL: Structured sections with proposed WIS-xxx mappings.
  3. ADVERSARIAL PEER REVIEW: Scrutinize logical gaps, KV/context assumptions, and missing literature.
  4. ACADEMIC TAXONOMY BRIDGES: Map informal engineering idioms to formal literature citations."""
        note_block = "[NOTE] Output the conceptual synthesis / adversarial review report in markdown only. Apply ZERO file edits."
    elif agent == "atlas":
        # Calculate approximate line range in sprint document for Story pointer
        _sprint_line_pointer = ""
        if reference_file and os.path.exists(reference_file):
            try:
                with open(reference_file, "r") as rf:
                    r_lines = rf.readlines()
                    start_idx = None
                    end_idx = None
                    # Priority 1: Match heading line containing Story <num>
                    for idx, line in enumerate(r_lines):
                        s = line.strip()
                        if s.startswith("#") and f"Story {story_num}" in s:
                            start_idx = idx + 1
                            break
                    # Priority 2: Substring anywhere
                    if not start_idx:
                        for idx, line in enumerate(r_lines):
                            if f"Story {story_num}" in line:
                                start_idx = idx + 1
                                break
                    if start_idx:
                        first_line = r_lines[start_idx - 1].lstrip()
                        header_level = len(first_line) - len(first_line.lstrip("#")) or 4
                        for idx in range(start_idx, len(r_lines)):
                            cur = r_lines[idx].lstrip()
                            if cur.startswith("#"):
                                cur_lvl = len(cur) - len(cur.lstrip("#"))
                                if cur_lvl <= header_level:
                                    end_idx = idx
                                    break
                            elif cur.startswith("---") and idx > start_idx + 3:
                                end_idx = idx
                                break
                        if not end_idx:
                            end_idx = min(len(r_lines), start_idx + 80)
                        _sprint_line_pointer = f" (Lines {start_idx}–{end_idx})"
            except Exception:
                pass

        _coder_category = "deep" if cloud_only else "quick"
        mandate_block = f"""[STORY {story_num}: {title}]
Sprint Reference: {reference_file}{_sprint_line_pointer}
Edit Target(s): {target_files or reference_file}

[ORCHESTRATION DIRECTIVE]
Operate strictly under AGENTS_L2.md. Ingest Story {story_num}. Use jit_read to inspect file outlines and slice exact line ranges, keeping conductor context pristine (<2,000 tokens). Stage blueprints via jit_stage(target_file, ...) and synthesize a single bounded (<2,000 token) contract for Layer 3 via task(category='{_coder_category}', run_in_background=False). Do NOT background the subagent (`run_in_background=False`). Await Layer 3 worker execution results, verify with bash, and synthesize the final [HANDOVER REFLECTION] to AGY.
If ANY tool in your manifest is unavailable, or contract is under-specified, FAST-HALT IMMEDIATELY ON TURN 1 (<50 tokens) with:
[BLOCKER REPORT: TOOL UNAVAILABLE]
Reason: <tool_name> is unavailable.
Strictly zero internal reasoning monologues once a blocker is detected."""
        note_block = f"[NOTE] Ingest requirements and dispatch a bounded contract to Junior via task(category='{_coder_category}')."
    else:
        mandate_block = f"""[STORY {story_num}: {title}]
The architectural plan for this task is vetted and solid. Do not perform open-ended file searches or re-plan the system. All exact implementation details, AST anchors, and patch blueprints come directly from your JITC research tool. Trust the plan, and verify the live details by running jit_research(target_file) on Turn 1. 1) Review empirical findings from jit_research(). 2) Apply surgical changes via safe_patch(). 3) Run verification (call jit_diagnose(traceback) on failure). 4) Call jit_checkpoint() on pass.
If ANY mandatory tool is missing or fails, FAST-HALT IMMEDIATELY ON TURN 1 (<50 tokens) with:
[BLOCKER REPORT: TOOL UNAVAILABLE]
Reason: <tool_name> is unavailable.
Strictly zero internal reasoning monologues once a blocker is detected."""
        _edit_scope = target_files if target_files else reference_file
        note_block = f"[NOTE] Apply code modifications strictly to {_edit_scope}."

    # [BKM-034 Two-Tier Payload Construction]
    effective_sprint_doc = sprint_doc or (
        reference_file if reference_file and "SPRINT_PLAN" in reference_file else None
    )
    tier1_block = ""
    if not local_only and effective_sprint_doc:
        sprint_summary = _extract_sprint_summary(effective_sprint_doc)
        if sprint_summary:
            tier1_block = f"""[TIER 1: GLOBAL SPRINT SITUATIONAL AWARENESS]
Sprint Reference: {effective_sprint_doc}
{sprint_summary}

---
"""

    # [FEAT-600 / LAB-019 / FEAT-631] Resident Ambient Memory & Knowledge Recall for OpenAgent Dispatches
    ambient_grounding_block = ""
    if local_only:
        log_step(
            story_num,
            "AMBIENT_HOOK",
            "Bypassed ambient recall for local silicon to preserve KENDER 4090 / M5 Air context budget",
        )
    else:
        ambient_grounding_block = _fetch_cloud_ambient_grounding(
            story_num, title, details, agent
        )
        if ambient_grounding_block:
            log_step(
                story_num,
                "AMBIENT_HOOK",
                "Active ambient recall injected for Cloud/Oracle",
            )

    if local_only and effective_sprint_doc:
        tier1_block = f"""[TIER 1: SPRINT REFERENCE]
Reference File: {effective_sprint_doc}

---
"""

    # Optional target file snippet injection
    target_snippet_block = ""
    if (
        not local_only
        and target_files
        and os.path.exists(target_files.split(",")[0].strip())
    ):
        first_target = target_files.split(",")[0].strip()
        try:
            with open(first_target, "r") as tf:
                lines = tf.readlines()
                snippet = "".join(lines[:80])
                target_snippet_block = f"\n[INCUMBENT TARGET CODE SNIPPET: {first_target}]\n```python\n{snippet}\n```\n"
        except Exception:
            pass

    _handover_block = """[HANDOVER REFLECTION]
In 1-2 brief sentences, state any blocker or ambiguity encountered during execution."""

    raw_rules = _load_agent_rules(agent)
    agent_rules_block = f"\n[OPERATIONAL INVARIANTS & ABORT MANDATES]\n{raw_rules}\n" if raw_rules else ""

    _target_files_line = (
        f"- Edit Target(s): {target_files}"
        if target_files
        else f"- Edit Target(s): {reference_file} (same as reference)"
    )
    local_thinking_suppression = ""
    # Invariant: Rely on OpenCode's native reasoning extraction and lean context;
    # prompt-level thinking suppression clashes with base model weights.

    if feedback_prompt:
        prompt = feedback_prompt
    elif agent == "atlas":
        prompt = f"""[STORY DELEGATION TARGET: STORY {story_num}]
- Title: {title}
- Sprint Reference: {reference_file}
- Edit Target(s): {target_files or reference_file}
- Mode: {mode.upper()}

{local_thinking_suppression}{agent_rules_block}
{mandate_block}

{details}

{_handover_block}
{note_block}"""
    else:
        prompt = f"""{ambient_grounding_block}{tier1_block}[TIER 2: BOUNDED STORY TARGET SPECIFICATION]
- Sprint Plan Reference: {reference_file}
- Story: {story_num} ({title})
{_target_files_line}
- Delegation Mode: {mode.upper()}

{local_thinking_suppression}{agent_rules_block}
{mandate_block}

[FUNCTIONAL REQUIREMENTS & 4-ANCHOR SPECIFICATION]
{details}
{target_snippet_block}
{_handover_block}
{note_block}"""

    # =========================================================================
    # [BKM-049 INVARIANT / ANTI-REGRESSION MANDATE]: ZERO INTERNAL RETRIES.
    # delegate.py is strictly a single-shot execution harness.
    # Retries are smart outer-loop operations driven by AGY diagnostics, never
    # blind script-level loops. Zero failover ladders or retry loops permitted.
    # Model routing, fallbacks, and agent defaults are delegated 100% to OpenAgent
    # declarative config (oh-my-openagent.json).
    # =========================================================================

    # [Sprint 76 Action 2] Hard Context Ceiling Gate for Local Silicon (M5 Air 32k with TurboQuant Headroom)
    if local_only:
        est_tokens = len(prompt) // 4
        if est_tokens > 28000:
            log_step(
                story_num,
                "LOCAL_CONTEXT_OVERFLOW",
                f"ABORT: Prompt length ({est_tokens} est. tokens) exceeds sovereign local ceiling of 28,000 tokens. Decompose prompt first.",
            )
            return

    log_step(
        story_num,
        "DISPATCH_SINGLE_SHOT",
        f"Dispatching single-shot prompt to session {session_id} for agent '{agent}' (BKM-049 Pure Single-Shot)",
    )
    _ORACLE_ESCALATION_TRIGGERED = False
    _WATCHDOG_ABORT_TRIGGERED = False
    start_time = time.time()
    model_str = agent
    msg_dict = {"agent": agent, "parts": [{"type": "text", "text": prompt}]}
    if agent in agent_model_bindings:
        msg_dict["model"] = {
            "providerID": agent_model_bindings[agent]["providerID"],
            "modelID": agent_model_bindings[agent]["modelID"],
        }
        model_str = f"{agent_model_bindings[agent]['providerID']}/{agent_model_bindings[agent]['modelID']}"
    msg_payload = json.dumps(msg_dict).encode("utf-8")

    post_result = None
    post_exception = None

    def _do_post():
        nonlocal post_result, post_exception
        try:
            msg_req = urllib.request.Request(
                f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/{session_id}/message",
                data=msg_payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(msg_req, timeout=1800) as resp:
                post_result = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            post_exception = exc

    worker = threading.Thread(target=_do_post, daemon=True)
    worker.start()

    # Heartbeat loop while worker thread is active
    hb_tick = 0
    last_inspected_state = ""
    last_child_state = ""
    child_activity_metrics: dict[str, tuple[int, int, int, int]] = {}
    active_child_ids: list[str] = []
    last_activity_time = time.time()
    last_activity_metric = None
    while worker.is_alive():
        worker.join(timeout=3.0)
        if worker.is_alive():
            hb_tick += 1
            elapsed = int(time.time() - start_time)

            # [FEAT-656 / BKM-080 / SPR-118 B.4] Epoch- and agent-gated clean-kill if a fresh oracle_request.json appeared
            oracle_file = os.path.expanduser("~/Dev_Lab/.jit_cache/oracle_request.json")
            if _should_trigger_oracle_file_fallback(oracle_file, start_time, agent, max_age_s=120.0):
                _sig_oracle_handler(signal.SIGUSR1, None)

            # [FEAT-512 / BKM-047] Smart Heartbeat Polling & Live Telemetry Inspector
            try:
                poll_req = urllib.request.Request(
                    f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/{session_id}/message"
                )
                with urllib.request.urlopen(poll_req, timeout=2.0) as poll_resp:
                    msgs = json.loads(poll_resp.read().decode("utf-8"))
                    if msgs:
                        current_metric = _compute_session_activity_metric(msgs)
                        if current_metric != last_activity_metric:
                            last_activity_metric = current_metric
                            last_activity_time = time.time()

                        last_msg = msgs[-1]
                        parts = last_msg.get("parts", [])
                        for p in reversed(parts):
                            ptype = p.get("type")
                            if ptype == "tool":
                                tname = p.get("tool")
                                tstate = p.get("state", {})
                                status = tstate.get("status", "unknown")
                                tinput = tstate.get("input", {})
                                state_summary = f"tool:{tname} status:{status}"
                                if tname == "task":
                                    cat = tinput.get("category", "")
                                    state_summary += f" category:{cat}"
                                elif tname in ("ask_oracle", "clara_dna_ask_oracle", "clara-dna_ask_oracle"):
                                    # [Story 100.19 / Story 117.27 / BKM-080] Oracle Escalation Intercept: Kill with feedback
                                    _ORACLE_ESCALATION_TRIGGERED = True
                                    o_input = tinput if isinstance(tinput, dict) else {}
                                    o_question = o_input.get("question", str(tinput))
                                    o_hypo = o_input.get("current_hypothesis", "")
                                    o_code = o_input.get("code_inspected", "")

                                    log_step(
                                        story_num,
                                        "ORACLE_CONSULTATION_REQUESTED",
                                        f"Atlas escalated to Tier 1 Oracle (AGY) [Feedback Round {feedback_round}/3]: {o_question}",
                                        severity="CRITICAL",
                                    )
                                    print("\n" + "=" * 80, flush=True)
                                    print(
                                        f"🔮 [ORACLE CONSULTATION — ATLAS ESCALATION ON STORY {story_num} (Feedback Round {feedback_round}/3)]",
                                        flush=True,
                                    )
                                    print("=" * 80, flush=True)
                                    print(f"QUESTION: {o_question}", flush=True)
                                    if o_hypo:
                                        print(f"HYPOTHESIS: {o_hypo}", flush=True)
                                    if o_code:
                                        print(f"CODE INSPECTED: {o_code}", flush=True)
                                    print("\nTo resume with Oracle guidance, simply run:", flush=True)
                                    print(
                                        '  python3 HomeLabAI/src/tests/delegate.py --feedback "<guidance>"',
                                        flush=True,
                                    )
                                    print("=" * 80 + "\n", flush=True)

                                    try:
                                        cache_dir = os.path.expanduser("~/Dev_Lab/.jit_cache")
                                        paused_data = {
                                            "session_id": session_id,
                                            "story_num": str(story_num),
                                            "title": title,
                                            "reference_file": reference_file,
                                            "target_files": target_files,
                                            "details": details,
                                            "verification": verification,
                                            "sprint_num": sprint_num,
                                            "target_dir": target_dir,
                                            "mode": mode,
                                            "agent": agent,
                                            "local_only": local_only,
                                            "cloud_only": cloud_only,
                                            "profile": profile,
                                            "feedback_round": int(feedback_round),
                                            "question": o_question,
                                            "hypothesis": o_hypo,
                                            "code_inspected": o_code,
                                        }
                                        _save_paused_session(paused_data, cache_dir=cache_dir)
                                    except Exception:
                                        pass

                                    _cleanup_active_session()
                                    sys.exit(3)
                                elif tname == "question":
                                    # [FEAT-515 / Task 69.6.1] Interactive Popup Breakout
                                    q_input = tinput
                                    q_text = ""
                                    q_options = []
                                    if isinstance(q_input, dict):
                                        questions = q_input.get("questions", [])
                                        if isinstance(questions, list) and len(questions) > 0:
                                            q_text = questions[0].get("question", "")
                                            q_options = questions[0].get("options", [])
                                        else:
                                            q_text = q_input.get("question", str(q_input))
                                            q_options = q_input.get("options", [])
                                    else:
                                        q_text = str(q_input)

                                    log_step(
                                        story_num,
                                        "INTERACTIVE_POPUP_DETECTED",
                                        "OpenCode emitted interactive question. Session paused.",
                                        severity="CRITICAL",
                                    )
                                    print("\n" + "=" * 80, flush=True)
                                    print(
                                        f"[INTERACTIVE POPUP — SESSION {session_id}]",
                                        flush=True,
                                    )
                                    print("=" * 80, flush=True)
                                    print(f"QUESTION: {q_text}", flush=True)
                                    if q_options:
                                        print("\nOPTIONS:", flush=True)
                                        for i, opt in enumerate(q_options, 1):
                                            print(f"  [{i}] {opt}", flush=True)
                                    print("\nTo resume, run:", flush=True)
                                    print(
                                        f"  python3 delegate.py --resume {session_id} --answer '<your choice>'",
                                        flush=True,
                                    )
                                    print("=" * 80 + "\n", flush=True)

                                    try:
                                        breadcrumb_path = os.path.expanduser(
                                            "~/Dev_Lab/HomeLabAI/logs/paused_session.txt"
                                        )
                                        os.makedirs(
                                            os.path.dirname(breadcrumb_path),
                                            exist_ok=True,
                                        )
                                        with open(breadcrumb_path, "w") as bf:
                                            bf.write(
                                                f"session_id={session_id}\nstory={story_num}\ntitle={title}\nquestion={q_text}\n"
                                            )
                                    except Exception:
                                        pass

                                    _ACTIVE_SESSION_ID = None
                                    _unregister_active_session()
                                    sys.exit(2)

                                if state_summary != last_inspected_state:
                                    last_inspected_state = state_summary
                                    last_activity_time = time.time()
                                    log_step(
                                        story_num,
                                        "LIVE_SWARM_STATE",
                                        f"State transition: [{state_summary}]",
                                    )
                                break
            except Exception:
                pass

            # [Story 117.26 / BKM-049 / BKM-060] Inspect child subagent sessions for REAL progress
            try:
                child_progressed, last_child_state, active_child_ids, child_transition = _inspect_child_sessions(
                    OPENCODE_REST_PORT,
                    session_id,
                    child_activity_metrics,
                    last_child_state,
                )
                if child_transition:
                    log_step(story_num, "LIVE_SWARM_STATE", child_transition)
                if child_progressed:
                    last_activity_time = time.time()
            except Exception:
                pass

            # [BKM-060] Dead-Air Inactivity Watchdog (300s stall detector for local silicon, 180s for cloud)
            dead_air_threshold = 300.0 if local_only else 180.0
            dead_air_seconds = time.time() - last_activity_time
            if dead_air_seconds > dead_air_threshold:
                silicon_active = False
                if local_only:
                    # Check KENDER (RTX 4090)
                    try:
                        k_req = urllib.request.Request(f"http://{KENDER_HOST}:11434/api/ps")
                        with urllib.request.urlopen(k_req, timeout=1.5) as k_resp:
                            k_data = json.loads(k_resp.read().decode("utf-8"))
                            models = k_data.get("models", [])
                            if models and dead_air_seconds < 600.0:
                                silicon_active = True
                    except Exception:
                        pass

                    # Check Node Brain M5 Air (port 8002 / 8000)
                    try:
                        # Line 2199: subprocess is imported at module top level
                        ss_res = subprocess.run(
                            ["ss", "-t", "-H", "(", "dport", "=", ":8002", "or", "dport", "=", ":8000", ")"],
                            capture_output=True, text=True, timeout=1.0
                        )
                        if "ESTAB" in ss_res.stdout and dead_air_seconds < 600.0:
                            silicon_active = True
                    except Exception:
                        pass

                if not silicon_active:
                    _WATCHDOG_ABORT_TRIGGERED = True
                    log_step(
                        story_num,
                        "DEAD_AIR_TIMEOUT",
                        f"Execution stalled: zero token or message progress for {int(dead_air_seconds)}s (total elapsed {elapsed}s). Aborting session {session_id} (children={active_child_ids}).",
                        severity="CRITICAL",
                    )
                    _abort_session_tree(OPENCODE_REST_PORT, session_id, active_child_ids)
                    post_exception = TimeoutError(
                        f"Dead-air inactivity watchdog triggered after {int(dead_air_seconds)}s without progress"
                    )
                    break

            if post_exception is not None:
                break

            log_step(
                story_num,
                "HEARTBEAT",
                f"OpenAgent execution in progress... ({elapsed}s elapsed). Step log: /tmp/delegate_story_{story_num}.log",
            )

    duration = time.time() - start_time
    tier_str = "[SWARM:LOCAL]" if local_only else ("[SWARM:CLOUD]" if cloud_only else "[SWARM:HYBRID]")

    # [SPR-118 Phase 2 / B.3] Watchdog abort guard MUST win over any partial HTTP 200 post_result
    # returned by OpenCode while tearing down the aborted session tree.
    if _WATCHDOG_ABORT_TRIGGERED:
        abort_reason = str(post_exception or f"Dead-air inactivity watchdog aborted session {session_id}")
        tokens_abort = (
            post_result.get("info", {}).get("tokens", {})
            if isinstance(post_result, dict) and isinstance(post_result.get("info"), dict)
            else {}
        )
        log_step(
            story_num,
            "DEAD_AIR_ABORT_EXIT",
            f"Watchdog abort confirmed after {duration:.1f}s; skipping verification and exiting non-zero ({abort_reason})",
            severity="CRITICAL",
        )
        _log_delegation_ledger(
            sprint_num, story_num, title, mode, tier_str, target_files or reference_file,
            session_id, duration, tokens_abort, "DEAD_AIR_TIMEOUT", 1, verification, False, abort_reason[:200], model_str,
        )
        _cleanup_active_session()
        sys.exit(1)

    if post_result is not None:
        api_err = None
        info = post_result.get("info", {}) if isinstance(post_result, dict) else {}
        runtime_provider = info.get("providerID") or agent
        runtime_model = info.get("modelID") or "openagent"
        model_obj = {"providerID": runtime_provider, "modelID": runtime_model}
        model_str = f"{runtime_provider}/{runtime_model}"

        # [BKM-049 / BKM-061] Strict Hardware / Cloud Delegation Verification Gate
        if cloud_only:
            if runtime_provider in ("my-windows-4090", "my-m5-mlx"):
                err_msg = f"Delegation violation: mode '{mode}' assigned to cloud but executed on local silicon '{runtime_provider}' ({runtime_model})!"
                log_step(story_num, "CLOUD_DELEGATION_VIOLATION", err_msg, severity="CRITICAL")
                _log_delegation_ledger(
                    sprint_num, story_num, title, mode, tier_str, target_files or reference_file,
                    session_id, duration, {}, "DELEGATION_VIOLATION", 1, verification, False, err_msg[:200], model_str
                )
                _cleanup_active_session()
                sys.exit(1)
            else:
                log_step(story_num, "CLOUD_DELEGATION_CONFIRMED", f"Cloud execution verified on {model_str}")
        elif local_only:
            if runtime_provider not in ("my-windows-4090", "my-m5-mlx"):
                err_msg = f"Delegation violation: mode 'local' assigned to sovereign silicon but executed on cloud provider '{runtime_provider}' ({runtime_model})!"
                log_step(story_num, "LOCAL_DELEGATION_VIOLATION", err_msg, severity="CRITICAL")
                _log_delegation_ledger(
                    sprint_num, story_num, title, mode, tier_str, target_files or reference_file,
                    session_id, duration, {}, "DELEGATION_VIOLATION", 1, verification, False, err_msg[:200], model_str
                )
                _cleanup_active_session()
                sys.exit(1)
            else:
                log_step(story_num, "LOCAL_DELEGATION_CONFIRMED", f"Local execution verified on sovereign silicon {model_str}")

        if isinstance(post_result, dict):
            if "error" in post_result.get("info", {}):
                api_err = post_result["info"]["error"]
            elif post_result.get("name") in ("APIError", "UnknownError") or "error" in post_result:
                api_err = post_result.get("data") or post_result.get("error")

        finish = post_result.get("info", {}).get("finish", "unknown") if isinstance(post_result, dict) else "unknown"
        tokens = post_result.get("info", {}).get("tokens", {}) if isinstance(post_result, dict) else {}

        log_step(
            story_num,
            "COMPLETE",
            f"Story {story_num} dispatch ({mode.upper()}) complete in {duration:.1f}s via {model_str}. finish={finish} tokens={tokens}",
        )
        log_step(
            story_num,
            "WEB_UI_LINK",
            f"Direct Web UI Link: http://192.168.1.240:{OPENCODE_WEB_PORT}/#/session/{session_id} | http://192.168.1.238:{OPENCODE_WEB_PORT}/#/session/{session_id}",
        )

        parts = post_result.get("parts", []) if isinstance(post_result, dict) else []
        text_parts = [p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text"]
        full_text = "\n\n".join(t.strip() for t in text_parts if t.strip())

        if api_err and not full_text:
            # [Story 117.27 / BKM-080 / SPR-118 B.4] Suppress false API_ERROR ledger rows caused by clean ask_oracle aborts
            if _is_oracle_escalation_abort(api_err, dispatch_start_time=start_time):
                if not _ORACLE_ESCALATION_TRIGGERED:
                    _sig_oracle_handler(signal.SIGUSR1, None)
                sys.exit(3)
            err_msg = api_err.get("data", {}).get("message") if isinstance(api_err, dict) else str(api_err)
            log_step(story_num, "API_ERROR_DETECTED", f"Provider API Error: {err_msg}", severity="CRITICAL")
            _log_delegation_ledger(
                sprint_num, story_num, title, mode, tier_str, target_files or reference_file,
                session_id, duration, tokens, "API_ERROR", 1, verification, False, str(err_msg)[:200], model_str
            )
            _cleanup_active_session()
            sys.exit(1)

        raw_tp = None
        timing = {}
        if isinstance(post_result, dict):
            timing = post_result.get("info", {}).get("timing") or post_result.get("info", {}).get("time") or {}
            gen_s = timing.get("generation") or timing.get("eval_duration") or timing.get("eval_time")
            if gen_s and float(gen_s) > 0 and isinstance(tokens, dict) and tokens.get("output", 0) > 0:
                raw_tp = round(float(tokens["output"]) / float(gen_s), 2)

        # [Story 116.27B] Single-turn pure generation fallback for raw_tp (Metric 1 Standard: never divide by macro multi-turn session duration)
        if raw_tp is None and isinstance(timing, dict):
            t_created = timing.get("created")
            t_completed = timing.get("completed")
            has_tools = any(isinstance(p, dict) and p.get("type") == "tool" for p in parts)
            if t_created and t_completed and float(t_completed) > float(t_created) and not has_tools and isinstance(tokens, dict):
                turn_s = (float(t_completed) - float(t_created)) / 1000.0
                out_tok = int((tokens.get("output", 0) or 0) + (tokens.get("reasoning", 0) or 0))
                if 1.0 <= turn_s <= 60.0 and out_tok > 5:
                    raw_tp = round(out_tok / turn_s, 2)

        record_swarm_telemetry(
            story_num, sprint_num, title, model_obj, duration, tokens, len(full_text), start_time=start_time, raw_tp=raw_tp
        )

        reflection_text = ""
        live_gate_status = "UNSPECIFIED"
        live_gate_details = ""
        if full_text:
            print("\n" + "═" * 80, flush=True)
            print(f"📢 [OPENAGENT EXECUTION REPORT & HANDOVER REFLECTION — STORY {story_num}]", flush=True)
            print("═" * 80, flush=True)
            print(full_text, flush=True)
            print("═" * 80 + "\n", flush=True)

            refl_match = re.search(
                r"(?:\[HANDOVER REFLECTION\]|\*\*Handover Reflection:\*\*)\s*(.+?)(?:\n\n\[|\Z)",
                full_text,
                re.DOTALL | re.IGNORECASE,
            )
            if refl_match:
                reflection_text = refl_match.group(1).strip()
            elif "[HANDOVER REFLECTION]" in full_text:
                reflection_text = full_text.split("[HANDOVER REFLECTION]")[-1].strip()

            # [FEAT-654 Airtight Live Gate Parsing]
            lg_match = re.search(r"\[LIVE_GATE_PENDING:\s*(.+?)\]", full_text, re.IGNORECASE)
            if lg_match:
                live_gate_status = "PENDING"
                live_gate_details = lg_match.group(1).strip()
                print(
                    f"\n╔════════════════════════════════════════════════════════════════════════════╗\n"
                    f"║ ⚠️  [FEAT-654 LIVE GATE PENDING] Layer 1 (AGY) Live Certification Required ║\n"
                    f"╠════════════════════════════════════════════════════════════════════════════╣\n"
                    f"║ Sandbox mocks passed. Live integration must be certified by AGY:           ║\n"
                    f"║ Target: {live_gate_details[:66]:<66} ║\n"
                    f"║ Mandate: Hot-reload daemon (:8765) & test live silicon before Git merge!  ║\n"
                    f"╚════════════════════════════════════════════════════════════════════════════╝\n",
                    flush=True,
                )
            elif "[LIVE_GATE: PASSED]" in full_text.upper():
                live_gate_status = "PASSED"

            blocker_text = _detect_active_blocker(full_text)
            if blocker_text:
                log_step(story_num, "BLOCKER_DETECTED", f"Subagent emitted blocker report: {blocker_text}", severity="CRITICAL")
                _log_delegation_ledger(
                    sprint_num, story_num, title, mode, tier_str, target_files or reference_file,
                    session_id, duration, tokens, "BLOCKER_HALT", 1, verification, False, blocker_text[:200], model_str,
                    reflection=reflection_text,
                    live_gate_status=live_gate_status,
                    live_gate_details=live_gate_details,
                )
                _cleanup_active_session()
                sys.exit(1)

        if verification and verification != "Post-dispatch AGY Validation":
            log_step(story_num, "VERIFICATION_START", f"Executing single-shot verification: {verification}")
            try:
                exec_cwd = _resolve_verification_cwd(verification, target_dir)
                v_res = subprocess.run(
                    verification,
                    shell=True,
                    cwd=exec_cwd,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                if v_res.returncode == 0:
                    log_step(story_num, "VERIFICATION_PASSED", f"Verification passed: {verification}")
                    _log_delegation_ledger(
                        sprint_num, story_num, title, mode, tier_str, target_files or reference_file,
                        session_id, duration, tokens, "SUCCESS", 1, verification, True, "", model_str,
                        reflection=reflection_text,
                        live_gate_status=live_gate_status,
                        live_gate_details=live_gate_details,
                    )
                    _trigger_ambient_hook_telemetry(story_num, title, duration, "SUCCESS")
                    _ACTIVE_SESSION_ID = None
                    _unregister_active_session()
                    return
                else:
                    v_output = (v_res.stdout + "\n" + v_res.stderr).strip()
                    log_step(
                        story_num,
                        "VERIFICATION_FAILED",
                        f"Verification failed (code {v_res.returncode}): {v_output[:300]}",
                        severity="CRITICAL",
                    )
                    print(
                        f"❌ [STORY {story_num}] Verification FAILED (code {v_res.returncode}):\n{v_output[:500]}",
                        flush=True,
                    )
                    _log_delegation_ledger(
                        sprint_num, story_num, title, mode, tier_str, target_files or reference_file,
                        session_id, duration, tokens, "VERIFICATION_FAILED", 1, verification, False, v_output[:200], model_str,
                        reflection=reflection_text,
                        live_gate_status=live_gate_status,
                        live_gate_details=live_gate_details,
                    )
                    _trigger_ambient_hook_telemetry(story_num, title, duration, "VERIFICATION_FAILED")
                    _cleanup_active_session()
                    sys.exit(1)
            except subprocess.TimeoutExpired:
                log_step(
                    story_num,
                    "VERIFICATION_TIMEOUT",
                    f"Verification timed out after 120s: {verification}",
                    severity="CRITICAL",
                )
                _log_delegation_ledger(
                    sprint_num, story_num, title, mode, tier_str, target_files or reference_file,
                    session_id, duration, tokens, "VERIFICATION_TIMEOUT", 1, verification, False, "Verification timed out after 120s", model_str,
                    reflection=reflection_text,
                    live_gate_status=live_gate_status,
                    live_gate_details=live_gate_details,
                )
                _trigger_ambient_hook_telemetry(story_num, title, duration, "VERIFICATION_TIMEOUT")
                _cleanup_active_session()
                sys.exit(1)

        _log_delegation_ledger(
            sprint_num, story_num, title, mode, tier_str, target_files or reference_file,
            session_id, duration, tokens, "COMPLETED_UNVERIFIED", 1, verification, None, "", model_str,
            reflection=reflection_text,
            live_gate_status=live_gate_status,
            live_gate_details=live_gate_details,
        )
        _trigger_ambient_hook_telemetry(story_num, title, duration, "COMPLETED_UNVERIFIED")
        _ACTIVE_SESSION_ID = None
        _unregister_active_session()
        return

    if post_exception is not None:
        e = post_exception
        err_ctx = _format_error_context(e)
        log_step(
            story_num,
            "FAILED",
            f"Dispatch failed after {duration:.1f}s: {e}\n{err_ctx}",
            severity="CRITICAL",
        )
        _log_delegation_ledger(
            sprint_num, story_num, title, mode, tier_str, target_files or reference_file,
            session_id, duration, {}, "DISPATCH_FAILED", 1, verification, False, str(e)[:200], model_str,
            live_gate_status=live_gate_status,
            live_gate_details=live_gate_details,
        )
        _cleanup_active_session()
        sys.exit(1)



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="OpenAgent Swarm Story Delegator")
    parser.add_argument(
        "--retrospective",
        action="store_true",
        help="Synthesize DELEGATION_RETROSPECTIVE.md from /tmp/delegate_story_*.log + REST session metrics, then exit",
    )
    parser.add_argument(
        "--ledger",
        "--show-ledger",
        dest="show_ledger",
        action="store_true",
        help="Display the structured delegation execution ledger table, then exit",
    )
    parser.add_argument(
        "--log-agy",
        dest="log_agy",
        action="store_true",
        help="Log an authoritative AGY Primary conductor story execution into delegation_ledger.jsonl and exit",
    )
    parser.add_argument(
        "--tokens",
        type=int,
        default=0,
        help="Token count for --log-agy",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="Duration in seconds for --log-agy",
    )
    _retro_mode = "--retrospective" in sys.argv
    _ledger_mode = any(arg in sys.argv for arg in ("--ledger", "--show-ledger"))
    _resume_mode = "--resume" in sys.argv
    _feedback_mode = any(arg in sys.argv for arg in ("--feedback", "--answer"))
    _log_agy_mode = "--log-agy" in sys.argv
    _need_story_args = not (_retro_mode or _ledger_mode or _resume_mode or _feedback_mode or _log_agy_mode)
    parser.add_argument(
        "--sprint", required=_need_story_args, type=int, help="Sprint number"
    )
    parser.add_argument(
        "--story",
        required=_need_story_args,
        type=str,
        help="Story number (e.g. 709, 709B)",
    )
    parser.add_argument("--title", required=_need_story_args, help="Story title")
    parser.add_argument(
        "--reference",
        required=_need_story_args,
        help="Sprint plan / context reference document (read-only context for Atlas)",
    )
    parser.add_argument(
        "--sprint-doc",
        default=None,
        help="Path to Master Sprint Plan (e.g. Portfolio_Dev/SPRINT_PLAN_SPR_65_0.md) to automatically inject Tier-1 Executive Summary",
    )
    parser.add_argument(
        "--target",
        default=None,
        help="Actual file(s) Atlas is permitted to edit (omit to default to --reference). Separate multiple paths with commas.",
    )
    parser.add_argument(
        "--details", required=_need_story_args, help="Detailed requirements"
    )
    parser.add_argument(
        "--mode",
        choices=["local", "cloud", "oracle"],
        default="local",
        help="Delegation mode: local (Atlas on sovereign silicon), cloud (Sisyphus on Cloud swarm), or oracle (Cloud Oracle review)",
    )
    parser.add_argument(
        "--local",
        "--local-only",
        dest="force_local",
        action="store_true",
        help="Shorthand for --mode local",
    )
    parser.add_argument(
        "--cloud",
        "--cloud-only",
        dest="force_cloud",
        action="store_true",
        help="Shorthand for --mode cloud",
    )
    parser.add_argument(
        "--oracle",
        dest="force_oracle",
        action="store_true",
        help="Shorthand for --mode oracle",
    )
    parser.add_argument(
        "--verification",
        default="Post-dispatch AGY Validation",
        help="Verification command line (optional)",
    )
    parser.add_argument("--dir", default=None, help="Target working directory")
    # Note: --retries and --agent flags removed per BKM-049/BKM-071 (Story 117.27);
    # dispatches are strictly single-shot feedback rounds and mode strictly binds entrypoint agent:
    # local -> atlas, cloud -> sisyphus, oracle -> oracle.
    parser.add_argument(
        "--session-id",
        default=None,
        help="Existing REST session ID to attach to for context reuse across multi-step iterations",
    )
    parser.add_argument(
        "--resume",
        default=None,
        metavar="SESSION_ID",
        help="Resume a paused interactive session (exit code 2 or 3) by sending feedback/guidance",
    )
    parser.add_argument(
        "--feedback",
        default=None,
        help="[FEAT-656] Provide Oracle directive to resume the paused session and monitor to completion",
    )
    parser.add_argument(
        "--answer",
        default=None,
        help="Answer/directive for paused interactive or oracle session",
    )
    parser.add_argument(
        "--profile",
        default="auto",
        choices=["auto", "builder", "editorial", "research"],
        help="Context profile for contract-driven dynamic pointers (LAB-113): builder, editorial, or research",
    )
    args = parser.parse_args()
    try:
        args.mode, local_only, cloud_only = resolve_dispatch_mode(
            args.mode,
            force_oracle=args.force_oracle,
            force_cloud=args.force_cloud,
            force_local=args.force_local,
        )
    except ValueError as mode_err:
        parser.error(str(mode_err))

    if args.show_ledger:
        show_delegation_ledger(limit=30)
        sys.exit(0)

    if args.log_agy:
        # Ensure HomeLabAI/src is importable regardless of CWD / PYTHONPATH
        _homelab_src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if _homelab_src not in sys.path:
            sys.path.insert(0, _homelab_src)

        spr = args.sprint if args.sprint is not None else 102
        sty = args.story or f"{spr}.0"
        title = args.title or "AGY Primary Conductor Execution"
        tok_count = args.tokens or 0
        dur_s = args.duration or 60.0
        tier_label = "[AGY:TAKEOVER]" if "TAKEOVER" in title.upper() else "[AGY:PRIMARY]"
        session_tag = "AGY-PRIMARY"
        model_label = "gemini-pro / antigravity"
        tok_in = int(tok_count * 0.7)
        tok_out = tok_count - tok_in
        tok_cache = 0

        if tok_count <= 0:
            try:
                from infra.backfill_agy_telemetry import mine_recent_agy_tokens

                mined = mine_recent_agy_tokens(story_id=sty)
                if mined.get("total", 0) > 0:
                    tok_count = int(mined["total"])
                    tok_in = int(mined["input"])
                    tok_out = int(mined["output"])
                    tok_cache = int(mined.get("cache_read", 0))
                    model_label = mined.get("model") or model_label
                    session_tag = "AGY-TRACE"
            except Exception as me:
                print(f"⚠️ Auto-mining transcript tokens skipped: {me}")

        tok_dict = {
            "conductor": tok_count,
            "l3": 0,
            "total": tok_count,
            "input": tok_in,
            "output": tok_out,
            "cache": {"read": tok_cache},
        }
        _log_delegation_ledger(
            sprint_num=spr,
            story_num=sty,
            title=title,
            mode="agy",
            tier=tier_label,
            target_scope="CONDUCTOR",
            session_id=session_tag,
            duration_s=dur_s,
            tokens=tok_dict,
            status="SUCCESS",
            attempts=1,
            verification_passed=True,
            model_name=model_label,
            live_gate_status="VERIFIED",
        )
        print(
            f"✅ Logged {tier_label} story {sty} ({title}) to delegation_ledger.jsonl "
            f"({tok_count:,} tokens [src={session_tag}], {dur_s}s)"
        )
        try:
            from infra.sprint_telemetry import export_web_telemetry

            export_web_telemetry()
            print("📡 Web telemetry exported to delegation_runs.json")
        except Exception as te:
            print(f"⚠️ Web telemetry export skipped: {te}")
        sys.exit(0)

    # [FEAT-656 / BKM-080] Oracle & Interactive Session Resume Handler
    feedback_text = args.feedback or args.answer
    if feedback_text or args.resume:
        # Clean up consumed oracle request file so it does not re-trigger kill
        old_oracle_req = os.path.expanduser("~/Dev_Lab/.jit_cache/oracle_request.json")
        if os.path.exists(old_oracle_req):
            try:
                os.remove(old_oracle_req)
            except Exception:
                pass

        paused_data = _load_paused_session_for_resume(resume_sid=args.resume)

        resume_sid = args.resume or paused_data.get("session_id")
        if not resume_sid:
            print(
                "[!] Error: No active or paused session found. Specify --resume <SESSION_ID>.",
                file=sys.stderr,
            )
            sys.exit(1)

        if not feedback_text:
            print(
                "[!] Error: Resuming requires feedback or answer. Pass --feedback '<guidance>' or --answer '<choice>'.",
                file=sys.stderr,
            )
            sys.exit(1)

        # [SPR-118 Phase 2 / B.5] Explicit CLI flags override cached paused_data; session-matched paused_data fills gaps
        cli_mode_explicit = any(f in sys.argv for f in ("--mode", "--local", "--cloud", "--oracle"))
        merged = _merge_resume_params(
            paused_data,
            {
                "story_num": args.story,
                "title": args.title,
                "reference_file": args.reference,
                "details": args.details,
                "verification": args.verification,
                "sprint_num": args.sprint,
                "target_dir": args.dir if "--dir" in sys.argv else None,
                "target_files": args.target,
                "mode": args.mode if cli_mode_explicit else None,
                "profile": args.profile if "--profile" in sys.argv else None,
            },
        )
        resolved_mode = merged.get("mode") or args.mode
        resolved_local_only = (resolved_mode == "local") if cli_mode_explicit else merged.get("local_only", resolved_mode == "local")
        resolved_cloud_only = (resolved_mode in ("cloud", "oracle")) if cli_mode_explicit else merged.get("cloud_only", resolved_mode in ("cloud", "oracle"))
        resolved_agent = None if (cli_mode_explicit and resolved_mode != paused_data.get("mode")) else paused_data.get("agent")
        if resolved_agent is None and resolved_mode == "local":
            resolved_agent = "atlas"

        if resolved_mode == "local":
            resume_tail = "Resume execution under AGENTS_L2.md. Inspect any remaining diff points, stage the surgical blueprint via jit_stage, and dispatch Layer 3 (Sisyphus-Junior) via task()."
        else:
            resume_tail = "Apply the directive cleanly and verify all targets before finishing."

        oracle_prompt = (
            f"🔮 [TIER 1 STRATEGIC ORACLE DIRECTIVE]\n"
            f"{feedback_text}\n\n"
            f"{resume_tail}"
        )

        next_round = int(paused_data.get("feedback_round", 1)) + 1
        print("\n" + "=" * 80, flush=True)
        print(f"🔮 [RESUMING SESSION {resume_sid} WITH ORACLE DIRECTIVE — Feedback Round {next_round}/3]", flush=True)
        print("=" * 80, flush=True)
        print(f"DIRECTIVE: {feedback_text}", flush=True)
        print("=" * 80 + "\n", flush=True)

        delegate(
            story_num=merged.get("story_num") or "RESUME",
            title=merged.get("title") or "Resumed Story Execution",
            reference_file=merged.get("reference_file") or "",
            details=merged.get("details") or "",
            verification=merged.get("verification"),
            sprint_num=merged.get("sprint_num") if merged.get("sprint_num") is not None else 100,
            target_dir=merged.get("target_dir") or args.dir,
            agent=resolved_agent,
            mode=resolved_mode,
            target_files=merged.get("target_files"),
            session_id=resume_sid,
            local_only=resolved_local_only,
            cloud_only=resolved_cloud_only,
            profile=merged.get("profile") or args.profile,
            feedback_prompt=oracle_prompt,
            feedback_round=next_round,
        )
        sys.exit(0)

    if args.retrospective:
        _src_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if _src_dir not in sys.path:
            sys.path.insert(0, _src_dir)
        from infra.delegate_retrospective import run_retrospective

        run_retrospective()
        sys.exit(0)

    delegate(
        args.story,
        args.title,
        args.reference,
        args.details,
        args.verification,
        sprint_num=args.sprint,
        target_dir=args.dir,
        agent=None,
        mode=args.mode,
        target_files=args.target,
        session_id=args.session_id,
        sprint_doc=args.sprint_doc,
        local_only=local_only,
        cloud_only=cloud_only,
        profile=args.profile,
    )


def delegate_story(story_num: str | int, resume_session: str | None = None) -> dict:
    """[FEAT-648] Thin wrapper for Story 98.3 session resumption testing.
    
    Args:
        story_num: Story identifier (e.g., "98.2")
        resume_session: Optional session ID to resume
        
    Returns:
        Dict with keys: 'method' (POST/GET), 'url', 'json' (if POST)
    """
    from v5.cognition.context_prewarmer import get_warm_session, register_warm_session
    
    # Try to get warm session for this story
    warm_session = get_warm_session(str(story_num))
    
    if resume_session:
        # Explicit resume requested - use provided session
        session_id = resume_session
        method = "POST"
        url = f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/{session_id}/message"
        json_data = {
            "agent": "sisyphus-junior",
            "parts": [{"type": "text", "text": f"Resume story {story_num}"}]
        }
    elif warm_session:
        # Warm session found - reuse it
        session_id = warm_session
        method = "POST"
        url = f"http://127.0.0.1:{OPENCODE_REST_PORT}/session/{session_id}/message"
        json_data = {
            "agent": "sisyphus-junior",
            "parts": [{"type": "text", "text": f"Continue story {story_num}"}]
        }
    else:
        # No warm session - create new one (fallback for test)
        session_id = f"sess-test-{int(time.time())}"
        method = "POST"
        url = f"http://127.0.0.1:{OPENCODE_REST_PORT}/session"
        json_data = {
            "directory": "/tmp",
            "title": f"Test session for story {story_num}",
            "agent": "sisyphus-junior"
        }
        # Register as warm session for future use
        register_warm_session(session_id, str(story_num), "sisyphus-junior")
    
    return {
        "method": method,
        "url": url,
        "json": json_data if method == "POST" else None,
        "session_id": session_id
    }
