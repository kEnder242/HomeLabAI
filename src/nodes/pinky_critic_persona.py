# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[FEAT-470] Pinky Critic Persona Satellite

Pure, stateless decoupled module implementing the Pinky Critic persona's
prompt construction, response parsing, chat delivery formatting, and
crosstalk telemetry emission.

BKM-015 Compliant: zero third-party dependencies beyond the Python standard
library.  SpeakerRegistry imported from triage_engine when available, with
a dynamic regex fallback otherwise.

Class 1 Design: all functions are side-effect free and testable in isolation.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

# ═══════════════════════════════════════════════════════════════════════════════
# 1. SpeakerRegistry Import (graceful fallback)
# ═══════════════════════════════════════════════════════════════════════════════

try:
    from logic.triage_engine import SpeakerRegistry
except ImportError:
    try:
        from src.logic.triage_engine import SpeakerRegistry
    except ImportError:
        SpeakerRegistry = None  # type: ignore[assignment,misc]


def _build_fallback_stripper() -> re.Pattern[str]:
    """Build a regex that strips bracketed and colon-delimited speaker prefixes."""
    return re.compile(
        r"^(?:\[(?:[^\]]+)\]|\b\w+\b:)\s*",
        flags=re.IGNORECASE,
    )


_FALLBACK_STRIPPER = _build_fallback_stripper()


def _strip_speaker_prefix(text: str) -> str:
    """Remove leading speaker prefix from *text*.

    Uses ``SpeakerRegistry.sanitize`` when available; otherwise falls back
    to a general-purpose regex that strips ``[Name]``, ``[ROLE: Name]``, and
    ``Name:`` style prefixes.
    """
    if SpeakerRegistry is not None:
        return SpeakerRegistry().sanitize(text)

    prev: str | None = None
    curr = text.strip()
    while prev != curr:
        prev = curr
        curr = _FALLBACK_STRIPPER.sub("", curr).strip()
    return curr


# ═══════════════════════════════════════════════════════════════════════════════
# 2. Banned robotic phrases
# ═══════════════════════════════════════════════════════════════════════════════

_BANNED_PHRASES: list[str] = [
    "A well-crafted response",
    "Here is a well-crafted response",
    "well-crafted response",
    "well crafted response",
    "well-crafted",
    "well crafted",
    "I hope this helps",
    "Let me know if you have any questions",
    "In conclusion",
    "As an AI",
    "Certainly!",
    "Of course!",
    "Great question!",
    "Absolutely!",
]

# [FEAT-035] Engine error prefixes and warmup stub marker for transport/upstream failure detection
ENGINE_ERROR_PREFIXES = ('Error: vLLM', 'Error: All candidate engines', 'Server disconnected')
WARMUP_STUB_MARKER = 'The local engine is warming its anchors right now.'


# ═══════════════════════════════════════════════════════════════════════════════
# 3. build_critic_prompt
# ═══════════════════════════════════════════════════════════════════════════════


def build_critic_prompt(
    user_query: str,
    technical_summary: str,
    *,
    persona_name: str = "Pinky",
    critique_dimensions: list[str] | None = None,
) -> str:
    """Build a structured JSON prompt for the Pinky Critic persona.

    Parameters
    ----------
    user_query:
        The original user query being critiqued.
    technical_summary:
        The agreed technical summary to weave into the delivery.
    persona_name:
        Override the persona label (default ``"Pinky"``).
    critique_dimensions:
        Optional list of critique axes (e.g. ``["accuracy", "tone"]``).

    Returns
    -------
    A JSON-formatted string that instructs the LLM to return a structured
    critique payload with ``score``, ``reasoning``, ``slop_found``, and
    ``retort`` (the ``banned_phrases`` list is also embedded).

    Raises
    ------
    ValueError
        When *user_query* or *technical_summary* is empty or whitespace-only.
    """
    if not user_query or not user_query.strip():
        raise ValueError("user_query must be non-empty")
    if not technical_summary or not technical_summary.strip():
        raise ValueError("technical_summary must be non-empty")

    dimensions = critique_dimensions or ["accuracy", "tone", "completeness"]

    payload: dict[str, Any] = {
        "persona": persona_name,
        "user_query": user_query.strip(),
        "technical_summary": technical_summary.strip(),
        "critique_dimensions": dimensions,
        "banned_phrases": _BANNED_PHRASES,
        "output_schema": {
            "reasoning": "string — grounded technical WHY of the score (internal audit telemetry only)",
            "score": "integer 1-5 — coherence score scalar (debug telemetry only)",
            "slop_found": "boolean — true if AI-slop boilerplate detected",
            "retort": "string — Pinky's final spoken verdict to Jason, confirming the technical reality and offering a natural conversational follow-up (or banter with Brain acknowledging technical findings with character rather than repeating verbatim)",
        },
    }
    return json.dumps(payload, indent=2)


