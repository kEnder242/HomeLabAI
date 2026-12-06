# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[STORY 117.1 / STORY 117.7] Two-axis triage schema & prompt parity (7 pure-positive domains).

Asserts that `DOMAIN_AXIS_DESCRIPTIONS` in `triage_engine.py` is the single source
of truth for the 7 canonical domain descriptions across `triage_engine._TRIAGE_SCHEMA`,
`TriageEngine._build_triage_mode_context()`, `CognitiveHub.step_triage()`, and
`lab_node.LAB_SYSTEM_PROMPT`, with zero concrete named examples, zero legacy enum
aliases (`exp_tlm`/`exp_bkm`/`exp_for`/`dna`/`forensics`/`unknown`) in LLM choices,
and zero prompt micro-steering (`distance < 0.50`).
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

from logic.cognitive_hub import CognitiveHub
from logic.triage_engine import (
    DOMAIN_AXIS_DESCRIPTIONS,
    TriageEngine,
    build_domain_axis_block,
)

LAB_NODE_PATH = Path(__file__).resolve().parent.parent / "nodes" / "lab_node.py"

EXPECTED_DOMAIN_KEYS: frozenset[str] = frozenset(
    {
        "social",
        "unclear",
        "dream_stream",
        "work_history",
        "lab_internal",
        "feedback",
        "standard",
    }
)

RETIRED_ENUM_ALIASES: frozenset[str] = frozenset(
    {
        "exp_tlm",
        "exp_bkm",
        "exp_for",
        "dna",
        "forensics",
        "acme_lab_history",
        "lab_history",
        "unknown",
    }
)

FORBIDDEN_EXAMPLES: tuple[str, ...] = (
    "Kayak",
    "Montana",
    "PECI",
    "Clearwater",
    "Diamond Rapids",
)


def test_domain_axis_descriptions_contains_exactly_seven_keys() -> None:
    assert set(DOMAIN_AXIS_DESCRIPTIONS) == EXPECTED_DOMAIN_KEYS


def test_domain_axis_descriptions_contain_zero_named_examples() -> None:
    for description in DOMAIN_AXIS_DESCRIPTIONS.values():
        for example in FORBIDDEN_EXAMPLES:
            assert example not in description


def test_triage_schema_domain_enum_matches_seven_canonical_keys() -> None:
    from logic.triage_engine import _TRIAGE_SCHEMA

    domain_enum = set(
        _TRIAGE_SCHEMA["json_schema"]["schema"]["properties"]["domain"]["enum"]
    )
    assert domain_enum == EXPECTED_DOMAIN_KEYS
    assert domain_enum.isdisjoint(RETIRED_ENUM_ALIASES)


def test_triage_schema_has_target_domains_property() -> None:
    from logic.triage_engine import _TRIAGE_SCHEMA

    props = _TRIAGE_SCHEMA["json_schema"]["schema"]["properties"]
    assert "target_domains" in props
    assert props["target_domains"]["type"] == "array"
    assert props["target_domains"]["items"]["type"] == "string"


def test_build_triage_mode_context_shares_descriptions() -> None:
    context = TriageEngine._build_triage_mode_context()
    for key, description in DOMAIN_AXIS_DESCRIPTIONS.items():
        assert f"  * {key}: {description}" in context
    assert "exp_tlm" not in context


def test_lab_system_prompt_shares_descriptions() -> None:
    source = LAB_NODE_PATH.read_text(encoding="utf-8")
    assert "build_domain_axis_block" in source
    assert "build_domain_axis_block('     - ')" in source

    from nodes.lab_node import LAB_SYSTEM_PROMPT

    for key, description in DOMAIN_AXIS_DESCRIPTIONS.items():
        assert f"     - {key}: {description}" in LAB_SYSTEM_PROMPT


def test_step_triage_sources_are_parity_aligned_and_clean() -> None:
    source = inspect.getsource(CognitiveHub.step_triage)

    assert "build_domain_axis_block" in source
    assert "SUBJECT FOCUS" in source
    assert "VECTOR SIGNAL" in source
    assert '"UNCLEAR"' in source
    assert '"SOCRATIC"' in source
    assert "distance < 0.50" not in source

    required_block = source.split('"required": [', 1)[1].split("],", 1)[0]
    assert '"target_domains"' in required_block

    domain_block = source.split('"domain": {', 1)[1].split('"casual":', 1)[0]
    enum_tokens = set(re.findall(r'"([a-z_]+)"', domain_block.split('"enum":', 1)[1]))
    assert enum_tokens == EXPECTED_DOMAIN_KEYS
    assert enum_tokens.isdisjoint(RETIRED_ENUM_ALIASES)


def test_build_domain_axis_block_indent_variants() -> None:
    default_block = build_domain_axis_block()
    assert all(
        f"  * {key}: {description}" in default_block
        for key, description in DOMAIN_AXIS_DESCRIPTIONS.items()
    )
