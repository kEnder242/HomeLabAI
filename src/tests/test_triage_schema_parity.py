# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[STORY 117.1] Two-axis triage schema & prompt parity.

Asserts that `DOMAIN_AXIS_DESCRIPTIONS` in `triage_engine.py` is the single source
of truth for domain descriptions across `triage_engine._TRIAGE_SCHEMA`,
`TriageEngine._build_triage_mode_context()` and `lab_node.LAB_SYSTEM_PROMPT`,
and that `CognitiveHub.step_triage()` carries `[VECTOR_MATCH]` / `SUBJECT FOCUS`
grounding plus `UNCLEAR` / `SOCRATIC` vibes and `target_domains` in `required`.
"""

from __future__ import annotations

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
        "exp_tlm",
        "exp_bkm",
        "exp_for",
        "lab_internal",
        "feedback",
        "standard",
    }
)

FORBIDDEN_EXAMPLES: tuple[str, ...] = (
    "Kayak",
    "Montana",
    "PECI",
    "Clearwater",
    "Diamond Rapids",
)


def test_domain_axis_descriptions_contains_exactly_ten_keys() -> None:
    assert set(DOMAIN_AXIS_DESCRIPTIONS) == EXPECTED_DOMAIN_KEYS


def test_domain_axis_descriptions_contain_zero_named_examples() -> None:
    for description in DOMAIN_AXIS_DESCRIPTIONS.values():
        for example in FORBIDDEN_EXAMPLES:
            assert example not in description


def test_triage_schema_domain_enum_contains_all_axis_keys() -> None:
    from logic.triage_engine import _TRIAGE_SCHEMA

    domain_enum = _TRIAGE_SCHEMA["json_schema"]["schema"]["properties"]["domain"][
        "enum"
    ]
    assert EXPECTED_DOMAIN_KEYS <= set(domain_enum)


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


def test_lab_system_prompt_shares_descriptions() -> None:
    source = LAB_NODE_PATH.read_text(encoding="utf-8")
    assert "build_domain_axis_block" in source
    assert "build_domain_axis_block('     - ')" in source

    from nodes.lab_node import LAB_SYSTEM_PROMPT

    for key, description in DOMAIN_AXIS_DESCRIPTIONS.items():
        assert f"     - {key}: {description}" in LAB_SYSTEM_PROMPT


def test_step_triage_sources_are_parity_aligned() -> None:
    import inspect

    source = inspect.getsource(CognitiveHub.step_triage)

    assert "build_domain_axis_block" in source
    assert "SUBJECT FOCUS" in source
    assert "VECTOR SIGNAL" in source
    assert '"UNCLEAR"' in source
    assert '"SOCRATIC"' in source

    required_block = source.split('"required": [', 1)[1].split("],", 1)[0]
    assert '"target_domains"' in required_block

    domain_block = source.split('"domain": {', 1)[1].split(',"casual":', 1)[0]
    for key in EXPECTED_DOMAIN_KEYS:
        assert f'"{key}"' in domain_block


def test_build_domain_axis_block_indent_variants() -> None:
    default_block = build_domain_axis_block()
    assert all(
        f"  * {key}: {description}" in default_block
        for key, description in DOMAIN_AXIS_DESCRIPTIONS.items()
    )

    indented_block = build_domain_axis_block("    - ")
    assert all(
        f"    - {key}: {description}" in indented_block
        for key, description in DOMAIN_AXIS_DESCRIPTIONS.items()
    )
