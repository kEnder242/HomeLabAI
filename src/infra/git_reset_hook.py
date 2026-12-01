#!/usr/bin/env python3
# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[FEAT-537 / FEAT-149] Git-Anchored 10-Minute Rolling Reset & Escalation Engine

Executes on post-commit:
1. Evaluates committed files against the Risk Hierarchy.
2. If Attendant code modified -> Immediately restarts Attendant daemon.
3. If Deep or Resident files modified -> Updates pending_reset.json with monotonic escalation and resets 10-minute rolling timer.
4. If only passive docs/HTML modified -> Leaves existing pending action untouched (or NONE).
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

# [FEAT-537] Single-source dirty-lab classifier (see lab_dirty_state.py).
# src/ is prepended to sys.path so `infra.lab_dirty_state` resolves whether this
# module is executed as a script or imported as part of the package.
_SRC_ROOT = Path(__file__).resolve().parent.parent
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))
from infra.lab_dirty_state import (
    ACTION_LEVELS,
    ACTION_NAMES,
    LEVEL_DEEP_RESET,
    LEVEL_NONE,
    LEVEL_SOFT_RELOAD,
    classify_changed_files,
)

# Backwards-compatible aliases (numeric values are identical: SOFT=1, DEEP=2).
LEVEL_SOFT = LEVEL_SOFT_RELOAD
LEVEL_DEEP = LEVEL_DEEP_RESET

BASE_DIR = "/home/jallred/Dev_Lab"
PORTFOLIO_DIR = os.path.join(BASE_DIR, "Portfolio_Dev")
LAB_DIR = os.path.join(BASE_DIR, "HomeLabAI")
PENDING_RESET_PATH = os.path.join(PORTFOLIO_DIR, "field_notes/data/pending_reset.json")
STATUS_JSON_PATH = os.path.join(PORTFOLIO_DIR, "field_notes/data/status.json")

# Action Levels for Monotonic Escalation
#   LEVEL_NONE, LEVEL_SOFT, LEVEL_DEEP, ACTION_NAMES, ACTION_LEVELS
#   are imported above from lab_dirty_state.py (single source of truth).
#   LEVEL_SOFT and LEVEL_DEEP aliases retain their original numeric values
#   (1 and 2) for backwards compatibility within this module.

ROLLING_TIMER_SECONDS = 1800  # 30 minutes


def get_committed_files(repo_path: str) -> list:
    """Gets list of files modified in the latest commit."""
    try:
        res = subprocess.run(
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            check=True,
        )
        files = [f.strip() for f in res.stdout.splitlines() if f.strip()]
        return files
    except Exception:
        # Fallback to git show
        try:
            res = subprocess.run(
                ["git", "show", "--pretty=", "--name-only", "HEAD"],
                cwd=repo_path,
                capture_output=True,
                text=True,
                check=True,
            )
            return [f.strip() for f in res.stdout.splitlines() if f.strip()]
        except Exception:
            return []


def get_commit_hash(repo_path: str) -> str:
    """Gets 7-character short commit hash."""
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short=7", "HEAD"],
            cwd=repo_path,
            capture_output=True,
            text=True,
        )
        return res.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def evaluate_files(repo_name: str, files: list) -> tuple:
    """
    Evaluates modified files and returns (required_level, reasons, attendant_changed).

    Delegates to the canonical dirty-lab classifier in ``lab_dirty_state.py`` to
    avoid duplicating the passive/active classification logic.

    Inverted Soft Logic: Any active code/config file triggers at least SOFT_RELOAD.
    DEEP_RESET: Foyer architecture, entrypoints, infrastructure, and configuration.
    """
    return classify_changed_files(repo_name, files)


def load_pending_reset() -> dict:
    """Loads existing pending_reset.json or returns default empty state."""
    if os.path.exists(PENDING_RESET_PATH):
        try:
            with open(PENDING_RESET_PATH, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "pending_action": "NONE",
        "action_level": LEVEL_NONE,
        "timer_expiry_ts": 0,
        "triggered_at_ts": 0,
        "last_commit": "none",
        "reasons": [],
    }


def save_pending_reset(data: dict):
    """Atomically writes pending_reset.json."""
    os.makedirs(os.path.dirname(PENDING_RESET_PATH), exist_ok=True)
    temp_path = PENDING_RESET_PATH + ".tmp"
    with open(temp_path, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(temp_path, PENDING_RESET_PATH)


def main():
    repo_path = os.getcwd()
    repo_name = os.path.basename(repo_path)
    commit_hash = get_commit_hash(repo_path)
    files = get_committed_files(repo_path)

    if not files:
        sys.exit(0)

    req_level, reasons, _ = evaluate_files(repo_name, files)

    # Load existing state for monotonic escalation
    existing = load_pending_reset()
    existing_level = existing.get(
        "action_level",
        ACTION_LEVELS.get(existing.get("pending_action", "NONE"), LEVEL_NONE),
    )

    # Check if existing timer is still active
    now = time.time()
    existing_active = (
        existing.get("timer_expiry_ts", 0) > now and existing_level > LEVEL_NONE
    )

    if not existing_active:
        existing_level = LEVEL_NONE

    # Monotonic Escalation: Never lower level
    new_level = max(existing_level, req_level)

    if new_level > LEVEL_NONE:
        new_action = ACTION_NAMES[new_level]
        expiry_ts = int(now + ROLLING_TIMER_SECONDS)
        all_reasons = list(set(existing.get("reasons", []) + reasons))

        state_data = {
            "pending_action": new_action,
            "action_level": new_level,
            "timer_expiry_ts": expiry_ts,
            "triggered_at_ts": int(now),
            "last_commit": commit_hash,
            "repo": repo_name,
            "reasons": all_reasons,
        }
        save_pending_reset(state_data)

        minutes_left = (expiry_ts - now) / 60.0
        escalation_note = (
            " (ESCALATED)" if new_level > existing_level and existing_active else ""
        )
        print(f"🔒 [Git Hook] Lab marked DIRTY: Pending {new_action}{escalation_note}")
        print(
            f"⏱️ [Git Hook] 30-Minute Rolling Timer reset: Auto-executes at {time.strftime('%H:%M:%S', time.localtime(expiry_ts))} ({minutes_left:.1f}m quiet window)"
        )
        print(
            f"📋 [Git Hook] Reasons: {', '.join(reasons[:3]) if reasons else 'Commit updates'}"
        )
    else:
        # Passive commit: If no active timer, maintain NONE
        if not existing_active:
            state_data = {
                "pending_action": "NONE",
                "action_level": LEVEL_NONE,
                "timer_expiry_ts": 0,
                "triggered_at_ts": int(now),
                "last_commit": commit_hash,
                "repo": repo_name,
                "reasons": [],
            }
            save_pending_reset(state_data)
            print(
                f"⚡ [Git Hook] Passive commit ({commit_hash}) - No lab reset required."
            )
        else:
            # Top-up existing timer even on passive commit
            existing["timer_expiry_ts"] = int(now + ROLLING_TIMER_SECONDS)
            existing["last_commit"] = commit_hash
            save_pending_reset(existing)
            print(
                f"⏱️ [Git Hook] Timer topped up to 30m for active {existing['pending_action']} (Commit {commit_hash})."
            )


if __name__ == "__main__":
    main()
