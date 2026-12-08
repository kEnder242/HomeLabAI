#!/usr/bin/env python3
# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for Fallback AGY telemetry harvesting, deduplication, and export."""

import json
import os
import sys
import time
from pathlib import Path

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from infra import backfill_agy_telemetry as backfill  # noqa: E402
from infra import sprint_telemetry  # noqa: E402


def test_extract_primary_agy_tier_rejects_swarm_review_mentions():
    assert backfill._extract_primary_agy_tier("`[AGY:PRIMARY]`") == "[AGY:PRIMARY]"
    assert backfill._extract_primary_agy_tier("`[AGY:TAKEOVER]` (Escalated after timeout)") == "[AGY:TAKEOVER]"
    assert backfill._extract_primary_agy_tier("`[SWARM:CLOUD]` (reviewed by `[AGY:PRIMARY]`)") is None
    assert backfill._extract_primary_agy_tier("`[SWARM:LOCAL]` (validated by AGY)") is None
    assert backfill._extract_primary_agy_tier("[ORACLE]") is None


def test_scan_sprint_docs_isolated_blocks_and_multi_format(tmp_path: Path):
    doc = tmp_path / "SPRINT_PLAN_SPR_118_0.md"
    doc.write_text(
        "\n".join([
            "# Sprint 118",
            "### Story 118.1: Cloud Surgery Story",
            "* **Assigned Owner:** `[SWARM:CLOUD]` (reviewed by `[AGY:PRIMARY]`)",
            "",
            "### Story 118.2: Primary Architecture Story",
            "* **Owner:** `[AGY:PRIMARY]`",
            "",
            "### Story 118.3: Escalated Takeover Story",
            "* **Owner**: `[AGY:TAKEOVER]` (escalated after timeout)",
            "",
            "### Story 118.4: Execution Mode Story",
            "**Execution Mode:** `[AGY:PRIMARY]` Direct Fix",
            "",
            "- [x] **Story 118.5: Checklist Story** | **Owner:** `[AGY:PRIMARY]`",
            "",
            "### 🧬 Story 118.6: Worker Format Story",
            "- **Worker**: `[AGY:PRIMARY]`",
        ]),
        encoding="utf-8",
    )

    stories = backfill.scan_sprint_docs_for_agy_stories(
        sprint_doc_pattern=str(tmp_path / "SPRINT_PLAN_SPR_*.md"),
        min_sprint=103,
    )
    by_id = {s["story"]: s for s in stories}
    assert "118.1" not in by_id
    assert by_id["118.2"]["tier"] == "[AGY:PRIMARY]"
    assert by_id["118.3"]["tier"] == "[AGY:TAKEOVER]"
    assert by_id["118.4"]["tier"] == "[AGY:PRIMARY]"
    assert by_id["118.5"]["tier"] == "[AGY:PRIMARY]"
    assert by_id["118.6"]["tier"] == "[AGY:PRIMARY]"


