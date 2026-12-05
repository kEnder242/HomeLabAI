#!/usr/bin/env python3
# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""[Story 116.4] Unit tests for lab_dirty_state drift evaluation and passive-only handling."""

import json
import os
import sys
from unittest import mock

import pytest

# Ensure src is importable when PYTHONPATH is not set externally
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SRC = os.path.join(_REPO_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from infra.lab_dirty_state import (  # noqa: E402
    LEVEL_DEEP_RESET,
    LEVEL_NONE,
    LEVEL_SOFT_RELOAD,
    classify_changed_files,
    evaluate_commit_drift,
)
from infra.probe_round_table_accountability import verify_live_gate  # noqa: E402


# --- classify_changed_files: passive docs -> LEVEL_NONE & passive_only=True ---

def test_classify_passive_docs_level_none():
    level, _, _ = classify_changed_files("HomeLabAI", ["README.md"])
    assert level == LEVEL_NONE


def test_evaluate_passive_docs_passive_only_true():
    with mock.patch(
        "infra.lab_dirty_state._get_changed_files_between",
        return_value=["README.md", "docs/architecture.md"],
    ):
        result = evaluate_commit_drift("/tmp/HomeLabAI", "abc1234", "def5678")
    assert result["stale"] is True
    assert result["passive_only"] is True
    assert result["required_action"] == "NONE"


# --- active python code -> SOFT_RELOAD/DEEP_RESET & passive_only=False ---

def test_classify_active_python_soft_reload():
    level, _, _ = classify_changed_files("HomeLabAI", ["src/logic/cognitive_hub.py"])
    assert level == LEVEL_SOFT_RELOAD


def test_classify_deep_core_python_deep_reset():
    level, _, _ = classify_changed_files("HomeLabAI", ["src/infra/something.py"])
    assert level == LEVEL_DEEP_RESET


def test_evaluate_active_python_passive_only_false():
    with mock.patch(
        "infra.lab_dirty_state._get_changed_files_between",
        return_value=["src/logic/cognitive_hub.py"],
    ):
        result = evaluate_commit_drift("/tmp/HomeLabAI", "abc1234", "def5678")
    assert result["passive_only"] is False
    assert result["required_action"] == "SOFT_RELOAD"


# --- active config/*.json -> DEEP_RESET & passive_only=False ---

def test_classify_config_infrastructure_json_deep_reset():
    level, _, _ = classify_changed_files("HomeLabAI", ["config/infrastructure.json"])
    assert level == LEVEL_DEEP_RESET


def test_classify_config_thresholds_json_soft_reload():
    level, _, _ = classify_changed_files("HomeLabAI", ["config/lab_accountability_thresholds.json"])
    assert level == LEVEL_SOFT_RELOAD


def test_classify_config_infrastructure_vs_thresholds():
    """BL-116.5: infrastructure.json stays DEEP_RESET; *_thresholds.json is SOFT_RELOAD."""
    level, _, _ = classify_changed_files("HomeLabAI", ["config/watchdog_thresholds.json"])
    assert level == LEVEL_SOFT_RELOAD
    level, _, _ = classify_changed_files("HomeLabAI", ["config/infrastructure.json"])
    assert level == LEVEL_DEEP_RESET


def test_evaluate_config_json_passive_only_false():
    with mock.patch(
        "infra.lab_dirty_state._get_changed_files_between",
        return_value=["config/infrastructure.json"],
    ):
        result = evaluate_commit_drift("/tmp/HomeLabAI", "abc1234", "def5678")
    assert result["passive_only"] is False
    assert result["required_action"] == "DEEP_RESET"


# --- git diff error -> fail-closed passive_only=False ---

def test_git_diff_error_fails_closed():
    with mock.patch(
        "infra.lab_dirty_state._get_changed_files_between",
        return_value=None,
    ):
        result = evaluate_commit_drift("/tmp/HomeLabAI", "abc1234", "def5678")
    assert result["stale"] is True
    assert result["passive_only"] is False
    assert result["active_files"] == ["<git-diff-error>"]
    assert result["required_action"] == "DEEP_RESET"


# --- prefix-match SHA -> stale=False ---

def test_prefix_match_same_stale_false():
    result = evaluate_commit_drift("/tmp/repo", "abc1234", "abc1234")
    assert result["stale"] is False


def test_prefix_match_boot_prefix_of_head():
    result = evaluate_commit_drift("/tmp/repo", "abc1234", "abc1234def")
    assert result["stale"] is False


def test_prefix_match_head_prefix_of_boot():
    result = evaluate_commit_drift("/tmp/repo", "abc1234def", "abc1234")
    assert result["stale"] is False


# --- verify_live_gate passive-only -> (True, None) and active -> (False, msg) ---

def _mock_verify_live_gate_deps(drift):
    """Patch subprocess.run and urllib for verify_live_gate; return context managers."""
    run_p = mock.patch("subprocess.run")
    url_p = mock.patch("urllib.request.urlopen")
    drift_p = mock.patch("infra.lab_dirty_state.evaluate_commit_drift")
    m_run = run_p.start()
    m_url = url_p.start()
    m_drift = drift_p.start()
    m_run.return_value = mock.Mock(returncode=0, stdout="abc1234\n")
    m_url.return_value.__enter__.return_value = mock.Mock(
        status=200,
        read=mock.Mock(return_value=json.dumps({"boot_commit": "def5678"}).encode()),
    )
    m_drift.return_value = drift
    return run_p, url_p, drift_p


def test_verify_live_gate_passive_only_allows():
    run_p, url_p, drift_p = _mock_verify_live_gate_deps(
        {"stale": True, "passive_only": True, "active_files": [], "required_action": "NONE"}
    )
    try:
        ok, msg = verify_live_gate("http://localhost:8765")
    finally:
        drift_p.stop()
        url_p.stop()
        run_p.stop()
    assert ok is True
    assert msg is None


def test_verify_live_gate_active_drift_rejects():
    run_p, url_p, drift_p = _mock_verify_live_gate_deps(
        {
            "stale": True,
            "passive_only": False,
            "active_files": ["src/logic/foo.py", "src/infra/bar.py"],
            "required_action": "DEEP_RESET",
        }
    )
    try:
        ok, msg = verify_live_gate("http://localhost:8765")
    finally:
        drift_p.stop()
        url_p.stop()
        run_p.stop()
    assert ok is False
    assert "STALE BYTECODE" in msg
