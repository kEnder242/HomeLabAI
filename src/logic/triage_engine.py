# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[FEAT-467/468/471] Decoupled Triage Engine Satellite

Pure, stateless decision and sanitization module extracted from CognitiveHub.
Implements speaker demarcation, HyDE template scrubbing, meta-lexicon
classification, and vibe/domain routing for the unified pre-reflection
triage pipeline.

BKM-015 Compliant: meta-lexicon detection uses structural keyword matching
against live lab module names (not hardcoded domain jargon).

Class 1 Design: zero third-party dependencies beyond the Python standard library.
"""

from __future__ import annotations

import datetime
import json
import re
from typing import Any

# ═══════════════════════════════════════════════════════════════════════════════
# 1. SpeakerRegistry – Dynamic Runtime Persona Sanitizer
# ═══════════════════════════════════════════════════════════════════════════════


class SpeakerRegistry:
    """Dynamic speaker sanitizer that scales automatically with registered personas.

    Builds a single compiled regex from all registered names that matches
    bracketed tags like ``[Pinky]``, ``[USER: Jason]``, and colon-delimited
    prefixes like ``Brain:``.  The :meth:`sanitize` method strips these
    prefixes iteratively until the text stabilises, handling nested / dirty
    leading markup.

    Parameters
    ----------
    names:
        Optional list of speaker names.  Defaults to the standard lab
        roster when *None*.
    """

    _DEFAULT_NAMES: list[str] = [
        "Pinky",
        "Brain",
        "Deep Thought",
        "Archive",
        "Lab",
        "User",
        "Jason",
        "Assistant",
        "System",
        "Me",
    ]

    def __init__(self, names: list[str] | None = None) -> None:
        self.names: list[str] = (
            names if names is not None else list(self._DEFAULT_NAMES)
        )
        escaped = "|".join(re.escape(n) for n in self.names)
        self._pattern: re.Pattern[str] = re.compile(
            rf"^(?:\[(?:{escaped})(?::[^\]]*)?\]|\b(?:{escaped})\b:)\s*",
            flags=re.IGNORECASE,
        )

    def sanitize(self, text: str) -> str:
        """Strip leading speaker prefixes until the text stabilises.

        Handles nested / dirty prefixes such as ``[Pinky] Brain: Hello``
        by iterating until no further changes occur.
        """
        prev: str | None = None
        curr = text.strip()
        while prev != curr:
            prev = curr
            curr = self._pattern.sub("", curr).strip()
        return curr


# ═══════════════════════════════════════════════════════════════════════════════
# 2. extract_latest_user_query
# ═══════════════════════════════════════════════════════════════════════════════

_DEFAULT_REGISTRY = SpeakerRegistry()


def extract_latest_user_query(turn_or_history: str) -> str:
    """Extract exclusively the latest user command from *turn_or_history*.

    Strips ``[ME]``, ``[USER]``, ``[User: Jason]``, and any other registered
    speaker prefix via :class:`SpeakerRegistry`.  Returns the cleaned text.

    Parameters
    ----------
    turn_or_history:
        A single turn string or the final line of a multi-turn history block.
    """
    if not turn_or_history or not turn_or_history.strip():
        return ""

    # If multi-line, take the last non-empty line.
    lines = [line for line in turn_or_history.strip().splitlines() if line.strip()]
    raw = lines[-1] if lines else turn_or_history.strip()

    return _DEFAULT_REGISTRY.sanitize(raw)


# ═══════════════════════════════════════════════════════════════════════════════
# 3. format_speaker_history
# ═══════════════════════════════════════════════════════════════════════════════

_ROLE_TAG_MAP: dict[str, str] = {
    "user": "USER",
    "assistant": "ASSISTANT",
    "system": "SYSTEM",
}


def format_speaker_history(history_turns: list[dict[str, str]]) -> str:
    """Format internal prompt memory with structured speaker tags.

    Each turn dict must contain ``role`` (``"user"`` | ``"assistant"`` |
    ``"system"``) and ``content``.  An optional ``name`` field tags the
    speaker (e.g. ``"Pinky"``).

    Returns a multi-line string with tags like::

        [USER: Jason] What is the PCIe error count?
        [ASSISTANT: Brain] The AER log shows 3 uncorrectable errors.

    Parameters
    ----------
    history_turns:
        List of ``{"role": ..., "content": ..., "name": ...}`` dicts.
    """
    if not history_turns:
        return ""

    parts: list[str] = []
    for turn in history_turns:
        role_raw = str(turn.get("role", "user")).lower()
        role_tag = _ROLE_TAG_MAP.get(role_raw, role_raw.upper())
        name = turn.get("name", "")
        content = str(turn.get("content", "")).strip()

        if name:
            tag = f"[{role_tag}: {name}]"
        else:
            tag = f"[{role_tag}]"

        parts.append(f"{tag} {content}")

    return "\n".join(parts)


# ═══════════════════════════════════════════════════════════════════════════════
# 4. scrub_hyde_vector
# ═══════════════════════════════════════════════════════════════════════════════

_TEMPLATE_ANGLE_BRACKET_RE = re.compile(r"<[^>]*>")


def scrub_hyde_vector(hyde_text: str) -> str:
    """Strip template angle brackets from a HyDE vector string.

    Removes literal ``<…>`` placeholders (e.g. ``<silicon_term_or_pcie_ras>``)
    that may leak from few-shot templates.  Returns an empty string when the
    input is empty, None-like, or becomes empty after scrubbing (ambiguous /
    useless vector → enforce Zero Context rule).

    Parameters
    ----------
    hyde_text:
        The raw HyDE vector text produced by the triage LLM.
    """
    if not hyde_text or not isinstance(hyde_text, str):
        return ""

    stripped = _TEMPLATE_ANGLE_BRACKET_RE.sub("", hyde_text)
    # Collapse whitespace left by removed placeholders
    stripped = re.sub(r"\s+", " ", stripped).strip()

    if not stripped:
        return ""

    return stripped


# ═══════════════════════════════════════════════════════════════════════════════
# 5. is_meta_lexicon
# ═══════════════════════════════════════════════════════════════════════════════

_META_KEYWORDS: frozenset[str] = frozenset(
    {
        "audio_pipeline",
        "maintenance_sweeper",
        "override_parser",
        "foyer",
        "vllm",
        "attendant",
        "residents",
        "features",
        "bkm",
    }
)


# [BKM-015 / SPR-116.13] _WYWO_RE permanently evicted from runtime triage.
# WYWO classification is driven semantically by situational descriptions in
# config/triage_policy.json and _build_triage_mode_context() (zero hardcoded regexes).


def is_meta_lexicon(query: str) -> bool:
    """Identify live system component keywords in *query*.

    Returns ``True`` when the lowercased query contains any of the known
    lab-module keywords that indicate the user is talking about the lab's
    own infrastructure rather than an external technical topic.

    Parameters
    ----------
    query:
        The user's query string.
    """
    if not query or not query.strip():
        return False

    tokens = set(re.findall(r"[a-z_]+", query.lower()))
    return bool(_META_KEYWORDS & tokens)


try:
    from logic.route_incubator import RouteIncubator
    from logic.triage_policy_loader import TriagePolicyLoader
except ImportError:
    try:
        from route_incubator import RouteIncubator
        from triage_policy_loader import TriagePolicyLoader
    except ImportError:
        TriagePolicyLoader = None  # type: ignore
        RouteIncubator = None  # type: ignore

_DEFAULT_POLICY_LOADER = TriagePolicyLoader() if TriagePolicyLoader else None
_DEFAULT_INCUBATOR = RouteIncubator() if RouteIncubator else None


# ═══════════════════════════════════════════════════════════════════════════════
# 6. classify_vibe_and_domain
# ═══════════════════════════════════════════════════════════════════════════════

_META_DOMAIN_OVERRIDES: dict[str, str] = {
    "vibe": "META",
    "domain": "lab_internal",
}


# [FEAT-487 / BKM-035] Control-plane feedback detection. A META turn whose resolved
# domain is in this set (or unset) is supervisory feedback destined for the fast
# control-plane intercept — NOT a lab-internal meta-status query, which carries
# domain "lab_internal" and must never be swallowed as feedback.
_FEEDBACK_DOMAINS: frozenset[str] = frozenset({"feedback", "standard", ""})


def is_control_plane_feedback(t_parsed: dict[str, Any]) -> bool:
    """Return ``True`` when a parsed triage dict is supervisory feedback (FEAT-487/BKM-035).

    Semantic, BKM-015-compliant structural field inspection. A turn is control-plane
    feedback ONLY when the triage model resolved it to ``vibe == "META"`` with a
    feedback/standard domain, OR explicitly addressed it to ``SYSTEM`` with domain
    ``feedback``. Conversational vibes (``CASUAL``, ``HISTORICAL``, ``TECHNICAL``)
    and retrieval domains (``exp_*`` / ``work_history``) are never treated as feedback.
    """
    if not isinstance(t_parsed, dict):
        return False
    vibe = str(t_parsed.get("vibe", "")).upper()
    domain = str(t_parsed.get("domain", "")).lower()
    addressed_to = str(t_parsed.get("addressed_to", "")).upper()

    # Never intercept non-META conversational or historical queries
    if vibe in ("CASUAL", "HISTORICAL", "TECHNICAL", "ANALYTICAL", "FORENSIC"):
        return False

    if domain in (
        "lab_internal",
        "exp_tlm",
        "tlm",
        "dna",
        "exp_dna",
        "exp_bkm",
        "forensics",
        "exp_for",
        "lab_history",
        "dream_stream",
    ):
        return False

    if vibe == "META" and (domain in _FEEDBACK_DOMAINS or addressed_to == "SYSTEM"):
        return True
    if addressed_to == "SYSTEM" and domain == "feedback":
        return True
    return False


def classify_vibe_and_domain(
    query: str,
    parsed_json: dict[str, Any],
    policy_loader: Any | None = None,
    incubator: Any | None = None,
) -> tuple[str, str]:
    """Enforce vibe and domain mapping against declarative policy and sandbox incubator.

    Checks:
      1. Active candidate sandbox routes in RouteIncubator (FEAT-472).
      2. Hardcoded meta-lexicon detection (is_meta_lexicon).
      3. Validated declarative policy from TriagePolicyLoader (FEAT-467).
    """
    inc = incubator or _DEFAULT_INCUBATOR
    loader = policy_loader or _DEFAULT_POLICY_LOADER

    # 1. Check sandbox candidate routes
    if inc:
        try:
            candidates = inc.get_candidate_routes(active_only=True)
            q_lower = query.lower()
            for cand_name, cand_data in candidates.items():
                clean_name = cand_name.lower().replace("mouse_def:", "")
                if clean_name in q_lower:
                    return cand_name, cand_data.get("target_domain", "sandbox")
        except Exception:
            pass

    # 2. Check explicit feedback prefix or feedback domain
    if (
        query.strip().lower().startswith("feedback:")
        or parsed_json.get("domain") == "feedback"
    ):
        return "META", "feedback"

    # 3. Check meta lexicon
    if is_meta_lexicon(query):
        return _META_DOMAIN_OVERRIDES["vibe"], _META_DOMAIN_OVERRIDES["domain"]

    vibe = str(parsed_json.get("vibe", "CASUAL")).upper()
    domain = str(parsed_json.get("domain", "standard"))

    # [Story 108.10 / FEAT-673] First-class UNCLEAR quiescence fallback: ambiguous /
    # underspecified intent resolves to vibe UNCLEAR + domain unclear (low fuel,
    # importance 0.20 < 0.35 gate) instead of a CASUAL/standard guess.
    if (
        vibe in {"", "CASUAL", "UNCLEAR"}
        and domain == "standard"
        and str(parsed_json.get("inferred_intent", "")).strip()
        in {"", "ambiguous", "unknown"}
    ):
        return "UNCLEAR", "unclear"

    # 4. Check declarative policy loader
    if loader:
        rule = loader.get_vibe_rule(vibe)
        if rule and domain == "standard":
            policy_domain = (
                rule.get("target_domain")
                or rule.get("default_domain")
                or (rule.get("rag") or {}).get("target_domain")
            )
            if policy_domain:
                domain = policy_domain

    return vibe, domain


# ═══════════════════════════════════════════════════════════════════════════════
# 7. TriageEngine – Async Orchestration Shell
# ═══════════════════════════════════════════════════════════════════════════════

_TRIAGE_SCHEMA: dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {
        "name": "prereflection_triage_result",
        "schema": {
            "type": "object",
            "properties": {
                "inferred_intent": {"type": "string"},
                "addressed_to": {
                    "type": "string",
                    "enum": ["NONE", "BRAIN", "PINKY", "MICE", "SYSTEM"],
                },
                "vibe": {
                    "type": "string",
                    "enum": [
                        "SOCRATIC",
                        "FORENSIC",
                        "HISTORICAL",
                        "CHRONICLE",
                        "RETROSPECTIVE",
                        "ARCHITECTURAL",
                        "TACTICAL",
                        "STRATEGIC",
                        "PROVOCATIVE",
                        "METABOLIC",
                        "TECHNICAL",
                        "OPERATIONAL",
                        "ANALYTICAL",
                        "META",
                        "WYWO",
                        "SUPERVISORY",
                        "CASUAL",
                        "UNCLEAR",
                    ],
                },
                "domain": {
                    "type": "string",
                    "enum": [
                        "social",
                        "exp_tlm",
                        "exp_bkm",
                        "exp_for",
                        "standard",
                        "work_history",
                        "lab_internal",
                        "dream_stream",
                        "feedback",
                        "unclear",
                    ],
                },
                "casual": {"type": "number"},
                "intrigue": {"type": "number"},
                "importance": {"type": "number"},
                "target_domains": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "hyde_vector_text": {"type": "string"},
                "situation": {"type": "string"},
                "hints": {"type": "string"},
            "is_continuation": {"type": "boolean"},
            },
            "required": [
                "inferred_intent",
                "addressed_to",
                "vibe",
                "domain",
                "casual",
                "intrigue",
                "importance",
            ],
        },
    },
}

DOMAIN_AXIS_DESCRIPTIONS: dict[str, str] = {
    "social": "Pure greeting or social pleasantry carrying no lab or technical subject matter.",
    "unclear": "Underspecified or ambiguous subject matter awaiting clarification.",
    "dream_stream": "Overnight dream synthesis, recent lab conversations, or standup recaps from operator absence.",
    "work_history": "Long-term career archive, historical engineering programs, cross-functional workgroup leadership, or dated engineering notes from prior years.",
    "exp_tlm": "Live hardware telemetry, GPU thermals, power caps, memory utilization, and active performance benchmarks.",
    "exp_bkm": "Lab best-known methods, operational protocols, architectural standards, and CLaRa DNA guidelines.",
    "exp_for": "Crash dumps, error traces, kernel panics, timeouts, and failure post-mortems.",
    "lab_internal": "Active homelab topology, resident daemons, orchestration runtime state, and repository architecture.",
    "feedback": "Direct behavioral coaching, supervisory critique, or persona/pipeline tuning guidance.",
    "standard": "General engineering or cross-cutting subject matter spanning multiple knowledge stores.",
}


def build_domain_axis_block(indent: str = "  * ") -> str:
    return "\n".join(f"{indent}{k}: {v}" for k, v in DOMAIN_AXIS_DESCRIPTIONS.items())


_BRAIN_PERSONA_SPEC: str = (
    "[PERSONA]: You are Deep Thought - the Brain's pre-conscious analytical stream. "
    "Sharing the Brain's right-hemisphere architecture, you are calm, strategic, "
    "and clinical; you synthesize pre-reflection vectors, technical telemetry, "
    "and system architecture before any character speaks."
)

_GREETING_SHORT_CIRCUIT: set[str] = {
    "hi",
    "hey",
    "hello",
    "what's up",
    "whats up",
    "good morning",
    "narf",
    "yo",
}

# ── Fast-path heuristic patterns ─────────────────────────────────────────
# CASUAL greeting regex: matches colloquial pleasantries that require no
# lab context and should bypass the heavy LLM classification prompt.
_GREETING_RE: re.Pattern[str] = re.compile(
    r"^(?:"
    r"how(?:'?re|'?s|\s+(?:are|is))\s+(?:things|you(?:rself)?(?:\s+doing)?|it\s+going|everything|life)\b|"
    r"what(?:'s|\s+is)\s+up\b|"
    r"good\s+(?:morning|afternoon|evening)\b|"
    r"hey|hi|hello|yo|howdy|sup|narf|what'?s\s+new"
    r")\s*[.!?]?\s*$",
    re.IGNORECASE,
)


class TriageEngine:
    """Stateless async triage orchestrator decoupled from CognitiveHub.

    Owns the pre-reflection schema, HyDE vector scrubbing, meta-lexicon
    override, and speaker sanitization.  The caller supplies a
    *resident_caller* that implements the ``call_tool("think", …)`` or
    native ``think()`` interface.

    Parameters
    ----------
    registry:
        Optional custom :class:`SpeakerRegistry`.  Uses the default lab
        roster when *None*.
    """

    def __init__(self, registry: SpeakerRegistry | None = None) -> None:
        self.registry = registry or SpeakerRegistry()
        self.speaker_registry = self.registry  # alias for external callers

    # ── helpers ───────────────────────────────────────────────────────────

    @staticmethod
    def _build_triage_mode_context() -> str:
        """Build the system context block sent alongside the triage prompt with 2026 temporal precedence."""
        now_str = datetime.datetime.now().strftime("%Y-%m-%d (%A)")
        return (
            f"[MODE]: UNIFIED PRE-REFLECTION & TRIAGE (Runtime: Acme Lab, Date: {now_str}, Current Year: 2026)\n"
            + _BRAIN_PERSONA_SPEC
            + "\n"
            "Translate user primer into orthogonal coordinates — `vibe` (conversational stance/mode) and `domain` (subject matter/knowledge substrate) — plus `addressed_to`, `is_continuation`, and continuous scalars (`casual`, `intrigue`, `importance`) purely via semantic understanding.\n"
            "• Orthogonality Invariant (`VIBE-020`): Select `vibe` and `domain` independently; any stance can pair with any topic.\n"
            "• Temporal Precedence Invariant: Explicit past years (2005-2025) and prior silicon platforms resolve `domain` to 'work_history'; live 2026 host/GPU sensor metrics resolve `domain` to 'exp_tlm'.\n\n"
            "Axis 1 — `vibe` (Conversational Mode / Stance):\n"
            "  * CASUAL: Pure greeting, light banter, or informal conversational stance.\n"
            "  * UNCLEAR: Vague command or underspecified fragment awaiting a concrete subject.\n"
            "  * WYWO: Jason returns or checks in and invites the mice to share recent conversations, overnight dream activity, standup updates, background discoveries, or their recent wellbeing.\n"
            "  * HISTORICAL: Retrospective inquiry recounting past career eras, prior silicon platforms, or dated history (2005-2025).\n"
            "  * OPERATIONAL: Live right-now status check on active 2026 lab machines, daemons, load, VRAM, thermals, or power draw.\n"
            "  * FORENSIC: Root-cause investigation of crash dumps, timeout failures, stack traces, kernel panics, or OOM events.\n"
            "  * META: Fourth-wall reflection, coaching, or architectural discussion about the lab runtime, prompts, or personas.\n"
            "  * TECHNICAL: Mechanistic how-it-works analysis or benchmark comparison on silicon internals, protocols, algorithms, or code.\n"
            "  * SOCRATIC: Conceptual design-philosophy inquiry weighing architectural trade-offs and first principles.\n\n"
            "Axis 2 — `domain` (Subject Matter / Knowledge Substrate):\n"
            f"{build_domain_axis_block('  * ')}\n\n"
            "ADDRESSED_TO Rules (Explicit Entity Naming Only):\n"
            "  * 'NONE': Default when user does NOT explicitly name a character.\n"
            "  * 'PINKY': User explicitly addresses Pinky by name.\n"
            "  * 'BRAIN': User explicitly addresses Brain or Deep Thought.\n"
            "  * 'MICE': User explicitly addresses both/group.\n"
            "  * 'SYSTEM': User addresses meta/supervisor engine.\n"
            "is_continuation: true if the query relies on anaphora, deixis, ellipsis, or conversational correction; otherwise false.\n"
        )

    @staticmethod
    def _bridge_signal_clean(raw_text: str) -> dict[str, Any] | None:
        """Parse the LLM triage output into a structured dict."""
        if not raw_text:
            return None

        if "{" not in raw_text:
            # Non-JSON prose fallback
            clean = raw_text.strip()
            if len(clean) > 15:
                return {
                    "inferred_intent": clean[:100],
                    "addressed_to": "NONE",
                    "vibe": "SOCRATIC",
                    "domain": "standard",
                    "casual": 0.5,
                    "intrigue": 0.5,
                    "importance": 0.5,
                    "hyde_vector_text": clean,
                }
            return None

        # Multi-block JSON extractor (3B model resilience)
        json_blocks = re.findall(r"(\{.*?\})", raw_text, re.DOTALL)
        if not json_blocks:
            match = re.search(r"(\{.*\})", raw_text, re.DOTALL)
            if match:
                json_blocks = [match.group(1)]
            else:
                return None

        for block in json_blocks:
            try:
                data = json.loads(block)
                if any(k in data for k in ("intent", "vibe", "addressed_to")):
                    return data
            except (json.JSONDecodeError, TypeError):
                continue
        return None

    def _build_system_prompt(self, history: list[dict[str, str]] | None = None) -> str:
        prompt = self._build_triage_mode_context() + "\n\n"
        if history:
            prompt += format_speaker_history(history) + "\n\n"
        return prompt

    # ── resident_caller dispatch ──────────────────────────────────────────

    @staticmethod
    async def _invoke_resident(resident_caller: Any, prompt: str) -> str | None:
        """Invoke the resident LLM via call_tool, native think, or direct callable."""
        if hasattr(resident_caller, "call_tool"):
            res = await resident_caller.call_tool(
                "think", {"query": prompt, "temperature": 0.1, "max_tokens": 128}
            )
            if hasattr(res, "content") and len(res.content) > 0:
                return res.content[0].text
        elif hasattr(resident_caller, "think"):
            res = await resident_caller.think(prompt)
            return str(res) if res is not None else None
        elif callable(resident_caller):
            import inspect

            if inspect.iscoroutinefunction(resident_caller):
                res = await resident_caller(prompt)
            else:
                res = resident_caller(prompt)
            return str(res) if res is not None else None
        return None

    # ── Main Entry Point ──────────────────────────────────────────────────

    async def evaluate_turn(
        self,
        turn_text: str,
        resident_caller: Any = None,
        history: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Classify a single turn text using the resident model."""
        clean_turn = extract_latest_user_query(turn_text).strip()
        if not clean_turn:
            return {
                "inferred_intent": "Empty turn.",
                "addressed_to": "NONE",
                "vibe": "SOCRATIC",
                "domain": "standard",
                "casual": 0.8,
                "intrigue": 0.1,
                "importance": 0.1,
                "hyde_vector_text": "",
            }

        # 1. Build the triage prompt
        prompt = self._build_system_prompt(history=history)
        prompt += f"User: {clean_turn}"

        # 2. Invoke the resident
        raw_output = await self._invoke_resident(resident_caller, prompt)

        # 3. Parse the LLM output
        parsed = self._bridge_signal_clean(raw_output or "")

        # 4. Fallback on parse failure
        if parsed is None:
            parsed = {
                "inferred_intent": "Parse failed – defaulting to socratic.",
                "addressed_to": "NONE",
                "vibe": "SOCRATIC",
                "domain": "standard",
                "casual": 0.5,
                "intrigue": 0.5,
                "importance": 0.5,
                "hyde_vector_text": "",
            }

        # 5. Meta-lexicon override
        vibe, domain = classify_vibe_and_domain(clean_turn, parsed)
        parsed["vibe"] = vibe
        parsed["domain"] = domain

        # 6. Scrub the HyDE vector
        raw_hyde = parsed.get("hyde_vector_text", "")
        parsed["hyde_vector_text"] = scrub_hyde_vector(raw_hyde)

        return parsed

    async def evaluate_triage(
        self,
        turn_text: str,
        history: list[dict[str, str]] | None = None,
        resident_caller: Any = None,
    ) -> dict[str, Any]:
        """Compatibility alias for evaluate_turn with explicit history support."""
        return await self.evaluate_turn(
            turn_text, resident_caller=resident_caller, history=history
        )


def validate_triage_payload(payload: dict[str, Any] | Any) -> dict[str, Any]:
    """[FEAT-478] Canonical schema validation & field backfilling.

    Guarantees required triage keys (vibe, addressed_to, importance, domain, casual, intrigue)
    exist with valid types and default fallbacks to prevent runtime crashes.
    """
    if not isinstance(payload, dict):
        payload = {}

    defaults: dict[str, Any] = {
        "vibe": "SOCRATIC",
        "addressed_to": "NONE",
        "importance": 0.5,
        "domain": "standard",
        "casual": 0.5,
        "intrigue": 0.5,
        "inferred_intent": "general_interaction",
        "hyde_vector_text": "",
        "is_continuation": False,
    }

    validated: dict[str, Any] = {}
    for k, default_val in defaults.items():
        val = payload.get(k, default_val)
        if val is None:
            val = default_val
        validated[k] = val

    if not isinstance(validated.get("is_continuation"), bool):
        validated["is_continuation"] = False

    # Preserve any additional dynamic keys (e.g. overrides, latency stats)
    for k, v in payload.items():
        if k not in validated:
            validated[k] = v

    return validated