def test_chronological_transcript_mining_with_idle_gap_reset(tmp_path: Path):
    tp = tmp_path / "transcript.jsonl"
    rows = [
        {"created_at": "2026-12-06T10:00:00Z", "content": "Starting Story 118.2 work", "input_tokens": 20000, "output_tokens": 3000, "cache_read_tokens": 50000, "model": "gemini-4-neon-high"},
        {"created_at": "2026-12-06T10:02:00Z", "content": "Running pytest", "input_tokens": 15000, "output_tokens": 2000, "cache_read_tokens": 70000},
        # >30m idle gap must reset active_story so unrelated chat doesn't leak onto 118.2
        {"created_at": "2026-12-06T11:30:00Z", "content": "Unrelated chat", "input_tokens": 90000, "output_tokens": 5000, "cache_read_tokens": 100000},
        {"created_at": "2026-12-06T11:31:00Z", "content": "Now on Story 118.3", "input_tokens": 40000, "output_tokens": 4000, "cache_read_tokens": 80000},
        "corrupt non-json line that must not crash parser",
    ]
    with open(tp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write((json.dumps(r) if isinstance(r, dict) else r) + "\n")

    story_stats, sprint_stats = backfill.parse_transcripts_for_tokens(
        transcript_pattern=str(tmp_path / "*.jsonl")
    )
    assert story_stats["118.2"]["total"] == 40000  # 20k+3k + 15k+2k; excludes 11:30 chat!
    assert story_stats["118.2"]["cache_read"] == 120000
    assert story_stats["118.3"]["total"] == 44000
    assert sprint_stats["118"]["total"] >= 84000


def test_idempotent_backfill_and_append_only_superseding_export(tmp_path: Path, monkeypatch):
    ledger = tmp_path / "delegation_ledger.jsonl"
    out_json = tmp_path / "delegation_runs.json"
    doc = tmp_path / "SPRINT_PLAN_SPR_118_0.md"
    tp = tmp_path / "transcript.jsonl"

    # Seed ledger with one historical SPR-102 AGY run AND one SPR-118 tok=0 --log-agy row
    seed_rows = [
        {
            "timestamp": "2026-10-13T23:16:55",
            "sprint": 102,
            "story": "102.0",
            "title": "Baseline AGY",
            "mode": "agy",
            "tier": "[AGY:PRIMARY]",
            "session_id": "AGY-BACKFILL",
            "duration_s": 90.0,
            "tokens": {"conductor": 200000, "l3": 0, "total": 200000, "input": 144000, "output": 56000, "cache": {"read": 90000}},
            "status": "SUCCESS",
        },
        {
            "timestamp": "2026-12-06T10:15:00",
            "sprint": 118,
            "story": "118.2",
            "title": "Zero-token logged AGY story",
            "mode": "agy",
            "tier": "[AGY:PRIMARY]",
            "session_id": "AGY-PRIMARY",
            "duration_s": 60.0,
            "tokens": {"conductor": 0, "l3": 0, "total": 0, "input": 0, "output": 0, "cache": {"read": 0}},
            "status": "SUCCESS",
        },
    ]
    with open(ledger, "w", encoding="utf-8") as f:
        for r in seed_rows:
            f.write(json.dumps(r) + "\n")

    doc.write_text(
        "### Story 118.2: Primary Architecture\n* **Owner:** `[AGY:PRIMARY]`\n\n"
        "### Story 118.3: Missing Unlogged AGY Story\n* **Owner:** `[AGY:TAKEOVER]`\n",
        encoding="utf-8",
    )
    tp.write_text(
        json.dumps({"created_at": "2026-12-06T10:10:00Z", "content": "Story 118.2", "input_tokens": 50000, "output_tokens": 10000, "cache_read_tokens": 100000}) + "\n"
        + json.dumps({"created_at": "2026-12-06T10:20:00Z", "content": "Story 118.3", "input_tokens": 70000, "output_tokens": 15000, "cache_read_tokens": 120000}) + "\n",
        encoding="utf-8",
    )

    # First run: enriches 118.2 (tok=0) and backfills missing 118.3; leaves 102.0 untouched
    n1 = backfill.run_backfill(
        dry_run=False,
        min_sprint=103,
        ledger_paths=[str(ledger)],
        sprint_doc_pattern=str(tmp_path / "SPRINT_PLAN_SPR_*.md"),
        transcript_pattern=str(tmp_path / "transcript.jsonl"),
        export_web=False,
    )
    assert n1 == 2

    # Second run MUST be a strict 0-write no-op (idempotency invariant)
    n2 = backfill.run_backfill(
        dry_run=False,
        min_sprint=103,
        ledger_paths=[str(ledger)],
        sprint_doc_pattern=str(tmp_path / "SPRINT_PLAN_SPR_*.md"),
        transcript_pattern=str(tmp_path / "transcript.jsonl"),
        export_web=False,
    )
    assert n2 == 0

    # Verify ledger is strictly append-only (original 2 rows preserved + 2 appended = 4 lines)
    lines = [ln for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 4

    # Verify export_web_telemetry supersedes the tok=0 118.2 row cleanly (emits 3 unique runs)
    monkeypatch.setattr(sprint_telemetry, "LEDGER_PATH", str(ledger))
    payload = sprint_telemetry.export_web_telemetry(output_path=str(out_json))
    runs_by_story = {r["story"]: r for r in payload["runs"]}
    assert len(payload["runs"]) == 3
    assert runs_by_story["102.0"]["tokens"]["total"] == 200000
    assert runs_by_story["118.2"]["tokens"]["total"] == 60000
    assert runs_by_story["118.3"]["tokens"]["total"] == 85000
    assert runs_by_story["118.3"]["tier"] == "[AGY:TAKEOVER]"


def test_mine_recent_agy_tokens_for_delegate_log_agy(tmp_path: Path):
    tp = tmp_path / "recent_transcript.jsonl"
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    tp.write_text(
        json.dumps({"created_at": now_iso, "content": "Executing Story 118.9", "input_tokens": 31000, "output_tokens": 4500, "cache_read_tokens": 90000, "model": "gemini-4-neon-high"}) + "\n",
        encoding="utf-8",
    )

    mined = backfill.mine_recent_agy_tokens(
        story_id="118.9",
        transcript_pattern=str(tmp_path / "*.jsonl"),
    )
    assert mined["total"] == 35500
    assert mined["input"] == 31000
    assert mined["output"] == 4500
    assert mined["cache_read"] == 90000
    assert mined["model"] == "gemini-4-neon-high"
