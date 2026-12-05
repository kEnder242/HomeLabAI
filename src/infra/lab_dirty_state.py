#!/usr/bin/env python3
# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[FEAT-537 / FEAT-149] Canonical Dirty-Lab Classifier & Commit-Drift Evaluator

Single source of truth for evaluating whether committed (or uncommitted) file
changes mark the Lab Attendant DIRTY, and at which escalation level.

This module consolidates the three previously-duplicated dirty-lab sources:
  - src/infra/git_reset_hook.py        (post-commit escalation engine)
  - src/v5/foyer/router.py             (live pending-reset gate)
  - src/tests/conftest.py              (LIVE IS GOD bytecode gate)

Exported:
    LEVEL_NONE        = 0   # no reset required
    LEVEL_SOFT_RELOAD = 1   # fast hot-reload (resident modules)
    LEVEL_DEEP_RESET  = 2   # core architecture bounce (process re-exec)
    PASSIVE_EXTS          # strictly .md .txt .log .html .css .svg .png .jpg .jpeg .lock
                          # NEVER .json or config/* -- those are ACTIVE.
    PASSIVE_PATTERNS      # directory/file path globs considered passive
    ACTION_NAMES          # level -> 'NONE' | 'SOFT_RELOAD' | 'DEEP_RESET'
    ACTION_LEVELS         # 'NONE' | 'SOFT_RELOAD' | 'DEEP_RESET' -> level
    classify_changed_files(repo_name, files) -> (required_level, reasons, attendant_changed)
    evaluate_commit_drift(repo_path, boot_commit, head_commit) -> {...}
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

# Canonical anchors per BKM-043 (Pillar 3): root-relative, resolved at import time.
INFRA_DIR: Final[Path] = Path(__file__).resolve().parent
SRC_ROOT: Final[Path] = INFRA_DIR.parent

# Action levels for monotonic escalation
LEVEL_NONE: Final[int] = 0
LEVEL_SOFT_RELOAD: Final[int] = 1
LEVEL_DEEP_RESET: Final[int] = 2

ACTION_NAMES: Final[dict[int, str]] = {
    LEVEL_NONE: "NONE",
    LEVEL_SOFT_RELOAD: "SOFT_RELOAD",
    LEVEL_DEEP_RESET: "DEEP_RESET",
}

ACTION_LEVELS: Final[dict[str, int]] = {v: k for k, v in ACTION_NAMES.items()}

# Passive extensions that NEVER trigger a reset.
# IMPORTANT: .json is explicitly EXCLUDED -- JSON configuration is ACTIVE.
PASSIVE_EXTS: Final[tuple[str, ...]] = (
    ".md",
    ".txt",
    ".log",
    ".html",
    ".css",
    ".svg",
    ".png",
    ".jpg",
    ".jpeg",
    ".lock",
)

# Passive path patterns that NEVER trigger a reset.
PASSIVE_PATTERNS: Final[tuple[str, ...]] = (
    "docs/",
    "field_notes/data/",
    "field_notes/cache/",
    ".locks/",
    ".gitignore",
    "pytest.ini",
)

# Attendant core files whose modification requires an immediate daemon restart.
ATTENDANT_CORE_FILES: Final[tuple[str, ...]] = (
    "src/lab_attendant.py",
    "src/attendant_liveliness.py",
)


def _is_passive(file_path: str) -> bool:
    """Return True if `file_path` is purely passive documentation/media/data/log."""
    if any(file_path.endswith(ext) for ext in PASSIVE_EXTS):
        return True
    if any(pat in file_path for pat in PASSIVE_PATTERNS):
        return True
    return False


