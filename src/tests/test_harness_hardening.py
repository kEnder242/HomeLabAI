# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[Sprint 118 Ph5] Hermetic unit tests for Delegation Harness Hardening:
1. delegate._detect_active_blocker: catches top-level blockers, ignores retrospective quotes & reflections.
2. delegate._resolve_verification_cwd: honors --dir when verification uses absolute venv paths.
3. clara_dna_mcp_server.jit_stage / jit_research: canonical key normalization, append merge, overwrite warning.
4. clara_dna_mcp_server.safe_patch: explicit empty-string deletion support while guarding omitted new_pattern.
"""

import os
import sys
import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.dirname(TESTS_DIR)
for p in (TESTS_DIR, os.path.join(SRC_DIR, "mcp")):
    if p not in sys.path:
        sys.path.insert(0, p)

import delegate as delegate_mod
import clara_dna_mcp_server as mcp_mod


# ---------------------------------------------------------------------------
# 1. delegate._detect_active_blocker
# ---------------------------------------------------------------------------
def test_blocker_detects_real_top_level_reports():
    assert delegate_mod._detect_active_blocker("[BLOCKER REPORT: EMPTY_CONTRACT]\nDetails...") == "EMPTY_CONTRACT"
    assert delegate_mod._detect_active_blocker("Intro\n**Blocker Report:** Missing schema") == "Missing schema"
    assert delegate_mod._detect_active_blocker("- [BLOCKER REPORT: TOOL UNAVAILABLE]") == "TOOL UNAVAILABLE"


def test_blocker_ignores_reflection_and_inline_quotes():
    story_118_16_output = (
        "ORCHESTRATION COMPLETE — Story 118.16\n"
        "All 4 edits landed cleanly and node --check PASSED.\n\n"
        "**[HANDOVER REFLECTION]** No blockers: one worker dispatch aborted as "
        "`[BLOCKER REPORT: EMPTY_CONTRACT]` before patching, the pristine retry succeeded.\n"
    )
    assert delegate_mod._detect_active_blocker(story_118_16_output) is None

    inline_quote = "Verified that earlier `[BLOCKER REPORT: TOOL UNAVAILABLE]` was resolved.\n"
    assert delegate_mod._detect_active_blocker(inline_quote) is None


# ---------------------------------------------------------------------------
# 2. delegate._resolve_verification_cwd
# ---------------------------------------------------------------------------
def test_verification_cwd_honors_target_dir_with_absolute_venv(tmp_path):
    target = str(tmp_path)
    cmd = "/home/jallred/Dev_Lab/HomeLabAI/.venv/bin/python3 field_notes/dna_forge_build.py && node --check field_notes/js/dna_forge.js"
    assert delegate_mod._resolve_verification_cwd(cmd, target) == target


def test_verification_cwd_uses_monorepo_for_relative_subrepo_paths(tmp_path):
    target = str(tmp_path)
    cmd = "node --check Portfolio_Dev/field_notes/benchmarks.js"
    resolved = delegate_mod._resolve_verification_cwd(cmd, target)
    assert resolved == os.path.expanduser("~/Dev_Lab")


# ---------------------------------------------------------------------------
# 3. clara_dna_mcp_server.jit_stage & jit_research
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_jit_stage_canonicalizes_keys_and_appends(tmp_path, monkeypatch):
    cache_dir = str(tmp_path / ".jit_cache")
    notes_path = os.path.join(cache_dir, "clara_conductor_notes.json")
    legacy_path = str(tmp_path / "legacy_notes.json")
    monkeypatch.setattr(mcp_mod, "JIT_CACHE_DIR", cache_dir)
    monkeypatch.setattr(mcp_mod, "CONDUCTOR_NOTES_PATH", notes_path)
    monkeypatch.setattr(mcp_mod, "LEGACY_CONDUCTOR_NOTES_PATH", legacy_path)

    # Seed initial stub under repo-relative key (as delegate.py --target does)
    mcp_mod._save_conductor_notes({
        "field_notes/status.html": {
            "plan_content": "",
            "patch_blueprint": "",
            "ast_anchors": [],
            "diff_directives": ["Apply story 118.16 edits"],
            "staged_at": 100.0,
        }
    })

    # Stage Blueprint A using subrepo-prefixed path -> should reuse canonical 'field_notes/status.html'
    r1 = await mcp_mod.jit_stage(
        file_path="Portfolio_Dev/field_notes/status.html",
        plan_content="Blueprint A: rename KPI -> INFERENCE",
        patch_blueprint="OLD_A -> NEW_A",
        ast_anchors=["showInference"],
        diff_directives=["rename tab"],
    )
    assert r1["status"] == "staged"
    assert r1["file_path"] == "field_notes/status.html"
    assert "warning" not in r1
    assert list(mcp_mod._load_conductor_notes().keys()) == ["field_notes/status.html"]

    # Stage Blueprint B with append=True -> merges both blueprints
    r2 = await mcp_mod.jit_stage(
        file_path="Portfolio_Dev/field_notes/status.html",
        plan_content="Blueprint B: add blend timeline",
        patch_blueprint="OLD_B -> NEW_B",
        ast_anchors=["drawInferenceBlendTimeline"],
        diff_directives=["add canvas"],
        append=True,
    )
    assert r2["status"] == "staged"
    assert "warning" not in r2

    recalled = await mcp_mod.jit_research("field_notes/status.html")
    assert "OLD_A -> NEW_A" in recalled
    assert "OLD_B -> NEW_B" in recalled
    assert "showInference" in recalled
    assert "drawInferenceBlendTimeline" in recalled

    # Stage Blueprint C without append=True -> overwrites with explicit warning
    r3 = await mcp_mod.jit_stage(
        file_path="field_notes/status.html",
        plan_content="Blueprint C only",
        patch_blueprint="OLD_C -> NEW_C",
    )
    assert "warning" in r3
    assert "append=True" in r3["warning"]


# ---------------------------------------------------------------------------
# 4. clara_dna_mcp_server.safe_patch deletion semantics
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_safe_patch_empty_deletion_and_omission_guard(tmp_path):
    f = tmp_path / "sample.html"
    f.write_text("<div>keep</div>\n<button onclick='oldTab()'>LEGACY TAB</button>\n<div>end</div>\n")

    # Omitted new_pattern still fails safely
    res_omit = await mcp_mod.safe_patch(
        file_path=str(f),
        old_pattern="<button onclick='oldTab()'>LEGACY TAB</button>\n",
    )
    assert res_omit["success"] is False
    assert "missing required parameter" in res_omit["error"]

    # Too-short empty deletion is refused
    res_short = await mcp_mod.safe_patch(
        file_path=str(f),
        old_pattern="<div>",
        new_pattern="",
    )
    assert res_short["success"] is False
    assert "short pattern" in res_short["error"]

    # Explicit empty-string deletion of a unique block succeeds cleanly
    res_del = await mcp_mod.safe_patch(
        file_path=str(f),
        old_pattern="<button onclick='oldTab()'>LEGACY TAB</button>\n",
        new_pattern="",
    )
    assert res_del["success"] is True
    assert f.read_text() == "<div>keep</div>\n<div>end</div>\n"