# ═══════════════════════════════════════════════════════════════════════════════
# 4. parse_critic_payload & DnaProposal
# ═══════════════════════════════════════════════════════════════════════════════


@dataclass
class DnaProposal:
    """[FEAT-590] Structured candidate proposal for CLaRa-DNA update."""

    id: str
    domain: str
    title: str
    summary: str
    rationale: str = ""
    tags: list[str] = field(default_factory=list)
    status: str = "PROPOSED"


@dataclass
class CriticResult:
    """Structured result from :func:`parse_critic_payload`."""

    cartoon_retort: str
    critique_suggestions: list[str]
    score: int = 5
    reasoning: str = ""
    slop_found: bool = False
    dna_proposal: DnaProposal | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def retort(self) -> str:
        """Alias for :attr:`cartoon_retort` for backward compatibility."""
        return self.cartoon_retort


def parse_critic_payload(raw_response: str) -> CriticResult:
    """Parse the LLM's structured JSON response into a :class:`CriticResult`.

    Handles three resilience cases:
      1. Clean JSON payload.
      2. JSON embedded in surrounding prose (``{…}`` extraction).
      3. Unparseable response → safe fallback with the raw text as retort.

    Parameters
    ----------
    raw_response:
        The raw string returned by the LLM.

    Returns
    -------
    A :class:`CriticResult` with at minimum a ``cartoon_retort`` and a
    (possibly empty) ``critique_suggestions`` list.
    """
    if not raw_response or not raw_response.strip():
        return CriticResult(
            cartoon_retort="Narf! The critic drew a blank.",
            critique_suggestions=[],
        )

    text = raw_response.strip()

    # --- Engine error / warmup stub guard: upstream inference failure ---
    if any(text.startswith(p) for p in ENGINE_ERROR_PREFIXES) or text == WARMUP_STUB_MARKER:
        return CriticResult(
            cartoon_retort="[ENGINE_ERROR] Critic aborted due to upstream inference failure",
            critique_suggestions=["Engine error — turn invalid"],
            score=0,
            reasoning=f"Transport/engine failure detected: {text[:120]}",
            slop_found=True,
        )

    # --- Case 1: clean JSON ---
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return _coerce_result(data)
    except (json.JSONDecodeError, TypeError):
        pass

    # --- Case 2: JSON embedded in prose ---
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return _coerce_result(data)
        except (json.JSONDecodeError, TypeError):
            pass

    # --- Case 3: unparseable → fallback ---
    return CriticResult(
        cartoon_retort=text[:200],
        critique_suggestions=["LLM returned unstructured payload."],
    )