def classify_changed_files(repo_name: str, files: list[str]) -> tuple[int, list[str], bool]:
    """
    Evaluate modified files and return (required_level, reasons, attendant_changed).

    Inverted Soft Logic: Any active code/config file triggers at least SOFT_RELOAD.
    DEEP_RESET: Foyer architecture, entrypoints, infrastructure, and configuration.

    Args:
        repo_name: basename of the git repo ("HomeLabAI" or "Portfolio_Dev").
        files: list of changed file paths (relative to repo root).

    Returns:
        (required_level, reasons, attendant_changed)
        - required_level: LEVEL_NONE | LEVEL_SOFT_RELOAD | LEVEL_DEEP_RESET
        - reasons: list of human-readable trigger strings
        - attendant_changed: True if any Attendant core file was modified
    """
    required_level = LEVEL_NONE
    reasons: list[str] = []
    attendant_changed = False

    for f in files:
        # Skip passive documentation/media/data/log files entirely.
        # NOTE: config/*.json is NOT passive (no .json in PASSIVE_EXTS) and
        # falls through to the active-code branch below, triggering DEEP_RESET.
        if _is_passive(f):
            continue

        # Threshold-only configs hot-reload on any repo; all other config/*.json
        # remain DEEP_RESET (see the HomeLabAI branch below).
        if f.startswith("config/") and f.endswith("_thresholds.json"):
            required_level = max(required_level, LEVEL_SOFT_RELOAD)
            reasons.append(f"{f} (Threshold Config Soft Reload)")
            continue

        if repo_name == "HomeLabAI":
            if f in ATTENDANT_CORE_FILES:
                attendant_changed = True
                reasons.append(f"{f} (Attendant Core)")

            # Deep Reset: core architecture, networking, infra, system config.
            # config/*.json is explicitly ACTIVE -> DEEP_RESET.
            if (
                f.startswith("src/v5/foyer/")
                or f == "src/acme_lab.py"
                or f.startswith("src/infra/")
                or f.startswith("config/")
            ):
                required_level = max(required_level, LEVEL_DEEP_RESET)
                reasons.append(f"{f} (Deep Core/Infra Architecture)")
            else:
                # Inverted Logic: all other active code/modules -> SOFT_RELOAD
                required_level = max(required_level, LEVEL_SOFT_RELOAD)
                reasons.append(f"{f} (Active Module)")

        elif repo_name == "Portfolio_Dev":
            # Portfolio_Dev active code changes
            if f.endswith((".py", ".sh", ".js")):
                required_level = max(required_level, LEVEL_SOFT_RELOAD)
                reasons.append(f"{f} (Portfolio Active Code)")

    return required_level, reasons, attendant_changed


def _get_changed_files_between(repo_path: str, base: str, target: str) -> list[str]:
    """Return file names changed between `base` and `target` commits."""
    try:
        res = subprocess.run(
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", f"{base}..{target}"],
            cwd=repo_path,
            capture_output=True,
            text=True,
            check=True,
        )
        return [f.strip() for f in res.stdout.splitlines() if f.strip()]
    except Exception:
        return None


def evaluate_commit_drift(
    repo_path: str, boot_commit: str | None, head_commit: str | None
) -> dict:
    """
    Evaluate whether the served boot commit drifted from local git HEAD.

    Args:
        repo_path: absolute path to the git repository.
        boot_commit: commit the live daemon booted from (may be None).
        head_commit: current local git HEAD commit (may be None).

    Returns:
        {
            'stale': bool,                # boot_commit != head_commit
            'passive_only': bool,         # only passive files changed
            'active_files': list[str],    # active files changed between commits
            'required_action': 'NONE' | 'SOFT_RELOAD' | 'DEEP_RESET',
        }
    """
    repo_name = Path(repo_path).name

    if not boot_commit or not head_commit:
        return {
            "stale": False,
            "passive_only": True,
            "active_files": [],
            "required_action": "NONE",
        }

    if (
        boot_commit == head_commit
        or head_commit.startswith(boot_commit)
        or boot_commit.startswith(head_commit)
    ):
        return {
            "stale": False,
            "passive_only": True,
            "active_files": [],
            "required_action": "NONE",
        }

    changed_files = _get_changed_files_between(repo_path, boot_commit, head_commit)

    if changed_files is None:
        return {
            "stale": True,
            "passive_only": False,
            "active_files": ["<git-diff-error>"],
            "required_action": "DEEP_RESET",
        }

    active_files: list[str] = []
    for f in changed_files:
        if not _is_passive(f):
            active_files.append(f)

    passive_only = len(active_files) == 0

    if passive_only:
        return {
            "stale": True,
            "passive_only": True,
            "active_files": [],
            "required_action": "NONE",
        }

    required_level, _, _ = classify_changed_files(repo_name, active_files)
    return {
        "stale": True,
        "passive_only": False,
        "active_files": active_files,
        "required_action": ACTION_NAMES.get(required_level, "NONE"),
    }
