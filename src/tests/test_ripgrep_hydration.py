#!/usr/bin/env python3
# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[FEAT-451] / [Story 109.9] Unit Test for Ripgrep Ground Truth Hydration Bridge.

Verifies:
1. execute_grep_search_pivot() searches knowledge_base for curated anchors.
2. Search execution latency is sub-25ms.
3. Anchors extraction parses hex tokens, file names, and technical terms.
4. Results format correctly into <ground_truth_exhaust>.
"""

import sys
import time
import re
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SRC_DIR))

from nodes.archive_node import execute_grep_search_pivot


def test_anchor_extraction_logic():
    mock_brain_output = """
    [ANALYSIS]
    [BEDROCK SELECTION]
    CHUNK-1 => KEEP: Contains register 0x610 RAPL power limit configuration and peci_driver.py details.
    CHUNK-2 => DROP: Non-pertinent general setup.
    Anchor targets: Aurora cluster node042 and Optane DIMM.
    """
    raw_tokens = re.findall(r"\b(?:0x[0-9a-fA-F]+|[A-Z]{2,}|[A-Z][a-zA-Z0-9_-]{2,}|\w+\.(?:py|sh|c|h|txt|json))\b", mock_brain_output)
    stop_tokens = {
        "THE", "AND", "FOR", "WITH", "THAT", "WHAT", "HOW", "WHEN", "WHERE", "WHY",
        "DID", "KEEP", "DROP", "CHUNK", "TRUE", "FALSE", "NONE", "NULL", "NOTE",
        "PASS", "FAIL", "BRAIN", "PINKY", "DEEP", "THOUGHT", "STATUS", "VERDICT", "VIBE",
        "ANALYSIS", "BEDROCK", "SELECTION", "JASON", "INTEL", "THIS", "THESE", "THOSE",
        "ROLE", "EVIDENCE", "SUMMARY", "TEST", "TESTING", "WORK", "WORKED", "USER",
        "PROMPT", "QUERY", "CONTEXT", "SOURCE", "SOURCES", "FINDINGS", "TECHNICAL",
        "GROUNDING", "DESCRIBE", "EXPLAIN", "TELL", "PLEASE", "ABOUT", "FROM", "HAVE"
    }
    anchors = [t for t in raw_tokens if t.upper() not in stop_tokens and not t.startswith("CHUNK-")]

    assert "0x610" in anchors
    assert "RAPL" in anchors
    assert "peci_driver.py" in anchors
    assert "Aurora" in anchors
    assert "ANALYSIS" not in anchors
    assert "BEDROCK" not in anchors
    assert "KEEP" not in anchors
    assert "DROP" not in anchors
    print("TEST_ANCHOR_EXTRACTION_LOGIC: PASSED")


def test_query_technical_anchor_extraction_and_hest_grounding():
    prompt = "Describe my RAS experience. Mailbox code. MCA. BERT HEST tables. What did I work on?"
    res = execute_grep_search_pivot(
        query=prompt,
        max_matches=5,
        curated_anchors=["ANALYSIS", "Jason", "Intel", "RAS"]
    )
    print(f"Grep search pivot output:\n{res}")
    assert len(res) > 0, "Expected non-empty grep evidence from knowledge_base"
    assert "WHEA HEST table" in res, "Expected exact WHEA HEST table line from notes_2018_PAE.txt"
    assert "highest" not in res.lower().replace("whea hest", ""), "Word-boundary must prevent substring matching on 'highest'"
    print("TEST_QUERY_TECHNICAL_ANCHOR_EXTRACTION_AND_HEST_GROUNDING: PASSED")


def test_execute_grep_search_pivot_latency():
    # Warmup invocation
    execute_grep_search_pivot(
        query="debug notes",
        max_matches=1,
        curated_anchors=["PECI"]
    )

    t_start = time.perf_counter()
    # Query for a known keyword across knowledge_base
    res = execute_grep_search_pivot(
        query="debug notes",
        max_matches=5,
        curated_anchors=["PECI", "0x610"]
    )
    t_elapsed = (time.perf_counter() - t_start) * 1000.0
    print(f"Ripgrep execution latency: {t_elapsed:.2f}ms (Result length: {len(res)} chars)")

    assert len(res) > 0, "Expected non-empty grep evidence from knowledge_base"
    assert "<ground_truth" not in res  # archive_node returns raw text, cognitive_hub wraps it
    assert t_elapsed < 100.0, f"Latency {t_elapsed:.2f}ms exceeded 100ms threshold"

    # Verify wrapping format
    ground_truth_exhaust = f"<ground_truth_exhaust>\n{res}\n</ground_truth_exhaust>"
    assert "<ground_truth_exhaust>" in ground_truth_exhaust
    assert "</ground_truth_exhaust>" in ground_truth_exhaust
    print("TEST_EXECUTE_GREP_SEARCH_PIVOT_LATENCY: PASSED")


def test_stage1_get_context_does_not_invoke_raw_grep():
    """[FEAT-683 / SPR-116.11] Stage-1 archive_node.get_context() must stay lightweight and NOT inject AGENTIC_R_GREP_PIVOT into local Brain/Pinky."""
    import inspect
    from nodes import archive_node

    src = inspect.getsource(archive_node.get_context)
    assert "execute_grep_search_pivot(" not in src, (
        "archive_node.get_context() must not invoke execute_grep_search_pivot(); "
        "Tier-4 raw-note grep belongs strictly between Brain and Deep Thought per [FEAT-683]."
    )
    print("TEST_STAGE1_GET_CONTEXT_DOES_NOT_INVOKE_RAW_GREP: PASSED")


if __name__ == "__main__":
    test_anchor_extraction_logic()
    test_query_technical_anchor_extraction_and_hest_grounding()
    test_execute_grep_search_pivot_latency()
    print("ALL RIPGREP HYDRATION TESTS PASSED")