def _coerce_result(data: dict[str, Any]) -> CriticResult:
    """Coerce a dict into a :class:`CriticResult` with safe defaults."""
    # [FEAT-489] Retort key tolerance: the LLM may emit "retort", "cartoon_retort",
    # or a legacy alias for the same field. Populate CriticResult.retort faithfully
    # from whichever key is present instead of defaulting to the missing-retort
    # fallback string (which previously scored valid turns 1/5 with a placeholder).
    retort = ""
    for retort_key in ("retort", "cartoon_retort"):
        candidate = data.get(retort_key)
        if candidate is not None:
            retort = str(candidate).strip()
            if retort:
                break
    if not retort:
        retort = "Narf! The retort went missing."

    suggestions_raw = data.get("critique_suggestions", [])
    if isinstance(suggestions_raw, list):
        suggestions = [str(s) for s in suggestions_raw if s]
    else:
        suggestions = [str(suggestions_raw)] if suggestions_raw else []

    # Extract optional telemetry fields with safe defaults
    score = int(data.get("score", 5)) if data.get("score") is not None else 5
    reasoning = str(data.get("reasoning", "")).strip() if data.get("reasoning") else ""
    slop_found = bool(data.get("slop_found", False))

    # [FEAT-590] Extract candidate DNA proposal if present
    proposal = None
    prop_data = data.get("dna_proposal")
    if isinstance(prop_data, dict) and (
        prop_data.get("title") or prop_data.get("summary")
    ):
        p_tags = prop_data.get("tags", [])
        if isinstance(p_tags, str):
            p_tags = [t.strip() for t in p_tags.split(",")]
        proposal = DnaProposal(
            id=str(prop_data.get("id", "PROPOSED-001")),
            domain=str(prop_data.get("domain", "BKM")),
            title=str(prop_data.get("title", "Proposed Empirical Anchor")),
            summary=str(prop_data.get("summary", "")),
            rationale=str(prop_data.get("rationale", "")),
            tags=p_tags,
            status=str(prop_data.get("status", "PROPOSED")),
        )

    return CriticResult(
        cartoon_retort=retort,
        critique_suggestions=suggestions,
        score=score,
        reasoning=reasoning,
        slop_found=slop_found,
        dna_proposal=proposal,
        raw=data,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# 5. format_chat_delivery
# ═══════════════════════════════════════════════════════════════════════════════


def format_chat_delivery(
    cartoon_retort: str,
    technical_summary: str,
    *,
    banned_phrases: list[str] | None = None,
) -> str:
    """Blend a witty cartoon quip with the technical summary for chat delivery.

    The output is the *cartoon_retort* followed by a blank line and the
    sanitised *technical_summary*.  The method:

    - Strips any leading speaker prefix from both inputs.
    - Removes banned robotic boilerplate phrases from the retort.
    - Returns an empty string if both inputs are empty.

    Parameters
    ----------
    cartoon_retort:
        The witty one-liner from the critic.
    technical_summary:
        The agreed technical summary to append.
    banned_phrases:
        Override the default banned-phrase list.

    Returns
    -------
    A blended delivery string safe for chat output.
    """
    bans = banned_phrases if banned_phrases is not None else _BANNED_PHRASES

    retort = _strip_speaker_prefix(cartoon_retort)
    summary = _strip_speaker_prefix(technical_summary)

    # Strip banned phrases from both retort and summary
    for phrase in bans:
        pattern = re.compile(re.escape(phrase), re.IGNORECASE)
        retort = pattern.sub("", retort).strip()
        summary = pattern.sub("", summary).strip()

    # Clean residual punctuation at boundaries
    retort = re.sub(r"^[\s.,;:!?\-]+", "", retort).strip()
    summary = re.sub(r"^[\s.,;:!?\-]+", "", summary).strip()

    # Collapse any double-blanks left by removal
    retort = re.sub(r"\s{2,}", " ", retort).strip()
    summary = re.sub(r"\s{2,}", " ", summary).strip()

    if not retort and not summary:
        return ""
    if not retort:
        return summary
    if not summary:
        return retort

    return f"{retort}\n\n{summary}"


# ═══════════════════════════════════════════════════════════════════════════════
# 6. format_crosstalk_telemetry
# ═══════════════════════════════════════════════════════════════════════════════


def format_crosstalk_telemetry(
    *,
    source_persona: str = "Pinky",
    target_persona: str = "Brain",
    payload: dict[str, Any],
    prompt: str = "",
    raw_response: str = "",
    source: str | None = None,
    target: str | None = None,
) -> dict[str, Any]:
    """Wrap a critic exchange into a crosstalk telemetry envelope.

    The envelope is consumed by downstream telemetry collectors and
    broadcast managers for routing, audit, and observability.

    Parameters
    ----------
    source_persona:
        The persona emitting the critique (e.g. ``"Pinky"``).
    target_persona:
        The persona being critiqued (e.g. ``"Brain"``).
    payload:
        The parsed :class:`CriticResult`-compatible dict.
    prompt:
        The prompt that was sent to the LLM (optional, for audit).
    raw_response:
        The raw LLM response (optional, for audit).
    source:
        Optional alias for source_persona.
    target:
        Optional alias for target_persona.

    Returns
    -------
    A telemetry envelope dict with standard fields.
    """
    src = source if source is not None else source_persona
    tgt = target if target is not None else target_persona
    return {
        "crosstalk": True,
        "source": src,
        "target": tgt,
        "payload": payload,
        "prompt": prompt,
        "raw_response": raw_response,
    }
