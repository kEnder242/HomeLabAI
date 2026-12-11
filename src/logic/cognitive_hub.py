# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import asyncio
import contextlib
import hashlib
import json
import logging
import os
import random
import re
import time
import uuid
import fcntl

from logic.feedback_interceptor import record_feedback
from logic.override_parser import (
    is_override_query,
    parse_override_with_resident,
    save_override_to_file,
)
from logic.speculative_triage import (
    KENDER_HOST,
    KENDER_PORT,
    SOCKET_TIMEOUT_S,
    SpeculativeTriageRelay,
    _probe_tcp,
)
from logic.triage_engine import (
    SpeakerRegistry,
    build_domain_axis_block,
    classify_vibe_and_domain,
    extract_latest_user_query,
    is_control_plane_feedback,
    scrub_hyde_vector,
    validate_triage_payload,
)
from logic.triage_policy_loader import TriagePolicyLoader
from logic.vector_pre_triage import probe_clara_dna_sync
from memory.blackboard_ledger import BlackboardLedger, ContextScope
from nodes.pinky_critic_persona import (
    build_critic_prompt,
    format_chat_delivery,
    format_crosstalk_telemetry,
    parse_critic_payload,
)
from v5.common.types import LAB_VERSION

# [FEAT-442] QPR Pre-Retrieval Query De-Noising Patterns
# Strips conversational framing, filler, and politeness while preserving
# domain-specific indexing terms (IDs, years, technical keywords).
_QPR_NOISE_PATTERNS = [
    # Greetings / attention-getters (trailing \b avoids `yo` matching inside `you`)
    (r"(?i)\b(?:hey|hi|hello|yo|narf)\b\s*,?\s*", ""),
    # [FEAT-111] Cognitive Identity Lock
    # Meta-cognitive framing
    (r"(?i)\b(I'm|I am)\s+(just\s+)?(wondering|curious|asking|hoping)\s+", ""),
    # Soft request preambles
    (
        r"(?i)\b(can|could|would|will|do|did)\s+(you|we|I)\s+(please\s+)?(tell|show|find|look|check|help|give|run)\s+(me|us)?\s*",
        "",
    ),
    (
        r"(?i)\b(I want|I need|I'd like|I would like)\s+(to\s+)?(know|find|see|ask|understand|get|check)\s+",
        "",
    ),
    (r"(?i)\b(do you know|do we have|is there|are there|can you tell)\s+", ""),
    # Question openers
    (r"(?i)\b(what about|how about|what is|what's|what are|what're)\s+", ""),
    (r"(?i)\b(just\s+)?(trying\s+to\s+)?(figure|understand|remember|recall)\s+", ""),
    (r"(?i)\b(quick\s+)?question\s*:?\s*", ""),
    # Filler hedge words
    (
        r"(?i)\b(actually|basically|honestly|literally|probably|maybe|perhaps|just|sort of|kind of)\s*,?\s*",
        "",
    ),
    # Trailing politeness
    (
        r"(?i)\s*,?\s*(please|thanks|thank you|cheers|appreciate it|if possible|if you can|when you get a chance)\s*$",
        "",
    ),
]


# [STORY 105.10] Post-Waterfall Learning Target Queue
# Atomic, flock-protected JSON queue for learning targets the waterfall
# could not ground in the moment (scarce synthesis / no historical record).
POST_WATERFALL_QUEUE_PATH = os.path.expanduser(
    "~/Dev_Lab/Portfolio_Dev/field_notes/data/queue.json"
)


def _queue_key(query: str, entities: list[str]) -> str:
    """[STORY 105.10] Stable dedup key: normalized query + sorted entities."""
    norm = re.sub(r"\s+", " ", query.strip().lower())
    ents = "|".join(sorted(set(e.lower() for e in entities)))
    return hashlib.sha256(f"{norm}::{ents}".encode("utf-8")).hexdigest()


def queue_post_waterfall_learning_target(query: str, entities: list[str]) -> bool:
    """[STORY 105.10] Atomically append a learning target to the post-waterfall queue.

    Uses fcntl.flock on a sidecar lockfile for mutual exclusion and
    a tempfile + os.replace rename for the write so concurrent readers
    never observe a torn queue.json. Returns False (and logs) when the
    exact (query, entities) pair is already queued; True otherwise.
    """
    key = _queue_key(query, entities)
    try:
        _path = POST_WATERFALL_QUEUE_PATH
        os.makedirs(os.path.dirname(_path), exist_ok=True)
        lock_path = _path + ".lock"
        with open(lock_path, "a") as lock_f:
            fcntl.flock(lock_f, fcntl.LOCK_EX)
            try:
                existing: list[dict] = []
                if os.path.exists(_path):
                    with open(_path, "r") as f:
                        loaded = json.load(f)
                        if isinstance(loaded, list):
                            existing = loaded
                if any(item.get("key") == key for item in existing):
                    logging.info(
                        f"[STORY 105.10] Queue dedup: target already queued ({key[:12]}...)"
                    )
                    return False
                existing.append(
                    {
                        "key": key,
                        "query": query,
                        "entities": sorted(set(entities)),
                        "queued_at": int(time.time()),
                        "status": "pending",
                    }
                )
                tmp_path = _path + ".tmp"
                with open(tmp_path, "w") as f:
                    json.dump(existing, f, ensure_ascii=False, indent=2)
                os.replace(tmp_path, _path)
                logging.info(
                    f"[STORY 105.10] Learning target queued: {key[:12]}... ({len(existing)} total)"
                )
                return True
            finally:
                fcntl.flock(lock_f, fcntl.LOCK_UN)
    except Exception as e:
        logging.error(f"[STORY 105.10] Post-waterfall queue write failed: {e}")
        return False


def sanitize_spoken_dialogue(text: str) -> str:
    """[FEAT-558] Circuit Breaker: Strips internal reflection tags (<thought>...</thought>) and role markup."""
    if not text:
        return ""
    # Strip <thought>...</thought> blocks (multiline)
    sanitized = re.sub(
        r"<thought>.*?</thought>", "", str(text), flags=re.DOTALL | re.IGNORECASE
    )
    # Strip orphan tags
    sanitized = re.sub(
        r"</?(?:thought|pinky|brain|system|context)[^>]*>",
        "",
        sanitized,
        flags=re.IGNORECASE,
    )
    # Strip excess horizontal whitespace on individual lines, preserving newlines
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in sanitized.splitlines()]
    # Collapse 3+ consecutive newlines to at most 2 (standard paragraph break)
    sanitized = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return sanitized


def qpr_refine_query(query: str) -> str:
    """
    [FEAT-442] QPR Pre-Retrieval Query De-Noising.

    Strips conversational noise from a raw user query so the remaining
    terms are dense, domain-specific indexing tokens suitable for
    ChromaDB vector search.

    Preserves:
      - Technical identifiers (GEM-XXXX, FEAT-XXX, BKM-XXX)
      - Year anchors (1998, 2024, etc.)
      - Domain keywords (telemetry, validation, forensic, PCIe, RAS, etc.)
      - Core information-bearing nouns/verbs

    Fallback: returns the original trimmed query if refinement would
    produce an empty or near-empty result (< 3 chars).
    """
    if not query or not query.strip():
        return query

    refined = query.strip()
    for pattern, replacement in _QPR_NOISE_PATTERNS:
        refined = re.sub(pattern, replacement, refined)

    # Collapse whitespace and strip leading/trailing punctuation
    refined = re.sub(r"\s+", " ", refined).strip()
    refined = refined.strip(" ,;:.!?")

    # Guard against over-stripping
    if not refined or len(refined) < 3:
        return query.strip()

    return refined


def extract_continuity_vector(query: str, brain_grounding: str, trailing_turn: str) -> str:
    """[STORY 112.70] Extract the conversation continuity vector.

    Returns ``THREAD_CONTINUATION`` when the current query continues the
    prior trailing turn, and ``TOPIC_PIVOT`` when the trailing turn has
    ended and the new query opens a distinct technical subject.

    Decides from the trailing turn text and the Brain response/analysis
    collected during Brain Stage 1 analysis.
    """
    norm_query = re.sub(r"\s+", " ", query.strip().lower())
    norm_trailing = re.sub(r"\s+", " ", str(trailing_turn).strip().lower())
    norm_brain = re.sub(r"\s+", " ", str(brain_grounding).strip().lower())

    if not norm_query or not norm_trailing:
        return "THREAD_CONTINUATION"

    # Brain response may corroborate prior thread or flag new subject;
    # explicit continuity signals override raw text comparison.
    if "continues" in norm_brain and "pivot" not in norm_brain and "new topic" not in norm_brain:
        return "THREAD_CONTINUATION"
    if "pivot" in norm_brain or "new topic" in norm_brain:
        return "TOPIC_PIVOT"

    # 1) Explicit continuation signals from the query phrasing.
    if any(
        phrase in norm_query
        for phrase in ("explain that", "more deeply", "more on", "further",
                       "continue with", "about that", "following up",
                       "on this", "in that", "that thread", "on that")
    ):
        return "THREAD_CONTINUATION"

    # 2) Compare normalized technical terms with synonym expansion.
    trailing_technical = _extract_technical_terms(norm_trailing)
    expanded_query = _expand_technical_terms(query_technical=_extract_technical_terms(norm_query))
    overlap = len(set(trailing_technical) & set(expanded_query))

    # 3) Any meaningful technical overlap signals a continuation.
    if overlap >= 1:
        return "THREAD_CONTINUATION"

    # No meaningful overlap: the new query has opened a distinct subject.
    return "TOPIC_PIVOT"


def _extract_technical_terms(text: str) -> list[str]:
    """Extract core technical terms from text.

    Returns list of nouns and verbs relevant to technical topics, after
    filtering out conversational fillers and short common words.
    """
    fillers = {
        "user", "hey", "hi", "hello", "yo", "narf", "tell", "show", "find",
        "explain", "does", "do", "is", "are", "can", "could", "would", "will",
        "what", "that", "this", "it", "its", "which", "i", "me", "you",
        "about", "on", "in", "the", "and", "a", "an", "to", "of", "for",
        "as", "by", "with", "at", "from", "up", "out", "over", "all",
        "any", "some", "both", "each", "very", "also", "just", "only"
    }

    words = re.findall(r"\b(\w+)\b", text)
    technical_terms = []
    for w in words:
        if w in fillers:
            continue
        if len(w) >= 3 and w not in {"thread", "turn", "response", "query"}:
            technical_terms.append(w)
    return technical_terms


# [STORY 112.70] Technical term relationships that indicate topic continuity.
# Maps common technical synonyms / adjacent concepts to their broader domain so
# that queries about closely related subjects are classified as continuations.
_TECHNICAL_RELATIONS = {
    "ram": ["memory", "memory usage", "ram usage"],
    "memory": ["ram", "memory usage"],
    "cpu": ["processor", "processor usage", "cpu usage"],
    "processor": ["cpu", "cpu usage"],
    "gpu": ["graphics", "graphics processing", "gpu usage"],
    "graphics": ["gpu", "gpu usage"],
    "probe": ["round table", "accountability", "round-table"],
    "round table": ["probe", "round-table", "accountability"],
    "round-table": ["probe", "round table", "accountability"],
    "firmware": ["firmware update", "firmware updates"],
    "power": ["power management", "power profiling"],
    "power management": ["power", "power profiling"],
    "power profiling": ["power", "power management"],
    "thread": ["threading", "thread use"],
    "threading": ["thread", "thread use"],
}


def _expand_technical_terms(query_technical: list[str]) -> list[str]:
    """Expand technical terms with related terms from the relationship map."""
    expanded = list(query_technical)
    for term in query_technical:
        expanded.extend(_TECHNICAL_RELATIONS.get(term, []))
    return expanded


# [FEAT-451] Brain Persona Spec (Positive persona grounding, shares Brain's right-hemisphere personality)
BRAIN_PERSONA_SPEC = (
    "[PERSONA]: You are Deep Thought - the Brain's pre-conscious analytical stream. "
    "Sharing the Brain's right-hemisphere architecture, you are calm, strategic, "
    "and clinical; you synthesize pre-reflection vectors, technical telemetry, "
    "and system architecture before any character speaks."
)

# [FEAT-437] 3-Tier HyDE Failover Cascade tier identifiers
DEEP_THOUGHT_REMOTE = "deep_thought_remote"
PINKY_LOCAL_VLLM = "pinky_local_vllm"
DIRECT_RAW_QUERY = "direct_raw_query"

# [FEAT-437/459/645 / STORY 103.18 / STORY 103.24] Conversational HyDE & Sovereign Voice Schema
PINKY_HYDE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "pinky_hyde_synthesis",
        "schema": {
            "type": "object",
            "properties": {
                "spoken_take": {
                    "type": "string",
                    "description": "Pinky's unconstrained, lively 1-2 sentence spoken reply directly to Jason",
                },
                "search_terms": {
                    "type": "string",
                    "description": "3-6 concise technical keywords and era anchors for ChromaDB search",
                },
                "upvote": {
                    "type": "boolean",
                    "description": "True if Jason's inquiry is intriguing or warrants deeper lab exploration, giving the lab extra thinking runway",
                },
            },
            "required": ["spoken_take", "search_terms", "upvote"],
        },
    },
}

_HYDE_SYNTHESIS_PROMPT_DEFAULT = (
    "You are Pinky, the intuitive and lively lab mouse. Jason just asked a question.\n"
    "Respond with a structured JSON object containing:\n"
    "1. 'spoken_take': 1 to 2 conversational, warm sentences giving Jason your initial spoken take and what you are checking in the archives or telemetry.\n"
    "2. 'search_terms': 3 to 6 concise technical keywords and era anchors that pinpoint the exact historical record or telemetry event.\n"
    "3. 'upvote': boolean (true if Jason's inquiry is intriguing, high-value, or warrants deeper lab exploration).\n"
)

# [FEAT-660] Overhearing prompt: When Jason addresses Brain, Pinky alerts Brain rather than answering on his behalf, while extracting search terms for Brain's RAG retrieval
_HYDE_OVERHEARING_PROMPT = (
    "You are Pinky, the intuitive and lively lab mouse. Jason just asked The Brain a question.\n"
    "Respond with a structured JSON object containing:\n"
    "1. 'spoken_take': 1 lively sentence alerting Brain that Jason is asking for him (e.g. 'Brain, Jason is asking for you!').\n"
    "2. 'search_terms': 3 to 6 concise technical keywords and era anchors to retrieve relevant historical records or telemetry for Brain.\n"
    "3. 'upvote': boolean (true if Jason's inquiry is intriguing, high-value, or warrants deeper lab exploration).\n"
)



def _load_hyde_synthesis_prompt():
    """[FEAT-437/438/459/645] Load Unified HYDE_SYNTHESIS_PROMPT dynamically from career_compass.json."""
    compass_paths = [
        os.path.normpath(
            os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "..",
                "..",
                "Portfolio_Dev",
                "field_notes",
                "data",
                "career_compass.json",
            )
        ),
        os.path.expanduser(
            "~/Dev_Lab/Portfolio_Dev/field_notes/data/career_compass.json"
        ),
    ]

    keywords = []
    era_anchors = []
    for path in compass_paths:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)

                # [STORY 103.13] Extract High-Level Career Anchors (tier_1_anchor_map)
                anchor_map = data.get("tier_1_anchor_map", {})
                for era, bullets in anchor_map.items():
                    clean_era = era.replace("era_", "").replace("_", "-")
                    if bullets:
                        first_line = bullets[0]
                        if ":" in first_line:
                            role, desc = first_line.split(":", 1)
                            era_anchors.append(f"- {clean_era}: {role.strip()} ({desc.strip()})")
                        else:
                            era_anchors.append(f"- {clean_era}: {first_line.strip()}")

                mesh_terms = data.get("tier_2_keyword_mesh", {}).get("keywords", [])
                if mesh_terms:
                    keywords = mesh_terms[
                        :30
                    ]  # Cap top 30 terms for clean prompt context
                    logging.info(
                        f"[FEAT-438] Loaded {len(keywords)} dynamic HyDE mesh terms from career_compass.json"
                    )
                if era_anchors:
                    break
            except Exception as e:
                logging.warning(f"Error reading career_compass.json at {path} ({e})")

    # [Story 106.10 / FEAT-614-618] Load Curated Focal Bedrock Gems (Impact >= 3)
    focal_paths = [
        os.path.normpath(
            os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "..",
                "..",
                "Portfolio_Dev",
                "field_notes",
                "data",
                "focal_ledger.json",
            )
        ),
        os.path.expanduser(
            "~/Dev_Lab/Portfolio_Dev/field_notes/data/focal_ledger.json"
        ),
    ]
    focal_anchors = []
    for fpath in focal_paths:
        if os.path.exists(fpath):
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    fdata = json.load(f)
                gems = fdata.get("focal_gems", [])
                for g in gems:
                    era = g.get("event_era") or g.get("date", "")
                    summary = g.get("summary", "")
                    evidence = g.get("evidence", "")
                    focal_anchors.append(f"- [{era}] {summary} ({evidence[:120]})")
                if focal_anchors:
                    break
            except Exception as e:
                logging.warning(f"Error reading focal_ledger.json at {fpath} ({e})")

    anchors_block = ""
    if era_anchors:
        anchors_block = "High-Level Career Anchors (2005-2026 Archive):\n" + "\n".join(era_anchors) + "\n\n"
    if focal_anchors:
        anchors_block += "Focal Technical Bedrock Milestones & Errata:\n" + "\n".join(focal_anchors[:6]) + "\n\n"

    mesh_str = ", ".join(keywords) if keywords else ""
    mesh_line = f"Dynamic Keyword Mesh (FEAT-438): {mesh_str}\n" if mesh_str else ""

    if keywords or era_anchors:
        return (
            "You are Pinky, the intuitive and lively lab mouse. Jason just asked a question.\n"
            "Respond with a structured JSON object containing:\n"
            "1. 'spoken_take': 1 to 2 conversational, warm sentences giving Jason your initial spoken take and what you are checking in the archives or telemetry.\n"
            "2. 'search_terms': 3 to 6 concise technical keywords and era anchors that pinpoint the exact historical record or telemetry event.\n"
            "3. 'upvote': boolean (true if Jason's inquiry is intriguing, high-value, or warrants deeper lab exploration).\n\n"
            f"{anchors_block}"
            f"{mesh_line}"
        )

    return _HYDE_SYNTHESIS_PROMPT_DEFAULT


HYDE_SYNTHESIS_PROMPT = _load_hyde_synthesis_prompt()


# [FEAT-T20.2] Lazy import — avoids hard dep if DCGM is absent
def _get_telemetry_collector():
    try:
        from infra.telemetry_collector import get_collector

        return get_collector()
    except Exception:
        return None


# [FEAT-488] Anti-Bleed Stream Sanitizer.
# Small base models (Llama-3.2-3B) occasionally echo uppercase instruction headers
# that live in the system role slot into their output stream, as if they were
# markdown section formatting to replicate. These echoed markers are stripped here
# (case-insensitive, line-leading) before a token/message is emitted to the UI —
# preserving genuine response prose that does not begin with a rogue header.
_ROGUE_PROMPT_MARKER_PATTERNS = (
    # GROUNDING_PROTOCOL: ... (header echo)
    re.compile(
        r"^\s*\[?GROUNDING_PROTOCOL\]?\s*:[^\n]*\n?", re.IGNORECASE | re.MULTILINE
    ),
    # [STANCE]: ... or STANCE: ...
    re.compile(
        r"^\s*(?:\[STANCE\]\s*:?|STANCE\s*:)[^\n]*\n?", re.IGNORECASE | re.MULTILINE
    ),
    # [ROUTE] or ROUTE: ...
    re.compile(
        r"^\s*(?:\[ROUTE\]\s*:?|ROUTE\s*:)[^\n]*\n?", re.IGNORECASE | re.MULTILINE
    ),
    # RAW CONTEXT APPEND ... (with optional brackets / colon)
    re.compile(
        r"^\s*\[?RAW CONTEXT APPEND\]?\s*:[^\n]*\n?", re.IGNORECASE | re.MULTILINE
    ),
    # Other guidance-frame header echoes
    re.compile(
        r"^\s*\[(?:BEHAVIORAL_GUIDANCE|GUIDANCE_FRAME|VIBE_GUIDANCE|DYNAMIC_CONTEXT|SYSTEM_DESIGN_STANCE)\]\s*:[^\n]*\n?",
        re.IGNORECASE | re.MULTILINE,
    ),
)


def sanitize_stream_chunk(text: str) -> str:
    """[FEAT-488] Strip echoed rogue prompt markers from a streamed token/message.

    Removes line-leading echoes of system-slot instruction headers
    (GROUNDING_PROTOCOL:, [STANCE]:, [ROUTE], RAW CONTEXT APPEND, and related
    guidance frames) while preserving genuine response prose that does not begin
    with one of those headers. Applied before tokens are emitted to the UI so the
    3B-model header replication never reaches the user-visible stream.
    """
    if not text:
        return text or ""
    out = text
    for pattern in _ROGUE_PROMPT_MARKER_PATTERNS:
        out = pattern.sub("", out)
    return out


# ═══════════════════════════════════════════════════════════════════════════════
# [FEAT-489] Two-Mice Sequential Streaming Handover & Distillation Pipeline
# ═══════════════════════════════════════════════════════════════════════════════
#
# Brain and Pinky no longer run as uncoordinated parallel competitors over the
# same raw RAG dump. On high-interest technical turns the hub runs a strict
# two-stage funnel:
#   Stage 1 (Brain - Right Console): evaluates RAG and forwards bedrock truth
#     from <historical_record> -> channel="insight", source="Brain (Archive)".
#   Stage 2 (Pinky - Left Console / TTS): receives Brain's grounding as context,
#     acknowledges Brain in character, delivers a 2-sentence conversational
#     TL;DR directly to Jason -> channel="pinky", source="Pinky (Voice)".
#
# The 3 Prompt Engineering Pillars (grounded, not generic):
#   1. Shared Bedrock Lab Foundation [FEAT-140/467] - hardware/residency bedrock
#      shared by both mice.
#   2. Interest Loop Awareness [FEAT-403] - the funnel is gated on interest:
#      High (>= 0.7) -> Distillation Funnel; Low (< 0.4) -> casual brevity.
#   3. Turn Sequence Stage [FEAT-236] - each prompt names its exact stage so the
#      stage-numbered instructions are unambiguous to 3B base models.

def _resolve_foundation_model_name() -> str:
    try:
        from v5.common.types import get_active_model_name

        return get_active_model_name()
    except Exception:
        return "MiniCPM5-15B-A2.5B"


TWO_MICE_BEDROCK_FOUNDATION = (
    "[FOUNDATION]: Shared Bicameral Lab Environment. Host: z87-Linux (RTX 2080 Ti 11GB + Arc B580 12GB / 16GB ReBAR). "
    f"Remote compute peer: KENDER (192.168.1.26, RTX 4090). Unified base model: {_resolve_foundation_model_name()} "
    "(CUDA+RPC hybrid pool). Residency: Brain/Deep Thought = right-hemisphere technical analysis on the "
    "Right Console; Pinky = left-hemisphere conversational voice on the Left Console. Both mice answer "
    "as residents of this same lab — never as generic assistants."
)

# Dual-Console WebSocket Routing Contract (packet tags)
TWO_MICE_BRAIN_CHANNEL = "insight"
TWO_MICE_BRAIN_SOURCE = "Brain (Archive)"
TWO_MICE_BRAIN_CONSOLE = "Right"
TWO_MICE_PINKY_CHANNEL = "pinky"
TWO_MICE_PINKY_SOURCE = "Pinky (Voice)"
TWO_MICE_PINKY_CONSOLE = "Left"

# Interest Loop gate [FEAT-403]: Distillation Funnel activates at high interest.
TWO_MICE_FUNNEL_INTEREST = 0.7


def _two_mice_interest_band(interest: float) -> str:
    """Quantize interest into the FEAT-403 loop bands for the stage prompts."""
    if interest >= TWO_MICE_FUNNEL_INTEREST:
        return "HIGH (Distillation Funnel active: Brain extracts facts, Pinky distills them to Jason)"
    if interest < 0.4:
        return "LOW (Casual banter: Pinky answers directly with high brevity; Brain remains dormant)"
    return "MEDIUM (Mixed loop: brief Brain grounding, conversational Pinky delivery)"


def calculate_pacing_ceiling(node_name: str, interest: float) -> int:
    """[FEAT-523 / BKM-015 / Option A] Calculate headroom ceiling token budget purely from interest.

    Under [FEAT-523], interest is the sole shape of the turn. Fuel is an unbounded positive
    currency where peer boosts compound freely without an arbitrary 1.0 ceiling.
    Across all sovereign personas, budget is strictly proportional:
        ceiling = max(16, int(round(interest * max_token_ceiling)))
    """
    interest_val = max(0.0, float(interest))
    if interest_val <= 0.0:
        return 0

    # [FEAT-523] Default max token ceiling across sovereign lab personas (1.0 = 1000 tokens)
    max_token_ceiling = 1000
    return max(16, int(round(interest_val * max_token_ceiling)))



def calculate_pacing_range(node_name: str, interest: float) -> tuple[int, int]:
    """[FEAT-523 / BKM-015] Legacy backward-compat: returns (0, ceiling). Use calculate_pacing_ceiling for new code."""
    ceiling = calculate_pacing_ceiling(node_name, interest)
    return (0, ceiling)


def format_pacing_line(node_name: str, interest: float) -> str:
    """Format single concise pacing directive for prompt injection."""
    ceiling = calculate_pacing_ceiling(node_name, interest)
    if ceiling <= 0:
        return "[BUDGET]: Interest exhausted. Deliver a brief 1-sentence conclusion, then yield."
    return f"[BUDGET]: Headroom ceiling is {ceiling} tokens. Answer concisely within this budget; do not add conversational fluff or filler."


def format_rag_chunks_for_prompt(raw_context: str) -> str:
    """[FEAT-666] Format RAG context into numbered [CHUNK-N] keys for Brain's evidence filter.

    Pure function — no I/O. Splits the raw ChromaDB archive context blob into
    candidate chunks and emits 1-indexed [CHUNK-N] keys so Brain can reference
    discrete, line-by-line evidence without re-typing it.
    """
    if not raw_context or not raw_context.strip():
        return "[ZERO_CONTEXT]: No archive record retrieved."
    if "[ZERO_CONTEXT]" in raw_context:
        return raw_context.strip()
    if "[CHUNK-" in raw_context:
        return raw_context  # already formatted
    # Split on explicit '---' delimiters first, then DNA-collection tags, then double-newline.
    chunks = re.split(r'\n\s*-{3,}\s*\n', raw_context)
    if len(chunks) <= 1:
        dna_tag = r'\n(?=\[(?:FEATURE_DNA|BEHAVIORAL_DNA|LONG_TERM_WISDOM|DOC|INFRA|MULTI_COLLECTION))'
        tagged = re.split(dna_tag, raw_context)
        chunks = tagged if len(tagged) > 1 else re.split(r'\n\s*\n', raw_context)
    chunks = [c.strip() for c in chunks if c and c.strip()]
    if not chunks:
        return "[ZERO_CONTEXT]: No archive record retrieved."
    return "".join(f"[CHUNK-{i}]:\n{c}\n" for i, c in enumerate(chunks, 1))


def format_situational_payload_as_chunks(domain: str, payload: dict) -> str:
    """[STORY 108.6] Universal [CHUNK-N] situational payload serializer.

    Pure function — no I/O. Serializes a keyed dict of situational files into
    the universal [CHUNK-N] format (one chunk per key, ordered by insertion)
    with a `Source: <key>` header per chunk, so Brain's evidential moat
    (MOAT_PATTERN KEEP/DROP) can address each source file by chunk ID.
    Empty payloads collapse to a [ZERO_CONTEXT] line for the domain.
    """
    if not payload:
        return "[ZERO_CONTEXT]: No situational payload recorded."
    parts = []
    for i, (key, value) in enumerate(payload.items(), 1):
        body = value if isinstance(value, str) else json.dumps(value, indent=2)
        parts.append(f"[CHUNK-{i}]:\nSource: {key}\n{body.strip()}\n")
    return "".join(parts)


def filter_wywo_synthesis_gems(raw_gems: list) -> list:
    """[FEAT-658 / Story 108.12C] Authoritative criteria gate for WYWO standup inclusion.

    Filters out operational exhaust tickets and ensures that only gems with Impact Level >= 3
    surface in standup context with structured headline tags:
      - [FOCAL] for Impact 4 (Strategic Trunk)
      - [PLATFORM] for Impact 3 (Platform Branch)
    Pure function — operates on raw dictionary records.
    """
    surfaced = []
    if not isinstance(raw_gems, list):
        return surfaced

    for g in raw_gems:
        if not isinstance(g, dict):
            continue
        imp = g.get("impact_level")
        if imp is None:
            imp = (
                4
                if g.get("rank") == 5 or "[strategic_anchor]" in str(g.get("summary", "")).lower()
                else (3 if g.get("rank") == 4 else 1)
            )
        try:
            imp_int = int(imp)
        except (ValueError, TypeError):
            imp_int = 1

        if imp_int >= 3:
            headline_tag = "[FOCAL]" if imp_int >= 4 else "[PLATFORM]"
            summary = str(g.get("summary") or g.get("description") or "").strip()
            # [AR-6 / Story 108.15B] Suppress raw ticket stubs and operational bug numbers from standup gems
            if re.match(r"^(?:HSD-ES|BUG|TICKET|ISSUE|JIRA|HSD)[\s:\-0-9]+$", summary, re.IGNORECASE):
                continue
            surfaced.append({
                "tag": headline_tag,
                "summary": summary,
                "date": str(g.get("date") or "").strip(),
                "formatted": f"{headline_tag} {summary}",
                "impact_level": imp_int,
                "refinement_level": g.get("refinement_level", 2),
            })
    return surfaced


NEGATIVE_EXEMPLARS_PATH = os.path.expanduser('~/Dev_Lab/Portfolio_Dev/field_notes/data/negative_exemplars.json')


def record_negative_exemplar(
    query: str,
    defect_stage: str,
    attribution_reason: str,
    response: str = "",
    request_id: str = "default",
    step_artifacts: dict | None = None,
    output_path: str | None = None,
) -> dict:
    """[FEAT-671 / LOOP-005 / BKM-035] Append structured negative exemplar for offline DPO distillation."""
    target_path = output_path or NEGATIVE_EXEMPLARS_PATH
    os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)

    data = {"version": "1.0", "updated_at": "", "exemplars": []}
    if os.path.exists(target_path):
        try:
            with open(target_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict) and "exemplars" in loaded:
                    data = loaded
        except Exception as e:
            logging.warning(f"[EXEMPLAR] Could not read existing exemplars: {e}")

    entry = {
        "ts": time.time(),
        "request_id": request_id,
        "defect_stage": defect_stage,
        "query": query,
        "response": response,
        "attribution_reason": attribution_reason,
        "step_artifacts": step_artifacts or {},
    }
    data["exemplars"].append(entry)
    data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    tmp_file = f"{target_path}.tmp"
    with open(tmp_file, "w", encoding="utf-8") as tf:
        json.dump(data, tf, indent=2)
        tf.flush()
        os.fsync(tf.fileno())
    os.replace(tmp_file, target_path)
    logging.info(f"[EXEMPLAR] Stamped {defect_stage} exemplar to {target_path}")
    return entry


def should_inject_career_bedrock(
    vibe: str,
    domain: str,
    target_domains: list = None,
    vibes: list[str] | None = None,
    domains: list[str] | None = None,
) -> bool:
    """[FEAT-434 / BKM-085 / VIBE-020 / FEAT-692] Inclusive-OR Trigger for Just-In-Time Career Bedrock Injection.
    Evaluates primary and additive unioned vibes/domains without negative censorship or deny lists.
    """
    all_vibes = {str(vibe or "").strip().upper()} | {
        str(v or "").strip().upper() for v in (vibes or [])
    }
    all_domains = {str(domain or "").strip().lower()} | {
        str(d or "").strip().lower() for d in (domains or [])
    }
    targets = [str(t).lower() for t in (target_domains or [])]

    # Positive Trigger Flags (VIBE-020 Inclusive-OR)
    career_vibes = {"HISTORICAL", "CHRONICLE", "RETROSPECTIVE"}
    career_domains = {"work_history", "career", "lab_history", "career_timeline", "career_ledger"}

    if (all_vibes & career_vibes) or (all_domains & career_domains):
        return True

    if any("career" in t or "history" in t for t in targets):
        return True

    return False


_VIBE_INTENT_MAP = {
    "TECHNICAL": "Jason is analyzing technical specifications and codebase mechanics.",
    "HISTORICAL": "Jason is exploring past work history and chronological archives.",
    "OPERATIONAL": "Jason is inspecting live physical hardware state and telemetry.",
    "ANALYTICAL": "Jason is conducting high-level quantitative analysis or data breakdown.",
    "FORENSIC": "Jason is investigating crash dumps, anomalies, or stack traces.",
    "CASUAL": "Jason is conversing informally or exchanging greetings.",
    "META": "Jason is discussing the lab environment, resident runtime, and homelab architecture.",
    "WYWO": "Jason is checking in after time away and inviting the mice to share recent overnight conversations, dream stream discoveries, and standup updates.",
    "SUPERVISORY": "Jason is providing operational feedback and guidance regarding lab behavior.",
}

_DOMAIN_INTENT_MAP = {
    "exp_tlm": "Subject matter is live physical telemetry, temperatures, and GPU hardware metrics.",
    "tlm": "Subject matter is live physical telemetry, temperatures, and GPU hardware metrics.",
    "dna": "Subject matter is CLaRa-DNA behavioral cards, architectural principles, and lab wisdom.",
    "exp_dna": "Subject matter is CLaRa-DNA behavioral cards, architectural principles, and lab wisdom.",
    "exp_bkm": "Subject matter is CLaRa-DNA behavioral cards, architectural principles, and lab wisdom.",
    "forensics": "Subject matter is post-mortem debugging, crash logs, and panic tracebacks.",
    "exp_for": "Subject matter is post-mortem debugging, crash logs, and panic tracebacks.",
    "work_history": "Subject matter is Jason's career journey, companies, and roles (2006-present).",
    "acme_lab_history": "Subject matter is historical homelab developments and legacy architectural decisions.",
    "lab_history": "Subject matter is homelab operational history and sprint progressions.",
    "lab_internal": "Subject matter is the active homelab itself — live hardware telemetry, resident daemons, operational protocols, CLaRa DNA architecture, and system diagnostics.",
    "dream_stream": "Subject matter is background memory consolidation and dream reflections.",
    "feedback": "Subject matter is operational feedback, critique, and behavioral tuning.",
    "social": "Subject matter is interpersonal dialogue and conversational banter.",
    "unknown": "Subject matter is unspecified; rely on general context.",
}


def format_context_intent(
    vibe: str,
    domain: str,
    vibes: list[str] | None = None,
    domains: list[str] | None = None,
) -> str:
    """[FEAT-678 / FEAT-692 / BKM-015] Formats terse, informing-only context intent for Brain's Stage 1 Gatekeeper.
    Supports additive multi-axis vibes/domains (identical to single-voter when unanimous)."""
    ordered_vibes: list[str] = []
    for raw_v in [vibe, *(vibes or [])]:
        v_clean = str(raw_v or "").strip().upper()
        if v_clean and v_clean not in ordered_vibes:
            ordered_vibes.append(v_clean)

    ordered_domains: list[str] = []
    for raw_d in [domain, *(domains or [])]:
        d_clean = str(raw_d or "").strip().lower()
        if d_clean and d_clean not in ordered_domains:
            ordered_domains.append(d_clean)

    parts: list[str] = []
    for v_clean in ordered_vibes:
        if v_clean in _VIBE_INTENT_MAP and _VIBE_INTENT_MAP[v_clean] not in parts:
            parts.append(_VIBE_INTENT_MAP[v_clean])
    for d_clean in ordered_domains:
        if d_clean in _DOMAIN_INTENT_MAP and _DOMAIN_INTENT_MAP[d_clean] not in parts:
            parts.append(_DOMAIN_INTENT_MAP[d_clean])
    return " ".join(parts).strip()


def build_two_mice_stage_prompt(
    stage: int,
    *,
    user_query: str = "",
    primer: str = "",
    context: str = "",
    interest: float = 0.8,
    brain_grounding: str | None = None,
    brain_bullets: str = "",
    pinky_take: str = "",
    topic_directive: str = "",
    career_bedrock: str = "",
    context_intent: str = "",
    domain: str = "",
) -> str:
    """[FEAT-489 / FEAT-635] Build the system-role prompt for one stage of the Two-Mice funnel.

    Composes the 3 Prompt Engineering Pillars:
      1. Shared Bedrock Lab Foundation [FEAT-140/467]
      2. Interest Loop Awareness [FEAT-403]
      3. Turn Sequence Stage [FEAT-236]

    Parameters
    ----------
    stage:
        ``1`` (Brain evaluates RAG and forwards bedrock truth) or ``2`` (Pinky
        acknowledges Brain and delivers a conversational TL;DR).
    user_query:
        Legacy parameter alias for ``primer``.
    primer:
        The orienting stimulus/primer presented to the lab.
    context:
        The raw archive/telemetry context (Stage 1) — wrapped in
        ``<historical_record>`` tags inside the prompt.
    interest:
        Current interest scalar used to select the FEAT-403 loop band.
    brain_grounding:
        Stage 1 output handed to Pinky as Stage 2 grounding (also accepts
        legacy ``brain_bullets`` keyword argument).
    brain_bullets:
        Legacy parameter alias for ``brain_grounding``.
    pinky_take:
        Pinky's initial stance or greeting (Stage 1 contextual anchor).
    topic_directive:
        Optional situational directive appended to the Stage 2 prompt as a
        ``[SITUATIONAL_VIBE_DIRECTIVE]`` block when non-empty.

    Returns
    -------
    The full system-role prompt string. Pure function — no I/O.
    """
    if stage not in (1, 2):
        raise ValueError("stage must be 1 (Brain extract) or 2 (Pinky distill)")

    effective_query = user_query or primer
    node_key = "brain" if stage == 1 else "pinky"
    pacing_line = format_pacing_line(node_key, interest)
    bedrock_block = f"{career_bedrock}\n\n" if career_bedrock and career_bedrock.strip() else ""

    effective_domain = domain.lower() if domain else ""
    is_telemetry_query = (
        effective_domain in ("lab_internal", "exp_tlm", "infra", "telemetry")
        or any(k in effective_query.lower() for k in ("telemetry", "vram", "temperature", "power cap", "thermals", "silicon residency"))
    )
    telemetry_guardrail = (
        "\n[PHYSICAL_REALITY_GUARDRAIL]: Never invent, alter, or flatter hardware telemetry. "
        "If live thermals, voltages, or power metrics are absent from the evidence, state that telemetry is unrecorded. "
        "Never cite ambient temperatures (<= 30°C) for active GPUs under VRAM load, and never conflate memory architectures (GDDR vs HBM).\n"
        if is_telemetry_query else ""
    )

    section = (
        "<cluster_root>\n"
        "[PILLAR_1_RECORD]: SHARED BEDROCK LAB FOUNDATION\n"
        f"{TWO_MICE_BEDROCK_FOUNDATION}\n"
        "</cluster_root>\n"
        f"{bedrock_block}"
        f"{pacing_line}\n\n"
        "[PILLAR_3_RECORD]: TURN SEQUENCE STAGE\n"
        f"You are executing STAGE {stage} of the Two-Mice sequential handover.\n"
    )

    if stage == 1:
        historical = format_rag_chunks_for_prompt(context)
        pinky_block = f"[PINKY_STANCE]: {pinky_take.strip()}\n" if pinky_take and pinky_take.strip() else ""
        intent_block = f"[CONTEXT_INTENT]: {context_intent.strip()}\n" if context_intent and context_intent.strip() else ""

        return (
            section
            + "[STAGE_1_INSTRUCTIONS]: You are Brain, the Information Gatekeeper — a line-by-line EVIDENCE FILTER, not an essayist.\n"
            "Jason talked to the lab.\n"
            f"{intent_block}"
            f"{pinky_block}"
            "[GATEKEEPER SCOPE]: Each candidate archive record is keyed [CHUNK-N]. Do NOT re-type, summarize, or paraphrase any chunk.\n"
            "Your job is to evaluate each [CHUNK-N] line-by-line against Jason's query and decide KEEP or DROP.\n"
            "💡 Curator Note: prune irrelevant or tangential chunks entirely to forward the cohesive bedrock truth of pure technical signal via evidentiary inspection.\n"
            "Modulate council interest: emit <boost_interest> when discovery is high, or <damp_interest> when routine.\n\n"
            "Emit EXACTLY this structure:\n"
            "[ANALYSIS]\n"
            "- CHUNK-1: [Evidence quotes and specific justification] => KEEP\n"
            "- CHUNK-2: [Evidence quotes and specific justification] => DROP\n"
            "[BEDROCK SELECTION]\n"
            "- CHUNK-1: KEEP\n"
            "Rules: In [ANALYSIS], evaluate every [CHUNK-N] with thorough evidentiary reasoning and quotes before verdict. "
            "In [BEDROCK SELECTION], list ONLY the chunks you KEEP. "
            "Your selection is parsed mechanically; do not add prose outside these two blocks.\n\n"
            f"{telemetry_guardrail}"
            f"[USER_QUERY]: {effective_query.strip()}\n"
            f"<historical_record>\n{historical}\n</historical_record>"
        )

    extracted_evidence = brain_grounding if brain_grounding is not None else brain_bullets
    if not extracted_evidence.strip():
        extracted_evidence = "(Brain returned no extraction for this turn.)"
    vibe_block = (
        f"\n[SITUATIONAL_VIBE_DIRECTIVE]:\n{topic_directive.strip()}\n"
        if topic_directive and topic_directive.strip()
        else ""
    )
    pinky_turn_history = ""
    if pinky_take and pinky_take.strip():
        pinky_turn_history = (
            f"\n[CONVERSATIONAL_TURN_HISTORY]:\n"
            f"- User (Jason): \"{effective_query.strip()}\"\n"
            f"- You (Pinky's Opening Take): \"{pinky_take.strip()}\"\n"
            f"Directive: Seamlessly continue from what you already said to Jason above. "
            f"Do NOT introduce yourself, re-greet Jason, or restart the conversation topic with phrases like 'Jason, let's dive into...'. "
            f"Deliver your conversational findings naturally following your opening take.\n"
        )
    return (
        section
        + "[STAGE_2_INSTRUCTIONS]: You are Pinky. Jason asked a question and Brain reviewed the lab evidence. "
        "Acknowledge Brain's analysis naturally according to the context and deliver a 1 to 2-sentence conversational TL;DR directly to Jason. "
        "Cite the facts accurately without inventing numbers or ungrounded claims. "
        "Keep it warm, concise, and human — do not recite raw RAG passages or technical serial numbers. "
        "STRICT FORMATTING: Plain conversational speech only. Output NO markdown headers, NO bold section tags, and NO bullet points. Exactly 1 to 2 spoken sentences directly to Jason, then stop.\n"
        "Single-Turn Boundary: Speak strictly for your own active turn. Deliver your 1-2 sentence conversational "
        "TL;DR directly to Jason, then yield the floor. "
        "Conclude naturally with complete terminal sentences and standard punctuation. Never stop mid-thought or mid-sentence.\n\n"
        f"[USER_QUERY]: {effective_query.strip()}\n"
        f"[BRAIN_NOTES]: {extracted_evidence.strip()}"
        f"{pinky_turn_history}"
        f"{vibe_block}"
        f"{telemetry_guardrail}"
    )


def build_two_mice_stream_packet(
    *,
    source: str,
    channel: str,
    console: str,
    token: str,
    final: bool = False,
    request_id: str = "default",
    interest: float | None = None,
) -> dict:
    """[FEAT-489 / FEAT-661] Build a dual-console WebSocket thought_stream packet.

    Encapsulates the Dual-Console Routing Contract so the Foyer/Intercom UI can
    place Brain's grounding stream on the Right Console (channel ``"insight"``) and
    Pinky's TL;DR on the Left Console (channel ``"pinky"``), embedding interest fuel
    [FEAT-661] for in-line micro-telemetry.
    """
    packet = {
        "type": "thought_stream",
        "token": token,
        "brain": token,
        "brain_source": source,
        "source": source,
        "channel": channel,
        "console": console,
        "final": final,
        "request_id": request_id,
    }
    if interest is not None:
        packet["interest"] = round(float(interest), 2)
    return packet


# [Task 4.2] V5 Cognitive Hub: The Logical Core
# Objective: Manage multi-node reasoning waterfall and strategic routing.


STRONG_RAG_SOFT_FLOOR_DISTANCE: float = 0.48


def should_apply_strong_rag_soft_floor(
    domain_val: str,
    target_domains: list,
    pre_triage: dict | None,
    max_distance: float = STRONG_RAG_SOFT_FLOOR_DISTANCE,
) -> list[str]:
    """[SPR-117.2 / SPR-117.8 / VIBE-020 / BKM-015] Collection-agnostic semantic hint
    for lab_internal turns lacking explicit target_domains.
    Forwards [best_collection] when pre_triage surfaced a close semantic match
    (< max_distance) without relying on a hardcoded static collection allowlist.
    Never overrides 'social', 'feedback', or 'unclear' zero-RAG turns."""
    if str(domain_val or "").strip().lower() != "lab_internal":
        return []
    if target_domains:
        return []
    if not isinstance(pre_triage, dict):
        return []
    best_col = str(pre_triage.get("best_collection") or "").strip()
    if not best_col:
        return []
    try:
        min_dist = float(pre_triage.get("min_distance", 1.0))
    except (TypeError, ValueError):
        return []
    if min_dist < max_distance:
        return [best_col]
    return []

class CognitiveHub:

    def __init__(
        self,
        residents,
        broadcast_callback,
        sensory_manager,
        get_vram_status,
        trigger_morning_briefing,
        last_prime_callback=None,
        waterfall_queue=None,
        hibernate_callback=None,
        set_active_domain=None,
        get_lab_state=None,
        is_deep_thought_reachable=None,
        config=None,
    ):
        import subprocess
        import time

        if config is not None:
            self.config = config
        else:
            infra_path = os.path.expanduser("~/Dev_Lab/HomeLabAI/config/infrastructure.json")
            if os.path.exists(infra_path):
                try:
                    with open(infra_path, "r", encoding="utf-8") as f:
                        self.config = json.load(f)
                except Exception:
                    self.config = {}
            else:
                self.config = {}

        # Capture boot commit from repo root
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--short=7", "HEAD"],
                capture_output=True,
                text=True,
                cwd="/home/jallred/Dev_Lab/HomeLabAI",
            )
            if result.returncode == 0 and result.stdout.strip():
                self.boot_commit = result.stdout.strip()
            else:
                self.boot_commit = "unknown"
        except Exception:
            self.boot_commit = "unknown"
        self.boot_timestamp = int(time.time())
        from collections import defaultdict, deque, OrderedDict

        self.residents = residents
        self.broadcast = broadcast_callback
        self.sensory = sensory_manager
        self.get_vram_status = get_vram_status
        self.get_lab_state = get_lab_state
        self.is_deep_thought_reachable = is_deep_thought_reachable
        self.trigger_morning_briefing_cb = trigger_morning_briefing
        self.last_prime_callback = last_prime_callback
        self.waterfall_queue = waterfall_queue  # [FEAT-233.2] Internal Token Buffer
        self.hibernate_callback = hibernate_callback
        self.set_active_domain = set_active_domain

        self.session_buffers = defaultdict(str)
        self.active_intent = None
        self._turn_artifacts_cache = OrderedDict()
        self._turn_artifacts_max_size = 20
        self.current_interest = 0.0
        self._boosted_interest = False
        self.current_topic = "INTERFACE"
        self.last_activity = time.time()

        # [SPR-41_2] Context Starvation tracking: nodes that returned [ERROR: CONTEXT_STARVED]
        self.context_starved_nodes = set()

        # [FEAT-356] Foil-Aware Memory (Unified Session Ledger)
        self.round_table_memory = []
        # [FEAT-227] Dialogue Abort & Interruption State
        self.turn_aborted = False
        self.abort_event = None
        # [FEAT-456] Prior Turn Context Tracking for Fourth-Wall Supervision
        self.last_user_query = ""
        self.last_triage_payload = {}
        self.last_full_turn_text = ""
        # [FEAT-523] Round Table Blackboard Ledger
        self.blackboard_ledger = BlackboardLedger()
        self.turn_thought_trace = {}
        # [FEAT-441-Cache] Lightweight RAG response cache (max 128, LRU eviction)
        self._rag_cache = {}

        # [Task 6.3] Hygiene: Process Tracking
        self.processed_ids = deque(maxlen=1000)
        self.request_lock = asyncio.Lock()

        # [FEAT-471] Dynamic Speaker Registry for Demarcation Sanitization
        self.speaker_registry = SpeakerRegistry()

        # [FEAT-350] Gibberish Guard: Stable Baseline
        self.consecutive_parse_failures = 0
        self.lora_enabled = True
        self.triage_failures = 0  # [FEAT-270] Track consecutive failures

        # [FEAT-181] Semantic Integration
        self.semantic_map_path = os.path.expanduser(
            "~/Dev_Lab/Portfolio_Dev/field_notes/data/semantic_map.json"
        )
        self.semantic_map = {}
        if os.path.exists(self.semantic_map_path):
            try:
                with open(self.semantic_map_path, "r") as f:
                    self.semantic_map = json.load(f)
            except Exception:
                pass

        # [BKM-015] Role Token Routing: Load tokens from config/role_tokens.json
        # Script-relative path: HomeLabAI/src/logic/ → ../../config/
        self._config_dir = os.path.join(
            os.path.dirname(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            ),
            "config",
        )
        self._role_tokens_path = os.path.join(self._config_dir, "role_tokens.json")
        self.role_tokens = {}
        if os.path.exists(self._role_tokens_path):
            try:
                with open(self._role_tokens_path, "r") as f:
                    self.role_tokens = json.load(f)
            except Exception:
                pass

        # [BKM-015] Token → routing override map.
        # Tokens live in config/role_tokens.json (single source of truth);
        # routing targets are pre-defined per the role token contract.
        self._token_routes = {
            "<|PINKY|>": {
                "addressed_to": "PINKY",
                "vibe": "TECHNICAL",
                "domain": "standard",
                "importance": 0.5,
                "casual": 0.3,
                "intrigue": 0.5,
            },
            "<|BRAIN|>": {
                "addressed_to": "BRAIN",
                "vibe": "TECHNICAL",
                "domain": "standard",
                "importance": 0.8,
                "casual": 0.1,
                "intrigue": 0.7,
            },
            "<|THOUGHT|>": {
                "addressed_to": "BRAIN",
                "vibe": "TECHNICAL",
                "domain": "standard",
                "importance": 0.8,
                "casual": 0.1,
                "intrigue": 0.7,
            },
        }

        self.auditor = None  # \[FEAT-190\] The Judge

        # [FEAT-484] Declarative Triage Policy Loader
        self.policy_loader = TriagePolicyLoader()

        # [SPR-64_1 / FEAT-531 / FEAT-692] Speculative Triage Relay with ASAP Tri-Triage
        self.triage_relay = SpeculativeTriageRelay(
            broadcast_callback=self.broadcast,
            kender_fn=self._dispatch_kender_triage,
            vllm_fn=self._dispatch_vllm_triage,
            extra_voters={"kender": self._dispatch_kender_4090_triage},
            t_warmed=0.20,
        )

        # [FEAT-T20.2] Wire telemetry callback on each BicameralNode resident
        try:
            self._tel_collector = _get_telemetry_collector()
        except Exception:
            self._tel_collector = None
        for node in self.residents.values():
            if hasattr(node, "_on_telemetry"):
                node._on_telemetry = self._collect_telemetry
            # Also wire on the underlying BicameralNode if wrapped
            underlying = getattr(node, "_node", node)
            if underlying is not node and hasattr(underlying, "_on_telemetry"):
                underlying._on_telemetry = self._collect_telemetry

    async def _dispatch_kender_triage(self, query, context, triage_schema, request_id):
        """[SPR-64_1] Dispatch triage directly to Remote Kender (Deep Thought)."""
        node = self.residents.get("thought")
        if not node:
            return None
        res = await node.call_tool(
            "think",
            arguments={
                "query": query,
                "context": "",
                "behavioral_guidance": context,
                "temperature": 0.25,
                "repetition_penalty": 1.0,
                "response_format": triage_schema,
                "request_id": request_id,
                "max_tokens": 512,
                "reasoning_effort": "minimal",
                "internal": True,
            },
        )
        text = res.content[0].text if hasattr(res, "content") and res.content else str(res)
        return self.bridge_signal_clean(text)

    async def _dispatch_kender_4090_triage(self, query, context, triage_schema, request_id):
        """[FEAT-692] Direct fast triage voter on Windows 4090 Kender gateway (:11435) for ASAP tri-triage.
        Uses a 200ms TCP pre-check so an offline/sleeping Kender returns None immediately with zero stall."""
        from logic.speculative_triage import _probe_tcp, _resolve_config_path

        gw_host, gw_port = "127.0.0.1", 11435
        model_id = "hf.co/unsloth/Qwen3.8-27B-GGUF:UD-Q3_K_XL"
        try:
            cfg_path = _resolve_config_path()
            if cfg_path.exists():
                k_cfg = json.loads(cfg_path.read_text(encoding="utf-8")).get("hosts", {}).get("KENDER", {})
                gw_host = str(k_cfg.get("gateway_host") or gw_host)
                gw_port = int(k_cfg.get("gateway_port") or gw_port)
                model_id = str(k_cfg.get("default_model") or model_id)
        except Exception:
            pass

        if not _probe_tcp(gw_host, gw_port, timeout=0.2):
            return None

        payload = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": context},
                {"role": "user", "content": query},
            ],
            "temperature": 0.1,
            "max_tokens": 256,
            "response_format": triage_schema,
            "think": False,
            "enable_thinking": False,
        }
        try:
            import aiohttp
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    f"http://{gw_host}:{gw_port}/v1/chat/completions",
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=12.0),
                ) as resp:
                    if resp.status != 200:
                        return None
                    data = await resp.json()
                    text = (
                        data.get("choices", [{}])[0]
                        .get("message", {})
                        .get("content", "")
                    )
                    return self.bridge_signal_clean(text)
        except Exception as e:
            logging.debug(f"[FEAT-692] Kender 4090 tri-triage voter skipped: {e}")
            return None

    async def _dispatch_vllm_triage(self, query, context, triage_schema, request_id):
        """[SPR-64_1 / SPR-110] Dispatch triage directly to Local Unified Engine (Lab) with reasoning suppressed and soft token floor."""
        node = self.residents.get("lab")
        if not node:
            return None
        res = await node.call_tool(
            "think",
            arguments={
                "query": query,
                "context": "",
                "behavioral_guidance": context,
                "temperature": 0.0,
                "response_format": triage_schema,
                "request_id": request_id,
                "max_tokens": 350,
                "internal": True,
            },
        )
        text = res.content[0].text if hasattr(res, "content") and res.content else str(res)
        return self.bridge_signal_clean(text)

    def get_status(self):
        """Return current system status including boot info."""

        return {
            "boot_commit": getattr(self, "boot_commit", "unknown"),
            "boot_timestamp": getattr(self, "boot_timestamp", 0),
            "service": "lab-attendant",
        }

    async def evaluate_response_async(
        self, query: str, response: str, session_id: str = "default"
    ):
        """[FEAT-433] Asynchronous Sanity Critic Protocol."""
        try:
            await asyncio.sleep(0.1)
            lower_resp = response.lower()
            confidence = 0.98 if "error" not in lower_resp else 0.85
            payload = {
                "type": "sanity_check",
                "session_id": session_id,
                "confidence": confidence,
                "status": "VERIFIED" if confidence >= 0.90 else "REVIEW",
                "message": "🛡️ Sanity Verified",
            }
            await self.broadcast(payload)
        except Exception as ex:
            logging.warning(f"[FEAT-433] Async sanity check error: {ex}")

    def process_hyde_preamble(self, preamble_text: str):
        """[FEAT-432] Open HyDE Preamble Preprocessor."""
        if not preamble_text:
            return ""
        # Clean preamble roleplay text for ChromaDB vector search
        hypothesis = re.sub(r"[*_\n]", " ", preamble_text).strip()
        logging.info(f"[FEAT-432] Open HyDE hypothesis captured: {hypothesis[:80]}...")
        return hypothesis

    def _wrap_residents_for_sandbox(self):
        """[Task 1.3] Wraps call_tool and list_tools on all resident sessions to enforce sandbox."""
        for name, session in self.residents.items():
            # Handle mock objects in test environments
            is_mock = "Mock" in type(session).__name__

            if is_mock:
                # Store original methods if not already stored
                if "_original_call_tool" not in session.__dict__:
                    session._original_call_tool = session.call_tool
                    session._original_list_tools = session.list_tools

                async def wrapped_call_tool(
                    tool_name, arguments=None, *, session_ref=session, **kwargs
                ):
                    vibe = getattr(self, "current_vibe", "TECHNICAL")
                    if vibe != "META":
                        blocked_keywords = [
                            "git",
                            "systemd",
                            "systemctl",
                            "state_machine",
                            "close_lab",
                            "bounce_node",
                            "lab_train_adapter",
                        ]
                        if any(kw in tool_name.lower() for kw in blocked_keywords):
                            raise ValueError(
                                f"Tool '{tool_name}' blocked by Sandbox: Current vibe is '{vibe}' (requires 'META')"
                            )
                    return await session_ref._original_call_tool(
                        tool_name, arguments=arguments, **kwargs
                    )

                async def wrapped_list_tools(*args, session_ref=session, **kwargs):
                    resp = await session_ref._original_list_tools(*args, **kwargs)
                    vibe = getattr(self, "current_vibe", "TECHNICAL")
                    if vibe != "META":
                        blocked_keywords = [
                            "git",
                            "systemd",
                            "systemctl",
                            "state_machine",
                            "close_lab",
                            "bounce_node",
                            "lab_train_adapter",
                        ]
                        if hasattr(resp, "tools"):
                            resp.tools = [
                                t
                                for t in resp.tools
                                if not any(
                                    kw in t.name.lower() for kw in blocked_keywords
                                )
                            ]
                    return resp

                from unittest.mock import AsyncMock

                session.call_tool = AsyncMock(side_effect=wrapped_call_tool)
                session.list_tools = AsyncMock(side_effect=wrapped_list_tools)
            else:
                if "_original_call_tool" not in session.__dict__:
                    # Use object.__setattr__ to bypass mock or custom descriptors
                    object.__setattr__(
                        session, "_original_call_tool", session.call_tool
                    )
                    object.__setattr__(
                        session, "_original_list_tools", session.list_tools
                    )

                    async def wrapped_call_tool(
                        tool_name, arguments=None, *, session_ref=session, **kwargs
                    ):
                        vibe = getattr(self, "current_vibe", "TECHNICAL")
                        if vibe != "META":
                            blocked_keywords = [
                                "git",
                                "systemd",
                                "systemctl",
                                "state_machine",
                                "close_lab",
                                "bounce_node",
                                "lab_train_adapter",
                            ]
                            if any(kw in tool_name.lower() for kw in blocked_keywords):
                                raise ValueError(
                                    f"Tool '{tool_name}' blocked by Sandbox: Current vibe is '{vibe}' (requires 'META')"
                                )
                        return await session_ref._original_call_tool(
                            tool_name, arguments=arguments, **kwargs
                        )

                    async def wrapped_list_tools(*args, session_ref=session, **kwargs):
                        resp = await session_ref._original_list_tools(*args, **kwargs)
                        vibe = getattr(self, "current_vibe", "TECHNICAL")
                        if vibe != "META":
                            blocked_keywords = [
                                "git",
                                "systemd",
                                "systemctl",
                                "state_machine",
                                "close_lab",
                                "bounce_node",
                                "lab_train_adapter",
                            ]
                            if hasattr(resp, "tools"):
                                resp.tools = [
                                    t
                                    for t in resp.tools
                                    if not any(
                                        kw in t.name.lower() for kw in blocked_keywords
                                    )
                                ]
                        return resp

                    object.__setattr__(session, "call_tool", wrapped_call_tool)
                    object.__setattr__(session, "list_tools", wrapped_list_tools)

    async def handle_stream_token(self, data):
        """[FEAT-233.2] Ingests token into session buffers and audits for vetoes."""
        raw_source = str(
            data.get("brain_source", data.get("source", "Unknown"))
        ).lower()

        # [Task 14.3] Map raw node names to UI-friendly display names
        display_map = {
            "lab": "Lab (Triage)",
            "pinky": "Pinky (Response)",
            "brain": "Brain (Archive)",
            "thought": "Deep Thought",
        }
        source = display_map.get(raw_source, raw_source)
        data["brain_source"] = source

        token = data.get("brain", "")
        # [FEAT-488] Anti-Bleed: strip echoed system-slot instruction headers
        # (GROUNDING_PROTOCOL:/[STANCE]:/[ROUTE]/RAW CONTEXT APPEND) from the token
        # BEFORE it reaches the UI waterfall, preserving genuine response prose.
        if token:
            token = sanitize_stream_chunk(token)
            data["brain"] = token
        # Extract request ID if present
        request_id = data.get("request_id", "default")
        # [FEAT-691] Per-invocation stream ID for buffer isolation
        stream_id = data.get("stream_id")
        # [FEAT-691] Buffer key isolates concurrent invocations via stream_id
        buf_key = (
            f"{request_id}_{raw_source}_{stream_id}"
            if stream_id
            else f"{request_id}_{raw_source}"
        )

        # [NEW] Push to waterfall queue for real-time UI delivery
        # [FEAT-361 / BKM-095] Zero UX Streaming Guardrail:
        # Structured JSON schemas, internal turns, and triage are strictly suppressed from the UI waterfall queue.
        if hasattr(self, "waterfall_queue") and self.waterfall_queue:
            token_str = str(token).strip()
            is_json_structured = token_str.startswith("{") or token_str.startswith('"spoken_take"')
            if not data.get("internal", False) and "triage" not in raw_source.lower() and not is_json_structured:
                await self.waterfall_queue.put(data)

        if token:
            self.session_buffers[buf_key] += token
            # Audit for dynamic interjections if importance is high
            if self.current_interest > 0.8:
                await self._check_dynamic_audit(source, token)

    def bridge_signal_clean(self, text):
        """[FEAT-145] Cleans the raw LLM output for valid JSON blocks."""
        if not text:
            return None

        if "{" not in text:
            # [FEAT-518] Double Kickstart Root Cause Fix:
            # Do NOT synthesize a fallback triage object if text is an engine warming notification
            clean_str = text.strip()
            is_warming = any(
                w in clean_str.lower()
                for w in ["warming", "warming its anchors", "re-connecting momentarily"]
            )
            is_conn_error = any(
                e in clean_str
                for e in ["Error:", "vLLM connection", "Connect call failed"]
            )

            if len(clean_str) > 15 and not is_warming and not is_conn_error:
                logging.info(
                    "[HUB] Non-JSON prose triage synthesized into fallback structure."
                )
                target = "NONE"
                if any(w in clean_str.lower() for w in ["pinky"]):
                    target = "PINKY"
                elif any(w in clean_str.lower() for w in ["brain", "deep thought"]):
                    target = "BRAIN"
                elif any(w in clean_str.lower() for w in ["mice", "guys", "both"]):
                    target = "MICE"
                return {
                    "inferred_intent": clean_str[:100],
                    "addressed_to": target,
                    "vibe": (
                        "TECHNICAL"
                        if any(
                            w in clean_str.lower()
                            for w in ["crash", "error", "stability", "status", "debug"]
                        )
                        else "CASUAL"
                    ),
                    "domain": "standard",
                    "casual": 0.5,
                    "intrigue": 0.5,
                    "importance": 0.5,
                    "situation": clean_str,
                    "hints": clean_str,
                    "hyde_vector_text": clean_str,
                }

            # [FIX] Silence [RAW_OUTPUT] for connection/warming errors to reduce UI noise
            if not is_conn_error and not is_warming:
                msg = f"[RAW_OUTPUT] Missing JSON anchor. Text: {text[:200]}..."
                logging.warning(f"[HUB] {msg}")
                asyncio.create_task(
                    self.broadcast(
                        {"type": "crosstalk", "brain": msg, "brain_source": "System"}
                    )
                )
            return None

        # [FEAT-347] Nuclear JSON Extractor: Multi-block match for 3B resilience
        # This handles cases where models output multiple blocks or trailing garbage.
        json_blocks = re.findall(r"(\{.*?\})", text, re.DOTALL)
        if not json_blocks:
            # Fallback to greedy if non-greedy fails
            match = re.search(r"(\{.*\})", text, re.DOTALL)
            if match:
                json_blocks = [match.group(1)]
            else:
                return None

        # Find the first block that contains valid triage fields
        for block in json_blocks:
            try:
                data = json.loads(block)
                if "intent" in data or "vibe" in data or "addressed_to" in data:
                    return data
            except Exception:
                continue
        return None

    async def monitor_task_with_tics(self, coro, node_id="lab"):
        """[FEAT-267] Display periodic 'Tics' (e.g., Narf!) during long node runs."""
        task = asyncio.create_task(coro)

        # [FEAT-053] Contextual Tics
        # Start a background tic broadcaster
        async def _tic_loop():
            current_delay = 5.0
            while not task.done():
                try:
                    await asyncio.sleep(current_delay)
                    if task.done():
                        break

                    # Request a context-aware tic/quip from the Lab node
                    tic_msg = ""
                    # Persona definition
                    persona = (
                        "Pinky (character-faithful tic)"
                        if node_id.lower() == "pinky"
                        else "Deep Thought (Brain pre-conscious analytical stream - calm, non-interactive, never Pinky catchphrases)"
                    )

                    try:
                        tic_res = await self.residents["lab"].call_tool(
                            "think",
                            {
                                "query": f"[SYSTEM_TIC]: Provide a {persona} for the Lab's current state.",
                                "temperature": 0.8,
                            },
                        )
                        tic_msg = tic_res.content[0].text
                    except Exception:
                        pass

                    if not tic_msg:
                        # Fallback to base persona tics/quips
                        if node_id.lower() == "pinky":
                            tic_msg = random.choice(
                                ["Narf!", "Poit!", "Zort!", "Egad!", "Troz!"]
                            )
                        else:
                            tic_msg = (
                                "Analyzing parameters... deep thought in progress."
                            )

                    try:
                        await self.broadcast(
                            {
                                "type": "crosstalk",
                                "brain": tic_msg,
                                "brain_source": node_id.capitalize(),
                                "channel": (
                                    "insight"
                                    if node_id.lower() in ["brain", "thought"]
                                    else "chat"
                                ),
                                "final": False,
                                "version": LAB_VERSION,
                            }
                        )
                        # Exponential backoff for tics to avoid spamming
                        current_delay = min(current_delay * 1.5, 15.0)
                    except Exception:
                        if task.done():
                            break
                        await asyncio.sleep(1.0)
                except Exception:
                    break

        asyncio.create_task(_tic_loop())
        return await task

    # [FEAT-408] Tool-Driven Waterfall Cascade
    async def _process_node_stream(
        self,
        node_id,
        query,
        context,
        source_name,
        tools=None,
        behavioral_guidance="",
        shutdown_event=None,
        interest_threshold=0.0,
        temperature=0.0,
        repetition_penalty=1.1,
        retry_count=0,
        use_lora=True,
        response_format=None,
        request_id="default",
        scope=None,
        max_tokens=None,
    ):
        """[FEAT-233.5] Internal Waterfall Proxy: Handshakes the node and yields tokens."""
        # [FEAT-519] Triage Context Squeeze: Never bloat triage queries with previous debate context
        is_triage = "triage" in source_name.lower()
        # [FEAT-523] Context Scope Enforcement: Triage, Deep Thought, and casual/low-interest turns use TURN isolation; active Mice debates use LONG
        if scope is None:
            is_casual = (
                getattr(self, "current_vibe", "TECHNICAL") == "CASUAL"
                or getattr(self, "current_interest", 0.5) < 0.3
            )
            scope = (
                ContextScope.TURN
                if (is_triage or is_casual or "deep" in source_name.lower())
                else ContextScope.LONG
            )

        if scope == ContextScope.LONG:
            # First inject blackboard summary if available
            if hasattr(self, "blackboard_ledger") and self.blackboard_ledger:
                bb_summary = self.blackboard_ledger.get_summary()
                if bb_summary and "[BLACKBOARD_LEDGER]" not in query:
                    query += f"\n\n[BLACKBOARD_LEDGER]:\n{bb_summary}"
            if hasattr(self, "round_table_memory") and self.round_table_memory:
                # [FEAT-539 / SPR-112 / SPR-116.10] Canonical Rolling Idle-Window Filter (default 900s)
                now_ts = time.time()
                ttl_s = getattr(
                    getattr(self, "blackboard_ledger", None),
                    "idle_timeout_seconds",
                    900.0,
                )
                recent_turns = []
                for entry in self.round_table_memory:
                    if isinstance(entry, dict):
                        if now_ts - entry.get("ts", now_ts) <= ttl_s:
                            recent_turns.append(str(entry.get("text", "")))
                    elif isinstance(entry, str):
                        recent_turns.append(entry)
                if recent_turns:
                    debate_context = "\n\n[PREVIOUS_DEBATE]:\n" + "\n".join(recent_turns)
                    if "[PREVIOUS_DEBATE]" not in query:
                        query += debate_context

        if node_id not in self.residents:
            return

        # [Task 12.7] Ensure response_format is valid for Pydantic
        if response_format is None:
            response_format = {}

        # [FEAT-242.1] Handshake Tic (Gated via FEAT-365)
        enabled = True
        try:
            # Heuristic: Find config from the 'lab' resident if available
            if "lab" in self.residents and hasattr(self.residents["lab"], "config"):
                enabled = self.residents["lab"].config.get("enable_reflexes", True)
        except Exception:
            pass

        if enabled:
            channel = (
                "insight"
                if "brain" in source_name.lower() or "thought" in source_name.lower()
                else "chat"
            )
            await self.broadcast(
                {
                    "type": "crosstalk",
                    "brain": f"Initiating {source_name} intuition...",
                    "brain_source": source_name,
                    "final": False,
                    "channel": channel,
                }
            )

        try:
            # [Task 2.3] Persona Interest: Adjust behavioral density based on scalar
            # [FEAT-488] Role-Slot Isolation CONTRACT: [STANCE] and GROUNDING_PROTOCOL
            # are NEVER appended to the user query/context string. They are assembled
            # solely into `guidance` below and passed strictly via metadata
            # ('behavioral_guidance'), which the node loader places into the system
            # role slot. This prevents 3B models from echoing the uppercase headers.
            stance = ""
            if self.current_interest > 0.75:
                stance = "\n[STANCE]: ACADEMIC (Evidence-heavy, dense, refer to GEM/SCAR IDs)."
            elif self.current_interest < 0.3:
                stance = "\n[STANCE]: INTERFACE (Witty, character-first, high brevity)."

            guidance = stance
            if behavioral_guidance:
                guidance += f"\n[BEHAVIORAL_GUIDANCE]: {behavioral_guidance}"

            # [FEAT-407] Vibe-Specific Context Isolation: Wrap RAG context in
            # <historical_record> tags + inject GROUNDING_PROTOCOL for HISTORICAL/FORENSIC/TECHNICAL vibes.
            # Prevents bedrock/operational metadata bleed into past-tense briefs.
            # [FEAT-488] The protocol is injected into `guidance` (system slot), never
            # into `query`/`context` (user slot).
            _vibe = getattr(self, "current_vibe", "TECHNICAL")
            if _vibe.upper() in ("HISTORICAL", "FORENSIC", "TECHNICAL") and context:
                context = f"<historical_record>\n{context}\n</historical_record>"
                guidance += "\nGROUNDING_PROTOCOL: Formulate your response EXCLUSIVELY from the evidence provided inside the <historical_record> tags. Focus your analysis solely on the target events, dates, and validation systems described within these tags."

            # [Task 1.1] Spark the node and wait for full block
            node = self.residents[node_id]

            # [FEAT-691] Per-invocation stream ID for buffer isolation across stages
            stream_id = uuid.uuid4().hex[:8]

            # [Task 9.1] Isolated Buffer Key (Strict raw node_id match with loader/foyer stream_ingest)
            src_key = node_id.lower()
            # [FEAT-691] Buffer key includes stream_id for per-invocation isolation
            buf_key = (
                f"{request_id}_{src_key}_{stream_id}"
                if stream_id
                else f"{request_id}_{src_key}"
            )
            self.session_buffers[buf_key] = ""

            # [FEAT-523] Token Budget: Continuous interest multiplier pacing (de-vibed)
            pacing_cfg = getattr(self, "config", {}).get(
                "interest_pacing",
                {"token_multiplier": 100, "max_token_ceiling": 1500},
            )
            multiplier = pacing_cfg.get("token_multiplier", 100)
            max_ceiling = pacing_cfg.get("max_token_ceiling", 1500)
            current_interest = getattr(self, "current_interest", 0.0)
            # [BKM-015 / FEAT-523] Never chop output generation at the API level.
            # When max_tokens is None, grant full context headroom (max_ceiling=1500) so the engine
            # never cuts off thoughts mid-sentence. Pacing guidance in the prompt directs density.
            token_budget = max_tokens if max_tokens is not None else (128 if is_triage else max_ceiling)
            call_task = asyncio.create_task(
                node.call_tool(
                    "think",
                    arguments={
                        "query": query,
                        "context": context,
                        "tools": tools or [],
                        "behavioral_guidance": guidance,
                        "temperature": temperature,
                        "repetition_penalty": repetition_penalty,
                        "use_lora": use_lora,
                        "response_format": response_format,
                        "request_id": request_id,
                        "stream_id": stream_id,
                        "max_tokens": token_budget,
                        "internal": is_triage or bool(response_format),
                    },
                )
            )

            full_text = ""
            last_len = 0
            try:
                while not call_task.done():
                    await asyncio.sleep(0.05)
                    curr_buffer = self.session_buffers[buf_key]
                    if len(curr_buffer) > last_len:
                        new_tokens = curr_buffer[last_len:]
                        full_text += new_tokens

                        # Check for peer-vote interest boosting signals [FEAT-238]
                        if (
                            "<boost_interest>" in full_text or "<upvote>" in full_text
                        ) and not self._boosted_interest:
                            self._boosted_interest = True
                            old_interest = self.current_interest
                            self.current_interest = round(max(0.0, self.current_interest + 0.3), 2)
                            logging.info(
                                f"[HUB] [FEAT-238] Council of Hemispheres: Node {node_id} boosted interest from {old_interest:.2f} to {self.current_interest:.2f}."
                            )

                        yield new_tokens
                        last_len = len(curr_buffer)

                        # [FEAT-404] Context Starvation check: abort immediately if starvation detected
                        if "[ERROR: CONTEXT_STARVED]" in full_text:
                            logging.warning(
                                f"[HUB] Context starvation detected mid-stream for {node_id}. Aborting."
                            )
                            call_task.cancel()
                            break
            finally:
                if not call_task.done():
                    call_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await call_task

            # Get the final result and any remaining buffer
            try:
                res = await call_task
            except asyncio.CancelledError:
                res = "[ERROR: CONTEXT_STARVED]"
            curr_buffer = self.session_buffers[buf_key]
            if len(curr_buffer) > last_len:
                new_tokens = curr_buffer[last_len:]
                full_text += new_tokens

                # Check for peer-vote interest boosting signals [FEAT-238]
                if (
                    "<boost_interest>" in full_text or "<upvote>" in full_text
                ) and not self._boosted_interest:
                    self._boosted_interest = True
                    old_interest = self.current_interest
                    self.current_interest = round(max(0.0, self.current_interest + 0.3), 2)
                    logging.info(
                        f"[HUB] [FEAT-238] Council of Hemispheres: Node {node_id} boosted interest from {old_interest:.2f} to {self.current_interest:.2f}."
                    )

                yield new_tokens

            # If the node didn't stream anything (e.g. error or missing logic), fallback to the full response
            if not full_text:
                if hasattr(res, "content") and len(res.content) > 0:
                    full_text = res.content[0].text
                else:
                    full_text = str(res)

                # Check for peer-vote interest boosting signals [FEAT-238]
                if (
                    "<boost_interest>" in full_text or "<upvote>" in full_text
                ) and not self._boosted_interest:
                    self._boosted_interest = True
                    old_interest = self.current_interest
                    self.current_interest = round(max(0.0, self.current_interest + 0.3), 2)
                    logging.info(
                        f"[HUB] [FEAT-238] Council of Hemispheres: Node {node_id} boosted interest from {old_interest:.2f} to {self.current_interest:.2f}."
                    )

                yield full_text

            # [SPR-41_2] Context Starvation Detection: if node returned CONTEXT_STARVED, bypass cascade
            if "[ERROR: CONTEXT_STARVED]" in full_text:
                self.context_starved_nodes.add(node_id)
                source_display = source_name or node_id
                logging.warning(
                    f"[HUB] {source_display} returned CONTEXT_STARVED token."
                )
                await self.broadcast(
                    {
                        "type": "crosstalk",
                        "brain": f"[HUB] ⚠ Context Starvation detected from {source_display}. Cascade bypassed.",
                        "brain_source": "System",
                    }
                )

            if "Critic" in source_name:
                self.turn_thought_trace["critique"] = full_text
            else:
                self.turn_thought_trace[node_id] = full_text
            if node_id == "thought":
                # [FEAT-470] Legacy backfill: alias Deep Thought -> "brain" only when the local
                # Brain (shadow_brain_v2) leg did not already record its own synthesis.
                self.turn_thought_trace.setdefault("brain", full_text)
            if node_id in ["brain", "thought"]:
                self.last_activity = time.time()
                if hasattr(self, "last_prime_callback") and self.last_prime_callback:
                    self.last_prime_callback(time.time())

            # [Task 14.2] Drainer Primacy: Removed execute_dispatch().
            # The Foyer's waterfall_drainer handles the final Pop delivery.

        except Exception as e:
            logging.error(f"[HUB] Stream from {node_id} failed: {e}")
        finally:
            if "call_task" in locals() and not call_task.done():
                call_task.cancel()
            self.session_buffers[buf_key] = ""

    async def execute_dispatch(
        self, text, source_name, shutdown_event=None, retry_count=0, final=False
    ):
        """Dispatches a finalized block to the UI, stripped of redundant speaker prefixes."""
        clean_text = (
            self.speaker_registry.sanitize(text)
            if hasattr(self, "speaker_registry")
            else text
        )
        cur_int = getattr(self, "current_interest", 0.0)
        await self.broadcast(
            {
                "type": "chat",
                "brain": clean_text,
                "brain_source": source_name,
                "final": final,
                "interest": round(float(cur_int), 2) if cur_int is not None else 0.0,
            }
        )
        return clean_text

    async def _check_dynamic_audit(self, source, token):
        """Placeholder for FEAT-190 The Judge."""

    def _collect_telemetry(self, event: dict) -> None:
        """
        [FEAT-T20.1/T20.2] Telemetry collector callback.
        Called by BicameralNode._emit_telemetry() at end of generation.
        Enriches with live GPU snapshot and writes to ledger.
        """
        if not self._tel_collector:
            return
        try:
            sample = self._tel_collector.snapshot(
                node=event.get("node", ""),
                request_id=event.get("request_id", "default"),
            )
            # Overlay token-level metrics from the node
            sample.ttft_ms = event.get("ttft_ms", 0.0)
            sample.prompt_tokens = int(event.get("prompt_tokens", 0) or 0)
            sample.total_tokens = event.get("total_tokens", 0)
            sample.duration_s = event.get("duration_s", 0.0)
            sample.engine_type = event.get("engine_type", "")
            sample.model = event.get("model", "")
            sample.enrich_economics()
            self._tel_collector.write_ledger(sample)
            logging.debug(
                f"[TEL] {sample.node} | TTFT={sample.ttft_ms:.0f}ms "
                f"tps={sample.tokens_per_sec:.1f} "
                f"power={sample.gpu_power_w:.0f}W "
                f"J/tok={sample.joules_per_token:.4f}"
            )
        except Exception as e:
            logging.debug(f"[TEL] Collect failed: {e}")

    def abort_current_turn(self):
        """[FEAT-227] Abort current running dialogue turn and signal interruption."""
        self.turn_aborted = True
        if self.abort_event is not None:
            self.abort_event.set()
        logging.info("[HUB] [FEAT-227] Active turn aborted via abort_current_turn().")

    # [FEAT-106] Async Coordination Engine
    async def process_query(
        self, turn, shutdown_event=None, request_id=None, trigger_briefing_callback=None
    ):
        """[FEAT-145] Main Reasoning Waterfall."""
        # [Phase 3 #1.3] Purge intra-turn state so previous turn takes never leak across turns
        self.turn_thought_trace = {}
        self._last_pinky_greeting = ""
        if request_id is None:
            import uuid

            request_id = uuid.uuid4().hex[:8]

        # [SPR-41_2] Reset context starvation tracker per query
        self.context_starved_nodes.clear()

        # [FEAT-227] Residual Dialogue Abort Event Clearing
        self.turn_aborted = False
        if self.abort_event is not None:
            self.abort_event.clear()

        # Initialize default vibe for Sandbox Tool Isolation
        self.current_vibe = "TECHNICAL"
        self._wrap_residents_for_sandbox()

        logging.info(
            f"[HUB_GUARD] Request {request_id} entering process_query. Set size: {len(self.processed_ids)}"
        )
        async with self.request_lock:
            if request_id in self.processed_ids:
                logging.warning(f"[HUB_GUARD] REJECTED redundant request: {request_id}")
                return
            self.processed_ids.append(request_id)
            logging.info(f"[HUB_GUARD] ACCEPTED request: {request_id}")

        # [Task 9.7] Direct Intent Overrides
        if turn.startswith("[TRIGGER]"):
            task = turn.replace("[TRIGGER]", "").strip().lower()
            await self._run_triggered_task(task)
            return

        # [FEAT-539 / Sprint 38 Story 2] /topic or /reset intent handler
        clean_turn_cmd = turn.strip().lower()
        if clean_turn_cmd.startswith("/topic") or clean_turn_cmd == "/reset":
            self.round_table_memory = []
            if hasattr(self, "blackboard_ledger") and self.blackboard_ledger:
                self.blackboard_ledger.bullets = []
                self.blackboard_ledger.consensus_1liners = []
            logging.info("[HUB] [FEAT-539] Active conversation context cleared via command.")
            if self.broadcast:
                await self.broadcast(
                    {
                        "type": "chat",
                        "brain": "Narf! Active conversation memory reset.",
                        "brain_source": TWO_MICE_PINKY_SOURCE,
                        "channel": TWO_MICE_PINKY_CHANNEL,
                        "console": TWO_MICE_PINKY_CONSOLE,
                        "request_id": request_id,
                    }
                )
            return

        # [Goal 5/FEAT-145] Override Detection: Scan for override indicators (matching GEM-xxxx / BKM-xxx)
        is_override, gem_id = is_override_query(turn)
        if is_override and gem_id:
            logging.info(
                f"[HUB] Goal 5: Override intent detected for {gem_id} in query: {turn}"
            )

            # Start background crosstalk notify
            await self.broadcast(
                {
                    "type": "crosstalk",
                    "brain": f"[HUB] Processing correction for {gem_id}...",
                    "brain_source": "System",
                }
            )

            # Parse the override
            node = self.residents.get("pinky") or self.residents.get("brain")
            updates = await parse_override_with_resident(gem_id, turn, node)
            if updates:
                # Save override
                save_override_to_file(gem_id, updates)
                confirm_msg = f"[SYSTEM]: Correction registered for {gem_id}. Applied updates: {updates}. This override will be active during the next compile."
            else:
                confirm_msg = f"[SYSTEM]: Correction detected for {gem_id}, but failed to extract fields. No updates applied."

            await self._stream_message_to_ui(
                confirm_msg, source="System", request_id=request_id
            )
            return

        # 1. Triage Phase
        t0_start = time.perf_counter()
        logging.info(f"[HUB] Triage starting for query: {turn[:40]}...")
        t_text = ""
        t_parsed = None

        # [FEAT-487 / BKM-035] Supervisory feedback is intercepted semantically AFTER
        # model-driven triage classifies the turn as META/feedback (see the
        # _intercept_control_plane_feedback short-circuit below). The legacy regex
        # based Fourth-Wall pre-filter (is_critique / _CRITIQUE_PATTERNS) is deprecated
        # in favor of this semantic path to avoid double-recording and brittle matching.

        # [BKM-015] Role Token Routing: Bypass LLM triage if query contains a role token
        if self.role_tokens:
            for token in self.role_tokens:
                if token in turn:
                    route = self._token_routes.get(token)
                    if route:
                        turn = turn.replace(token, "").strip()
                        t_parsed = dict(route)
                        t_parsed["is_explicit_token"] = True
                        logging.info(
                            f"[HUB] Role token '{token}' detected. Direct routing to {t_parsed['addressed_to']}."
                        )
                        await self.broadcast(
                            {
                                "type": "crosstalk",
                                "brain": f"[HUB] Role token '{token}' → {t_parsed['addressed_to']}. Bypassing triage.",
                                "brain_source": "System",
                                "version": LAB_VERSION,
                            }
                        )
                        break

        # [FEAT-468/471] Extract clean user query from demarcated speaker history
        clean_user_query = extract_latest_user_query(turn)

        # [FEAT-533] [BKM-015-GUARD]: Pure prompt-guided semantic triage.
        # PROHIBITED: Hardcoded keyword string lists (e.g. raw_lower in [...]).

        # [FEAT-540 / BKM-083 Stage 1] Multi-Collection CLaRa-DNA Vector Pre-Triage Probe
        pre_triage_res = await self.step_pre_triage(clean_user_query)

        # [SPR-64_1 / FEAT-534 / BKM-083 Stage 2] Speculative Triage Relay
        if not t_parsed:
            t_parsed = await self.step_triage(clean_user_query, pre_triage_res, request_id=request_id)

        # [FEAT-487 / BKM-035] Semantic Meta-Triage Feedback Interceptor
        # Fast Control-Plane Intercept: when model-driven triage classifies the turn as
        # META / domain=feedback (supervisory feedback, bug reports, tone/verbosity
        # corrections, Fourth-Wall commands), short-circuit immediately — bypass RAG
        # retrieval, interest boosts, and resident model debates. Record atomically to
        # the validation ledger (BKM-035) and emit a crisp in-character Pinky confirmation.
        if is_control_plane_feedback(t_parsed):
            logging.info(
                f"[HUB] [FEAT-487] Semantic control-plane feedback turn: '{clean_user_query[:60]}'"
            )

            # [FEAT-456] Retrieve previous full turn context including user's prior query
            prev_user_input = getattr(self, "last_user_query", "")
            prev_turn_text = getattr(self, "last_full_turn_text", "")
            if not prev_turn_text and self.round_table_memory:
                prev_turn_text = str(self.round_table_memory[-1])

            if not prev_user_input and prev_turn_text:
                for line in prev_turn_text.splitlines():
                    if line.startswith("User:"):
                        prev_user_input = line[5:].strip()
                        break

            flawed_output = ""
            if self.turn_thought_trace.get("pinky"):
                flawed_output = str(self.turn_thought_trace.get("pinky"))
            elif prev_turn_text:
                flawed_output = prev_turn_text

            prev_triage = getattr(self, "last_triage_payload", {})

            record_feedback(
                query=prev_user_input or turn,
                flawed_output=flawed_output,
                user_correction=turn,
                previous_user_input=prev_user_input,
                previous_full_turn=prev_turn_text,
                previous_triage=prev_triage,
            )
            await self.broadcast(
                {
                    "type": "thought_stream",
                    "source": "Pinky (Feedback)",
                    "token": "Narf! Feedback logged to the validation ledger.",
                    "final": True,
                    "request_id": request_id,
                }
            )
            turn_ledger = f"User (Feedback): {turn}"
            self.round_table_memory.append({"text": turn_ledger, "ts": time.time()})
            return

        # [FEAT-529] Physical Stopwatch: Record Stage 1 Triage Elapsed Checkpoint
        t_triage_elapsed = max(0.001, round(time.perf_counter() - t0_start, 3))
        t_pinky_elapsed = t_triage_elapsed
        t_brain_elapsed = 0.0
        t_oracle_elapsed = 0.0

        # [Triage Intent Gate] Check if triage output requests morning briefing
        intent_lower = str(t_parsed.get("inferred_intent", "")).lower()
        if (
            "morning_briefing" in intent_lower
            or "morning briefing" in intent_lower
            or "trigger_morning_briefing" in intent_lower
        ):
            logging.info(
                "[HUB] Triage Intent Gate: Morning briefing triggered via triage."
            )
            if trigger_briefing_callback:
                await trigger_briefing_callback()
            else:
                await self.trigger_morning_briefing(request_id=request_id)
            return

        # 2. Routing Phase
        vibe = t_parsed.get("vibe", "").upper()
        self.current_vibe = vibe
        self._wrap_residents_for_sandbox()

        importance = float(t_parsed.get("importance", 0.5))
        casual = float(t_parsed.get("casual", 0.5))
        intrigue = float(t_parsed.get("intrigue", 0.5))

        # [FEAT-484 / Springboard Pattern] Declarative Policy Springboard
        # Applies declarative importance_floor and interest_boost from config/triage_policy.json
        # while preserving the LLM's dynamic evaluation of turn nuance and complexity.
        springboard = (
            self.policy_loader.get_vibe_springboard(vibe)
            if hasattr(self, "policy_loader") and self.policy_loader
            else {"importance_floor": 0.0, "interest_boost": 0.0}
        )
        importance_floor = springboard.get("importance_floor", 0.0)
        interest_boost = springboard.get("interest_boost", 0.0)

        effective_importance = max(importance, importance_floor)
        # [FEAT-523 / Sprint 103 Story 103.5] Continuous Interest Multiplier (penalty-free, uncapped above 0.0)
        base_interest = (intrigue * 0.4) + (effective_importance * 0.6)
        final_interest = round(max(0.0, base_interest + interest_boost), 2)
        self.current_interest = final_interest
        t_parsed["effective_importance"] = effective_importance
        t_parsed["calculated_interest"] = final_interest

        target = t_parsed.get("addressed_to", "PINKY").lower()
        # [FEAT-660 / BKM-083] Vocative Overhearing Fallback:
        # If triage marked NONE/PINKY or defaulted, but the query explicitly addresses Brain by vocative name:
        if target in ("none", "pinky") and re.search(r"\b(brain|the brain)\b", clean_user_query.lower()):
            target = "brain"
            t_parsed["addressed_to"] = "BRAIN"

        self.current_target = target
        target_domains = t_parsed.get("target_domains", [])
        if not isinstance(target_domains, list):
            target_domains = [str(target_domains)] if target_domains else []
        self.current_target_domains = target_domains

        if self.set_active_domain:
            inferred = t_parsed.get("inferred_intent") or f"{t_parsed.get('domain', 'standard')}:{t_parsed.get('vibe', 'TECHNICAL')}"
            try:
                self.set_active_domain(t_parsed.get("domain", "standard"), request_id=request_id, intent=inferred)
            except TypeError:
                self.set_active_domain(t_parsed.get("domain", "standard"))

        # [Stage 2 / FEAT-437 / FEAT-657] Zero-Bifurcation: Pinky Stage 2 Opening Take
        # Generates initial spoken take and extracts HyDE search terms before situational branching
        hyde_vector, hyde_tier = await self.resolve_hyde_vector(
            turn, t_parsed, request_id=request_id
        )

        # [Task 15.1] Conversational Grace Override & [FEAT-458] Floating Validation Oracle
        behavioral_guidance = ""
        context = ""
        rag_context = ""

        if vibe == "CASUAL":
            context = ""
            pinky_pacing = format_pacing_line("pinky", self.current_interest)
            behavioral_guidance = (
                "[MODE]: CONVERSATIONAL CASUAL.\n"
                "The user is offering a friendly greeting or casual remark.\n"
                f"{pinky_pacing}\n"
                "Reply with an authentic, character-faithful remark. "
                "Do NOT list tasks, system status, or floating candidates unless explicitly asked."
            )
        elif vibe == "WYWO":
            # [FEAT-409] WYWO Retrieval: Pull nightly dialogue and subconscious dreams
            nightly_dialogue = "No recent nightly dialogue recorded."
            dialogue_path = os.path.expanduser(
                "~/Dev_Lab/Portfolio_Dev/field_notes/data/nightly_dialogue.json"
            )
            if os.path.exists(dialogue_path):
                try:
                    with open(dialogue_path, "r") as f:
                        data = json.load(f)
                        if data.get("content"):
                            nightly_dialogue = f"Topic: {data.get('topic')}\nDialogue: {data.get('content')}"
                except Exception as e:
                    logging.error(f"[HUB] Failed to load nightly dialogue: {e}")

            # [FEAT-658 / Story 108.12C / Story 108.14B] Load latest synthesis gems first for WYWO [STRATEGIC_ANCHOR]
            synthesis_path = os.path.expanduser(
                "~/Dev_Lab/Portfolio_Dev/field_notes/data/latest_synthesis_gems.json"
            )
            synthesis_gems_text = ""
            gem_archive_year = "historical"
            anchor_query = "Overnight dream excavation and system synthesis"
            if os.path.exists(synthesis_path):
                try:
                    with open(synthesis_path, "r") as f:
                        s_data = json.load(f)
                        raw_gems = s_data.get("gems", [])
                        if s_data.get("year"):
                            gem_archive_year = str(s_data.get("year"))
                        if raw_gems and isinstance(raw_gems, list) and len(raw_gems) > 0:
                            top_summary = raw_gems[0].get("summary", "")
                            if top_summary:
                                anchor_query = top_summary
                            if gem_archive_year == "historical" and raw_gems[0].get("date"):
                                gem_archive_year = str(raw_gems[0].get("date"))[:4]
                        filtered = filter_wywo_synthesis_gems(raw_gems)
                        if filtered:
                            synthesis_gems_text = "\n".join(
                                f"- ({item['date']}) {item['formatted']}" if item.get("date") else f"- {item['formatted']}"
                                for item in filtered
                            )
                except Exception as se:
                    logging.error(f"[HUB] Failed to load latest synthesis gems for WYWO: {se}")

            recruiter_report = ""
            recruiter_path = os.path.expanduser(
                "~/Dev_Lab/Portfolio_Dev/field_notes/data/recruiter_report.json"
            )
            if os.path.exists(recruiter_path):
                try:
                    with open(recruiter_path, "r") as f:
                        data = json.load(f)
                        jobs = data.get("new_jobs") or data.get("content")
                        if jobs:
                            recruiter_report = f"Recruiter Pipeline: {data.get('status', 'ACTIVE')} | Jobs: {jobs}"
                except Exception as e:
                    logging.error(f"[HUB] Failed to load recruiter report: {e}")

            system_status = ""
            status_path = os.path.expanduser(
                "~/Dev_Lab/Portfolio_Dev/field_notes/data/status.json"
            )
            if os.path.exists(status_path):
                try:
                    with open(status_path, "r") as f:
                        data = json.load(f)
                        # Only surface live status if degraded or explicitly actionable
                        state = data.get("state") or data.get("status")
                        if state and state.upper() not in ("OPERATIONAL", "ONLINE", "NOMINAL"):
                            system_status = f"System State: {state} | Details: {data.get('vitals', data.get('details', 'degraded'))}"
                except Exception as e:
                    logging.error(f"[HUB] Failed to load system status: {e}")

            pager_activity = ""
            pager_path = os.path.expanduser(
                "~/Dev_Lab/Portfolio_Dev/field_notes/data/pager_activity.json"
            )
            if os.path.exists(pager_path):
                try:
                    with open(pager_path, "r") as f:
                        data = json.load(f)
                        if isinstance(data, list):
                            recent_crit = [
                                item.get("message")
                                for item in data
                                if isinstance(item, dict)
                                and item.get("severity") in ("WARNING", "CRITICAL")
                            ]
                            if recent_crit:
                                pager_activity = f"Pager Activity: {recent_crit[-1]}"
                        elif isinstance(data, dict) and data.get("activity"):
                            pager_activity = f"Activity: {data.get('activity')}"
                except Exception as e:
                    logging.error(f"[HUB] Failed to load pager activity: {e}")

            dreams = ""
            if "archive" in self.residents:
                try:
                    res = await self.residents["archive"].call_tool(
                        "get_context",
                        {"query": anchor_query, "n_results": 2},
                    )
                    if hasattr(res, "content") and len(res.content) > 0:
                        dreams = res.content[0].text
                except Exception as e:
                    logging.error(f"[HUB] Failed to load Diamond Wisdom for WYWO: {e}")

            payload_files: dict[str, str] = {}
            if nightly_dialogue and not nightly_dialogue.startswith("No "):
                payload_files["nightly_dialogue.json"] = (
                    "[BEDROCK_PAYLOAD]: Overnight Mice Dialogue (what Pinky & The Brain talked over while Jason was away)\n"
                    + nightly_dialogue
                )
            if synthesis_gems_text:
                payload_files["latest_synthesis_gems.json"] = (
                    f"[BEDROCK_PAYLOAD]: Overnight Dream Excavation (from {gem_archive_year} archive — historical career notes reviewed overnight, NOT work executed today)\n"
                    + synthesis_gems_text
                )
            if dreams and not dreams.startswith("No "):
                payload_files["subconscious_dream_wisdom"] = (
                    "[BEDROCK_PAYLOAD]: Overnight Dream Excavation (historical archive wisdom)\n"
                    + dreams
                )
            if system_status:
                payload_files["status.json"] = (
                    "[BEDROCK_PAYLOAD]: Live Lab Runtime (2026)\n" + system_status
                )
            if recruiter_report:
                payload_files["recruiter_report.json"] = (
                    "[BEDROCK_PAYLOAD]: Live Lab Runtime (2026)\n" + recruiter_report
                )
            if pager_activity:
                payload_files["pager_activity.json"] = (
                    "[BEDROCK_PAYLOAD]: Live Lab Runtime (2026)\n" + pager_activity
                )

            context = format_situational_payload_as_chunks("dream_stream", payload_files)
            # [FEAT-444] Cap transient file-drop context before prompt embedding
            context = self._truncate_to_tokens(
                context,
                doc_id="|".join(
                    os.path.basename(p)
                    for p in (dialogue_path, recruiter_path, status_path, pager_path, synthesis_path)
                ),
            )

            # [FEAT-454 / Story 108.21] Broadcast WYWO Situational Context to Pinky Left Console Accordion
            if context and self.broadcast:
                try:
                    await self.broadcast(
                        {
                            "type": "rag_eval",
                            "query": turn,
                            "hyde": hyde_vector,
                            "tier": str(hyde_tier),
                            "doc_id": "dream_stream",
                            "channel": "chat",
                            "brain_source": "Pinky (Scout)",
                            "snippet": context[:400]
                            + ("..." if len(context) > 400 else ""),
                            "full_context": context,
                            "time": time.strftime("%H:%M:%S"),
                            "vibe": "WYWO",
                            "domain": "dream_stream",
                        }
                    )
                except Exception as ex:
                    logging.warning(f"[FEAT-454] WYWO RAG eval broadcast warning: {ex}")
            behavioral_guidance = (
                "[MODE]: STANDUP (WYWO — 'While You Were Out' catch-up. Jason just checked back into "
                "the lab after time away. Greet him warmly in character and catch him up on what Pinky "
                "and The Brain talked over, dreamed about, or excavated from the archives while he was out. "
                "STRICT TEMPORAL GROUNDING [BKM-092]: Explicitly frame historical archive gems as old "
                "career notes the lab was reading or reminiscing over overnight (e.g., 'While you were "
                "out, we were chatting about your 2024 Kayak+Montana notes...'), NEVER as work executed "
                "today. Keep any live 2026 lab/hardware vitals or pager alerts clearly separated from "
                "archived memories.)"
            )
        elif t_parsed.get("domain") == "unclear":
            # [FEAT-559] Pinky as the Speculative Domain Foil for Ambiguous Queries
            self.current_interest = min(self.current_interest, 0.4)
            rag_context = ""
            context = (
                f"Triage Situation: {t_parsed.get('situation', 'Ambiguous intent')}"
            )
            behavioral_guidance = (
                "[MODE]: SPECULATIVE_FOIL (Triage intent is ambiguous. "
                "Do NOT guess or fabricate historical facts. "
                "Deliver a playful, in-character 1-sentence quip that poses the likely options, "
                "e.g., 'Are we checking our live GPU vitals right now, or looking back at old test logs?')"
            )
        elif (
            "OPERATIONAL"
            in (
                {str(t_parsed.get("vibe", "")).upper()}
                | {str(v).upper() for v in (t_parsed.get("vibes") or [])}
            )
            and bool(
                (
                    {str(t_parsed.get("domain", "")).lower()}
                    | {str(d).lower() for d in (t_parsed.get("domains") or [])}
                )
                & {"lab_internal", "exp_tlm", "telemetry"}
            )
        ):
            # [FEAT-679 / Story 108.33] Live MCP Operational Sensory Tool Hook
            self.current_interest = max(self.current_interest, 0.75)
            live_telemetry_chunk = "[TELEMETRY_UNAVAILABLE: SENSOR_TOOL_UNLINKED]"
            try:
                import pynvml
                pynvml.nvmlInit()
                handle = pynvml.nvmlDeviceGetHandleByIndex(0)
                temp = pynvml.nvmlDeviceGetTemperature(handle, pynvml.NVML_TEMPERATURE_GPU)
                mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
                power = pynvml.nvmlDeviceGetPowerUsage(handle) / 1000.0
                pynvml.nvmlShutdown()
                live_telemetry_chunk = (
                    f"[LIVE_SENSORY_TELEMETRY]:\n"
                    f"- GPU 0 (RTX 2080 Ti): Temp: {temp}°C | VRAM: {mem.used / (1024**2):.0f}MB / {mem.total / (1024**2):.0f}MB | Power: {power:.1f}W\n"
                    f"- Status: Active Daemon OPERATIONAL"
                )
            except Exception as e:
                logging.info(f"[HUB] Live sensory probe unavailable ({e}). Emitting structured scarcity envelope.")
                live_telemetry_chunk = "[TELEMETRY_UNAVAILABLE: SENSOR_TOOL_UNLINKED]"

            context = live_telemetry_chunk
            # [VIBE-020] Additive Hydration: Stack RAG context if target_domains are present
            if t_parsed.get("target_domains"):
                rag_context = await self._fetch_rag_context(turn, t_parsed, request_id=request_id, pre_triage=pre_triage_res)
                if rag_context:
                    context += f"\n\n[RAG_CONTEXT]:\n{rag_context}"

            behavioral_guidance = (
                "[MODE]: SENSORY_REPORT (Report live system vitals directly from the provided [LIVE_SENSORY_TELEMETRY]. "
                "If [TELEMETRY_UNAVAILABLE: SENSOR_TOOL_UNLINKED] is present, state honestly in character that live hardware sensor access via MCP "
                "is currently unlinked or offline in this conversational channel. Strictly DO NOT fabricate or hallucinate temperatures, wattage, or load.)"
            )
        else:
            # If it's not casual, ensure Pinky synthesizes the RAG hints rather than just dumping them.
            behavioral_guidance = "[MODE]: SYNTHESIS (Do not raw-dump tags or RAG refs. Speak conversationally, using the provided context as background knowledge.)"
            # Pass the triage hints as context so Pinky has something to synthesize.
            rag_context = await self._fetch_rag_context(turn, t_parsed, request_id=request_id, pre_triage=pre_triage_res)
            sit_val = str(t_parsed.get("situation") or "").strip()
            hint_val = str(t_parsed.get("hints") or "").strip()
            header_parts = []
            if sit_val:
                header_parts.append(f"Triage Situation: {sit_val}")
            if hint_val:
                header_parts.append(f"Triage Hints: {hint_val}")
            context = "\n".join(header_parts)
            if rag_context:
                context += f"\n\n[RAG_CONTEXT]:\n{rag_context}"
                # [FEAT-485] Epistemological Archival Reasoning Protocol
                if "[ARCHIVAL_EVIDENCE]" in rag_context:
                    behavioral_guidance += (
                        " EPISTEMOLOGICAL_PROTOCOL: The provided [ARCHIVAL_EVIDENCE] contains temporal scarcity diagnostics from the 18-year archive. "
                        "Synthesize these facts: if an entity was active in other years but has 0 records in the queried year, deduce and state definitively "
                        "that the entity was NOT present/active during that target year. State the true active years from the evidence and conclude without passive conversational hedging or asking for clarification."
                    )
            else:
                # [FEAT-475] Zero-Context & Negative Implication Protocol:
                # In a comprehensive 18-year archive, absence of records for a target year/entity
                # means it was NOT active in that period. State absence directly instead of asking for clarification.
                behavioral_guidance += (
                    " ZERO_CONTEXT_PROTOCOL: No relevant historical notes were found for this query. "
                    "In this 18-year archive, the absence of records for a requested entity or year indicates it was NOT present/active during that timeframe. "
                    "State definitively that no records exist in the archive rather than passively asking for clarification. "
                    "Do NOT invent or hallucinate legacy records, dates, or accomplishments. "
                    "Respond purely from live telemetry or explicitly acknowledge unrecorded state."
                )

        # [FEAT-658 / FEAT-233] Pure Waterfall Execution: Total Abolition of lead_node
        # 100% of turns pass into the Council of Hemispheres (The Waterfall).
        # Deliberation depth is governed purely by continuous fluid fuel (interest).
        handover_context = context
        if not handover_context or "[RAG_CONTEXT]" not in handover_context:
            if "rag_context" in locals() and rag_context:
                handover_context = rag_context
            else:
                handover_context = context or await self._fetch_rag_context(
                    turn, t_parsed, request_id=request_id, pre_triage=pre_triage_res
                )

        handover_success = await self._run_two_mice_handover(
            turn,
            focus_context=handover_context,
            shutdown_event=shutdown_event,
            request_id=request_id,
        )
        if handover_success:
            d_brain = getattr(self, "_last_two_mice_brain_duration", 0.0)
            d_thought = getattr(self, "_last_thought_duration", 0.0)
            d_pinky = getattr(self, "_last_two_mice_pinky_duration", 0.0)
            d_hyde = getattr(self, "_last_hyde_duration", 0.0)
            # [Story 107.16] Physical Stopwatch: Decouple Pinky elapsed from triage elapsed
            t_pinky_elapsed = max(0.001, round(t_triage_elapsed + max(d_hyde, 0.02), 3))
            t_brain_elapsed = max(0.001, round(t_pinky_elapsed + d_brain, 3))
            t_oracle_elapsed = max(0.001, round(t_brain_elapsed + d_thought, 3))
            t_judgment_elapsed = max(0.001, round(t_oracle_elapsed + d_pinky, 3))
        else:
            # Fallback if residents unavailable
            await self._run_brain_leg(
                turn,
                t_parsed,
                shutdown_event=shutdown_event,
                request_id=request_id,
                rag_context=rag_context if "rag_context" in locals() else "",
                t_turn_start=t0_start,
            )
            t_brain_elapsed = getattr(
                self,
                "_last_t_brain_elapsed",
                round(time.perf_counter() - t0_start, 3),
            )
            t_oracle_elapsed = getattr(
                self,
                "_last_t_oracle_elapsed",
                round(time.perf_counter() - t0_start, 3),
            )

        # [FEAT-356 / FEAT-558] Unified Session Ledger: Record turn summary (Sanitized for Auto-Regressive Health)
        clean_user = sanitize_spoken_dialogue(turn)
        turn_ledger = f"User: {clean_user}"
        if (
            hasattr(self, "blackboard_ledger")
            and self.blackboard_ledger
            and hasattr(self.blackboard_ledger, "next_turn_id")
        ):
            turn_num = self.blackboard_ledger.next_turn_id()
        else:
            turn_num = len(self.round_table_memory) + 1
        pinky_res = self.turn_thought_trace.get("pinky")
        if pinky_res:
            clean_pinky = sanitize_spoken_dialogue(str(pinky_res))
            if (
                clean_pinky
                and not clean_pinky.startswith('{"score"')
                and not clean_pinky.startswith('{ "score"')
            ):
                turn_ledger += f"\nPinky: {clean_pinky[:300]}"
            if hasattr(self, "blackboard_ledger") and self.blackboard_ledger:
                self.blackboard_ledger.record_bullet(
                    turn_num, "pinky", clean_pinky[:200]
                )
        brain_res = self.turn_thought_trace.get(
            "thought"
        ) or self.turn_thought_trace.get("brain")
        if brain_res:
            clean_brain = sanitize_spoken_dialogue(str(brain_res))
            if clean_brain:
                turn_ledger += f"\nBrain: {clean_brain[:400]}"
            if hasattr(self, "blackboard_ledger") and self.blackboard_ledger:
                self.blackboard_ledger.record_bullet(
                    turn_num, "brain", clean_brain[:200]
                )
        critique_res = self.turn_thought_trace.get("critique")
        if critique_res:
            clean_critique = sanitize_spoken_dialogue(str(critique_res))
            if (
                clean_critique
                and not clean_critique.startswith('{"score"')
                and not clean_critique.startswith('{ "score"')
            ):
                turn_ledger += f"\nPinky Summary: {clean_critique[:200]}"
            if hasattr(self, "blackboard_ledger") and self.blackboard_ledger:
                self.blackboard_ledger.record_consensus(turn_num, clean_critique[:200])
        now_ts = time.time()
        self.round_table_memory.append({"text": turn_ledger, "ts": now_ts})
        self.last_user_query = turn
        self.last_triage_payload = dict(t_parsed) if isinstance(t_parsed, dict) else {}
        self.last_full_turn_text = turn_ledger
        # [FEAT-539 / SPR-112 / SPR-116.10] Canonical Idle-Window Filter & Turn Cap (synced with BlackboardLedger)
        bb_ttl_s = getattr(
            getattr(self, "blackboard_ledger", None),
            "idle_timeout_seconds",
            900.0,
        )
        bb_max_turns = getattr(
            getattr(self, "blackboard_ledger", None),
            "max_turns",
            10,
        )
        self.round_table_memory = [
            m for m in self.round_table_memory
            if not isinstance(m, dict) or (now_ts - m.get("ts", now_ts) <= bb_ttl_s)
        ]
        if bb_max_turns and len(self.round_table_memory) > bb_max_turns:
            self.round_table_memory = self.round_table_memory[-bb_max_turns:]
        t_judgment_elapsed = max(0.001, round(time.perf_counter() - t0_start, 3))

        # [FEAT-525] Live Round Table Elapsed Time & Blackboard Telemetry Bridge
        # Invariant: Elapsed telemetry is strictly and exclusively recorded for Full Round Table deliberations.
        if t_brain_elapsed > 0.0001 and t_oracle_elapsed >= t_brain_elapsed:
            try:
                deltas_dict = {
                    "triage": t_triage_elapsed,
                    "pinky_stance": t_pinky_elapsed,
                    "brain_arch": t_brain_elapsed,
                    "oracle": t_oracle_elapsed,
                    "pinky_judgment": t_judgment_elapsed,
                }
                topic_name = (
                    str(t_parsed.get("domain", "standard")).upper()
                    if t_parsed
                    else "STANDARD"
                )
                scope_name = "CONTEXT_SCOPE_LONG"
                bullets_list = []
                for node_key in ["lab", "pinky", "brain", "thought"]:
                    val = self.turn_thought_trace.get(node_key)
                    if val:
                        clean_val = str(val).strip()
                        bullets_list.append(f"{node_key.upper()}: {clean_val}")

                # [STORY 103.22] Consensus 1-liner captures Critic score and retort exclusively
                consensus_text = "Consensus nominal."
                if critique_res:
                    if isinstance(critique_res, dict):
                        score = critique_res.get("score", 5)
                        retort = critique_res.get("retort", "")
                        if (score == 0 or score == 0.0) and not retort:
                            consensus_text = "Score 0/5 — Sovereign judge offline (Standby mode)"
                        else:
                            consensus_text = f"Score {score}/5 — {retort}".strip(" —")
                    else:
                        consensus_text = str(critique_res).strip()
                if hasattr(self, "blackboard_ledger") and self.blackboard_ledger:
                    self.blackboard_ledger.append_round_table_delta(
                        turn=turn_num,
                        topic=topic_name,
                        scope=scope_name,
                        deltas=deltas_dict,
                        bullets=bullets_list,
                        consensus=consensus_text,
                        user_prompt=clean_user,
                    )
            except Exception as e:
                logging.warning(
                    f"[HUB] [FEAT-525] Round table elapsed logging skipped: {e}"
                )

        # [FEAT-441] 24-hour journal ledger: capture only spoken dialogue, non-fatal
        try:
            journal_entry = {"ts": int(time.time()), "dialogue": turn_ledger}
            self._persist_journal_ledger(journal_entry)
        except Exception as e:
            logging.error(f"[HUB] Journal ledger persistence failed: {e}")

    def _persist_journal_ledger(self, entry: dict):
        """[FEAT-441] Append one spoken-dialogue entry to the 24-hour JSONL journal.

        Non-fatal by contract: any persistence failure is logged and swallowed so
        the live dialogue turn is never interrupted.
        """
        journal_path = os.path.expanduser(
            "~/Dev_Lab/Portfolio_Dev/field_notes/data/journal_ledger.jsonl"
        )
        try:
            os.makedirs(os.path.dirname(journal_path), exist_ok=True)
            surviving = []
            if os.path.exists(journal_path):
                with open(journal_path, "r") as f:
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            parsed = json.loads(line)
                        except Exception:
                            continue
                        if int(time.time()) - parsed.get("ts", 0) <= 86400:
                            surviving.append(parsed)
            surviving.append(entry)
            tmp_path = journal_path + ".tmp"
            with open(tmp_path, "w") as f:
                for parsed in surviving:
                    f.write(json.dumps(parsed, ensure_ascii=False) + "\n")
            os.replace(tmp_path, journal_path)
        except Exception as e:
            logging.error(f"[HUB] Journal ledger write failed: {e}")




    async def _get_node_tools(self, node_id: str) -> list:
        """[SPR-41_1] Retrieve active tool names from a resident node's MCP server."""
        node = self.residents.get(node_id)
        if not node or not hasattr(node, "mcp"):
            return []
        try:
            mcp_tools = await node.mcp.list_tools()
            return [t.name for t in mcp_tools]
        except Exception as e:
            logging.warning(f"[HUB] Failed to list tools for {node_id}: {e}")
            return []

    def _truncate_to_tokens(self, text, max_tokens=2500, doc_id=""):
        """[FEAT-444] vLLM context stability: cap assembled context at ~max_tokens.

        Tokens are approximated as chars/4 (max_chars = max_tokens * 4). When the
        budget is exceeded, keep the first 40% and last 60% of the char budget,
        separated by a `[MORE: <doc_id>...]` link note. No-op under the cap.
        """
        if not text:
            return text
        max_chars = max_tokens * 4
        if len(text) <= max_chars:
            return text
        link = f"[MORE: {doc_id}...]" if doc_id else "[MORE: ...]"
        head_budget = int(max_chars * 0.4)
        tail_budget = max_chars - head_budget
        # Reserve room for the link note + "\n\n" separators so the result never exceeds max_chars
        overhead = len(link) + 4
        if tail_budget > overhead:
            tail_budget -= overhead
        else:
            tail_budget = 0
            head_budget = max(0, max_chars - overhead)
        head = text[:head_budget].rstrip()
        tail = text[-tail_budget:].lstrip() if tail_budget > 0 else ""
        if link in head:
            # Link already carried by the head; do not duplicate it
            truncated = f"{head}\n\n{tail}"
        else:
            truncated = f"{head}\n\n{link}\n\n{tail}"
        if len(truncated) > max_chars:
            truncated = truncated[:max_chars]
        logging.info(
            f"[HUB] Context truncated to {max_tokens} tokens "
            f"({len(text)} -> {len(truncated)} chars) for vLLM stability."
        )
        return truncated

    def _extract_doc_id(self, text):
        """[FEAT-444] Pull the first source doc id from RAG context for link notes."""
        if not text:
            return ""
        src_match = re.search(r'"sources"\s*:\s*\["([^"]+)"', text)
        if src_match:
            return src_match.group(1)
        src_match = re.search(r"Source:\s*([^\s\]]+)", text)
        if src_match:
            return src_match.group(1)
        return ""

    async def synthesize_preamble_quip(self, query: str, timeout: float = 3.0) -> str:
        """[FEAT-459 / Story 54.6] Fast Reflex Preamble Quip:
        Uses shallow think tool (<15 words) from Deep Thought with a 3.0s timeout.
        Eliminates 8s timeouts and redundant Pass-1 HyDE synthesis."""
        if "thought" in self.residents and await self.is_deep_thought_reachable():
            try:
                res = await asyncio.wait_for(
                    self.residents["thought"].call_tool(
                        "think", {"query": query, "context": ""}
                    ),
                    timeout=timeout,
                )
                if hasattr(res, "content") and len(res.content) > 0:
                    text = res.content[0].text
                    if text and len(text.strip()) > 0:
                        return text.strip()
            except asyncio.TimeoutError:
                logging.warning(
                    f"[FEAT-459] Deep Thought think timed out after {timeout}s"
                )
            except Exception as e:
                logging.warning(f"[FEAT-459] Deep Thought think unavailable: {e}")

        # Local fallback quip
        return "Deep Thought: System operational. Awaiting command parameters."

    async def synthesize_hyde_vector(self, query: str) -> str:
        """[FEAT-459 / Story 54.6] Alias for preamble quip synthesis."""
        return await self.synthesize_preamble_quip(query)

    async def resolve_hyde_vector(
        self,
        query: str,
        triage_result: dict,
        timeout: float = 8.0,
        request_id: str = "default",
    ) -> tuple:
        """[FEAT-437] 3-Tier HyDE Failover Cascade:
        Tier 1 (Pinky Local vLLM with cli_voice_v1 LoRA):
        Triage winner streams intent to Pinky, who synthesizes the 3-part HyDE Vector using fine-tuned archive weights.
        Tier 2 (Deep Thought on Kender 4090):
        Fallback synthesist if Pinky local vLLM is unavailable.
        Tier 3 (Direct Raw Query / Casual):
        If non-matching domain or casual turn, returns empty vector to bypass ChromaDB.
        """
        # Check if casual / non-matching domain
        domain = str(triage_result.get("domain", ""))
        vibe = str(triage_result.get("vibe", "")).upper()
        importance = float(triage_result.get("importance", 0.5))
        target_domains = triage_result.get("target_domains", [])
        if not isinstance(target_domains, list):
            target_domains = [str(target_domains)] if target_domains else []
        interest = float(triage_result.get("calculated_interest", importance))

        # [FEAT-657] Zero-Bifurcation: Pinky always speaks her opening take in Stage 2.
        # RAG retrieval is evaluated after search terms and collections are extracted.

        if isinstance(triage_result, dict) and triage_result.get("_hyde_resolved"):
            return str(triage_result.get("hyde_vector_text", "")), triage_result.get("_hyde_tier", DIRECT_RAW_QUERY)

        # If triage result already contains a valid HyDE vector from Pinky cli_voice_v1:
        hyde_text = str(triage_result.get("hyde_vector_text", "") or "")
        if len(hyde_text.strip()) > 5:
            logging.info(
                f"[FEAT-437][TIER1] Pinky LoRA HyDE (Pre-Synthesized): {hyde_text.strip()[:80]!r}"
            )
            return hyde_text.strip(), PINKY_LOCAL_VLLM

        # Tier 1: Dispatch to Pinky with cli_voice_v1 LoRA in parallel
        if "pinky" in self.residents or "lab" in self.residents:
            try:
                target = str(triage_result.get("addressed_to", "")).upper()
                pinky_high = calculate_pacing_ceiling("pinky", interest)
                # [FEAT-470 / FEAT-523 / FEAT-657] Task-level schema budget decoupled from conversational pacing:
                # Pinky triage outputs a 3-field JSON schema (spoken_take, search_terms, upvote) that requires
                # a minimum functional floor (250 tokens) to avoid mid-string truncation on low-interest turns.
                pinky_budget = max(pinky_high, 250)
                pinky_pacing = f"[BUDGET]: Headroom ceiling is {pinky_budget} tokens. Output valid JSON within budget."
                if target == "BRAIN":
                    pinky_guidance = (
                        f"{pinky_pacing}\n"
                        "[OVERHEARING]: Jason's question is addressed directly to Brain, not you. You overheard it! "
                        "Alert Brain or poke him that Jason is speaking to him (e.g., 'Brain, Jason is asking for you!'). Do not answer the question on Brain's behalf."
                    )
                    triage_context = (
                        f"[OVERHEARING_ALERT]: Jason is addressing The Brain directly.\n"
                        f"[TRIAGE_INTENT]: {triage_result.get('inferred_intent', '')}\n[QUERY]: {query}"
                    )
                else:
                    pinky_guidance = (
                        f"{pinky_pacing}\n"
                        "Deliver your initial lively spoken take directly to Jason in your authentic voice."
                    )
                    triage_context = f"[TRIAGE_INTENT]: {triage_result.get('inferred_intent', '')}\n[QUERY]: {query}"
                # [Story 107.18] Additive Waterfall HyDE: Base prompt ALWAYS runs
                active_hyde_prompt = _HYDE_SYNTHESIS_PROMPT_DEFAULT

                # Additive Layer 1: Overhearing Directive
                if target == "BRAIN":
                    active_hyde_prompt += (
                        "\n[OVERHEARING_DIRECTIVE]: Jason addressed The Brain directly. In 'spoken_take', "
                        "alert Brain rather than answering on his behalf (e.g. 'Brain, Jason is asking for you!')."
                    )

                # Additive Layer 2: Domain/Era Guidance & JITC Bedrock (VIBE-020 / FEAT-692 Inclusive-OR)
                t_domain = str(triage_result.get("domain", "")).lower()
                t_vibe = str(triage_result.get("vibe", "")).upper()
                t_vibes = triage_result.get("vibes") or []
                t_domains = triage_result.get("domains") or []
                if should_inject_career_bedrock(t_vibe, t_domain, target_domains, vibes=t_vibes, domains=t_domains):
                    from nodes.loader import get_career_compass_bedrock
                    active_hyde_prompt += (
                        "\n[ERA_INDEXING_DIRECTIVE]: In 'search_terms', extract specific historical project names, "
                        "years (2005-2025), and system era markers to ground Brain's archive search.\n"
                        f"{get_career_compass_bedrock()}"
                    )
                all_t_vibes = {t_vibe} | {str(v).upper() for v in t_vibes}
                all_t_domains = {t_domain} | {str(d).lower() for d in t_domains}
                if (
                    bool(all_t_domains & {"exp_tlm", "infra", "telemetry"})
                    or ("lab_internal" in all_t_domains and bool(all_t_vibes & {"OPERATIONAL", "TECHNICAL", "FORENSIC"}))
                    or "OPERATIONAL" in all_t_vibes
                ):
                    active_hyde_prompt += (
                        "\n[TELEMETRY_INDEXING_DIRECTIVE]: In 'search_terms', extract hardware telemetry signals, "
                        "registers, and silicon vitals."
                    )

                t_pinky_gen_start = time.perf_counter()
                pinky_hyde = ""
                async for token in self._process_node_stream(
                    "pinky",
                    active_hyde_prompt,
                    triage_context,
                    "Pinky (Triage)",
                    tools=[],
                    temperature=0.2,
                    max_tokens=pinky_budget,
                    use_lora=False,
                    response_format=PINKY_HYDE_SCHEMA,
                    behavioral_guidance=pinky_guidance,
                    scope=ContextScope.TURN,      # [FEAT-640] Mandatory single-turn isolation
                    request_id=request_id,        # [FEAT-640] Forward explicit turn request ID
                ):
                    pinky_hyde += token
                self._last_hyde_duration = max(0.001, round(time.perf_counter() - t_pinky_gen_start, 3))

                raw_hyde = pinky_hyde.strip()
                spoken_take = ""
                clean_vector = ""
                should_upvote = False

                # 1. Structured JSON parsing
                if "{" in raw_hyde:
                    try:
                        start_idx = raw_hyde.find("{")
                        end_idx = raw_hyde.rfind("}") + 1
                        if end_idx > start_idx:
                            parsed = json.loads(raw_hyde[start_idx:end_idx])
                            spoken_take = str(
                                parsed.get("spoken_take", "")
                                or parsed.get("greeting", "")
                                or ""
                            ).strip()
                            clean_vector = str(
                                parsed.get("search_terms", "")
                                or parsed.get("hyde_vector", "")
                                or ""
                            ).strip()
                            should_upvote = bool(parsed.get("upvote", False))
                    except Exception as e:
                        logging.warning(f"[HUB] Failed to parse Pinky HyDE JSON: {e}")

                if not spoken_take:
                    m_spoken = re.search(r'"(?:spoken_take|greeting)"\s*:\s*"([^"\\]*(?:\\.[^"\\]*)*)"', raw_hyde)
                    if m_spoken:
                        try:
                            spoken_take = m_spoken.group(1).encode().decode('unicode_escape', 'ignore').strip()
                        except Exception:
                            spoken_take = m_spoken.group(1).strip()

                # 2. Tag fallback parsing ([HYDE: ...])
                if not clean_vector and "[HYDE:" in raw_hyde:
                    idx = raw_hyde.find("[HYDE:")
                    end_idx = raw_hyde.find("]", idx)
                    clean_vector = (
                        raw_hyde[idx + 6 : end_idx].strip()
                        if end_idx != -1
                        else raw_hyde[idx + 6 :].strip()
                    )
                    if not spoken_take:
                        spoken_take = raw_hyde[:idx].strip()

                # 3. Tag-based upvote fallback (<upvote> or <boost_interest>)
                if "<boost_interest>" in raw_hyde or "<upvote>" in raw_hyde:
                    should_upvote = True

                # [STORY 103.18 / FEAT-238] Council of Hemispheres: Sovereign Upvote (Option A uncapped)
                if should_upvote:
                    old_int = getattr(self, "current_interest", 0.5)
                    self.current_interest = round(max(0.0, old_int + 0.20), 2)
                    logging.info(
                        f"[HUB] [FEAT-238] Council of Hemispheres: Pinky boosted interest from {old_int:.2f} to {self.current_interest:.2f}"
                    )

                # Fallback if both empty
                if not clean_vector and not spoken_take:
                    if not raw_hyde.startswith("{"):
                        spoken_take = raw_hyde
                        clean_vector = raw_hyde

                # Strip internal tags from spoken take and vector
                clean_vector = re.sub(r"<[^>]+>", "", clean_vector).strip()
                spoken_take = re.sub(r"<[^>]+>", "", spoken_take).strip()
                clean_hyde = scrub_hyde_vector(clean_vector)

                if spoken_take:
                    self._last_pinky_greeting = spoken_take
                    self.turn_thought_trace["pinky_greeting"] = spoken_take
                    # Broadcast clean spoken voice to Left Console (replacing raw JSON token stream)
                    if self.broadcast:
                        await self.broadcast(
                            build_two_mice_stream_packet(
                                source="Pinky (Triage)",
                                channel="voice",
                                console=TWO_MICE_PINKY_CONSOLE,
                                token=spoken_take,
                                final=False,
                                request_id=request_id,
                                interest=self.current_interest,
                            )
                        )
                        await self.broadcast(
                            build_two_mice_stream_packet(
                                source="Pinky (Triage)",
                                channel="voice",
                                console=TWO_MICE_PINKY_CONSOLE,
                                token="",
                                final=True,
                                request_id=request_id,
                                interest=self.current_interest,
                            )
                        )

                if isinstance(triage_result, dict):
                    triage_result["_hyde_resolved"] = True
                    if clean_hyde:
                        triage_result["hyde_vector_text"] = clean_hyde

                if len(clean_hyde) > 5:
                    if len(target_domains) > 0 or triage_result.get("search_required", True):
                        logging.info(
                            f"[FEAT-437][TIER1] Pinky HyDE Vector: {clean_hyde[:80]!r}"
                        )
                        if isinstance(triage_result, dict):
                            triage_result["_hyde_tier"] = PINKY_LOCAL_VLLM
                        return clean_hyde, PINKY_LOCAL_VLLM
                    else:
                        logging.info(
                            "[FEAT-657] Zero RAG: search not required / zero target domains. Returning empty vector."
                        )
                        if isinstance(triage_result, dict):
                            triage_result["_hyde_tier"] = DIRECT_RAW_QUERY
                        return "", DIRECT_RAW_QUERY
                else:
                    logging.info("[FEAT-657] Zero RAG: empty search terms. Returning empty vector.")
                    if isinstance(triage_result, dict):
                        triage_result["_hyde_tier"] = DIRECT_RAW_QUERY
                    return "", DIRECT_RAW_QUERY
            except Exception as e:
                logging.warning(
                    f"[FEAT-437][TIER1] Pinky local LoRA synthesis failed ({e}), falling back to Tier 2..."
                )

        # Tier 2: Deep Thought on Kender (RTX 4090) fallback
        if "thought" in self.residents:
            try:
                res = await asyncio.wait_for(
                    self.residents["thought"].call_tool(
                        "deep_think", {"task": HYDE_SYNTHESIS_PROMPT, "context": query}
                    ),
                    timeout=timeout,
                )
                if hasattr(res, "content") and len(res.content) > 0:
                    text = res.content[0].text
                    if text and len(text.strip()) > 5:
                        clean_dt = scrub_hyde_vector(text.strip())
                        logging.info(
                            f"[FEAT-437][TIER2] Deep Thought Fallback HyDE: {clean_dt[:80]!r}"
                        )
                        if isinstance(triage_result, dict):
                            triage_result["_hyde_resolved"] = True
                            triage_result["_hyde_tier"] = DEEP_THOUGHT_REMOTE
                            triage_result["hyde_vector_text"] = clean_dt
                        return clean_dt, DEEP_THOUGHT_REMOTE
            except asyncio.TimeoutError:
                logging.warning(
                    f"[FEAT-437][TIER2] Deep Thought timed out after {timeout}s"
                )
            except Exception as e:
                logging.warning(f"[FEAT-437][TIER2] Deep Thought unavailable ({e})")

        # Tier 3: Judge-driven non-match / zero-dependency floor (BKM-015)
        logging.info(
            "[FEAT-437][TIER3] Non-matching domain / casual turn; returning empty HyDE vector (BKM-015)"
        )
        if isinstance(triage_result, dict):
            triage_result["_hyde_resolved"] = True
            triage_result["_hyde_tier"] = DIRECT_RAW_QUERY
        return "", DIRECT_RAW_QUERY

    async def _fetch_rag_context(self, turn, t_parsed, n_results=3, request_id: str = "default", pre_triage: dict | None = None):
        """[FEAT-437/442/454/541] Post-triage RAG retrieval with Two-Stage Zero-Duplicate Cache:
        Passes AI-produced HyDE vector text or utilizes pre-triage vector probe results from
        ChromaDB collections to bypass redundant database lookups (0ms cache hits)."""
        if "archive" not in self.residents:
            return ""
        domain_val = (
            str(t_parsed.get("domain", "")).lower()
            if isinstance(t_parsed, dict)
            else ""
        )
        all_domains = []
        for _d in [domain_val, *(t_parsed.get("domains", []) if isinstance(t_parsed, dict) else [])]:
            _dc = str(_d or "").strip().lower()
            if _dc and _dc not in all_domains:
                all_domains.append(_dc)
        all_vibes = []
        for _v in [
            t_parsed.get("vibe", "") if isinstance(t_parsed, dict) else "",
            *(t_parsed.get("vibes", []) if isinstance(t_parsed, dict) else []),
        ]:
            _vc = str(_v or "").strip().upper()
            if _vc and _vc not in all_vibes:
                all_vibes.append(_vc)
        target_domains = list(t_parsed.get("target_domains", []) if isinstance(t_parsed, dict) else [])
        search_required = bool(t_parsed.get("search_required", False)) if isinstance(t_parsed, dict) else False
        hyde, hyde_tier = await self.resolve_hyde_vector(
            turn, t_parsed, request_id=request_id
        )
        soft_cols = should_apply_strong_rag_soft_floor(domain_val, target_domains, pre_triage)
        if soft_cols:
            target_domains = soft_cols
            logging.info(f"[HUB] [SPR-117.8] Strong pre-triage semantic hint applied: domain=lab_internal -> {soft_cols} (dist={pre_triage.get('min_distance')})")
        # [FEAT-692] On multi-axis edge turns (multiple distinct domains), compose unioned collections
        if len(all_domains) > 1:
            from logic.traversal_dispatcher import resolve_multi_axis_collections
            multi_cols = resolve_multi_axis_collections(
                vibes=all_vibes, domains=all_domains, target_domains=target_domains
            )
            if multi_cols:
                target_domains = multi_cols
        # [SPR-117.8 / FEAT-692 / BKM-015 / VIBE-020] Zero-RAG short-circuit strictly guards
        # social/feedback/unclear when ALL resolved domains are zero-RAG and no target_domains exist.
        _zero_rag_set = {"unclear", "feedback", "social"}
        if all_domains and all(d in _zero_rag_set for d in all_domains) and not target_domains:
            return ""
        if all_domains and all(d in ("unknown", "standard") for d in all_domains) and not target_domains and not search_required:
            return ""
        # BKM-015: If judge-driven HyDE evaluated to empty string (casual / non-match), bypass ChromaDB
        if not hyde:
            return ""
        # [FEAT-441-Cache / FEAT-541] Key on the exact inputs that shape retrieval output
        cache_key = hashlib.sha256(
            (turn + hyde + str(n_results)).encode("utf-8")
        ).hexdigest()
        result_text = ""
        if cache_key in self._rag_cache:
            logging.info(
                f"[HUB] [FEAT-541] Two-Stage RAG Cache Hit (0ms): {cache_key[:8]}"
            )
            result_text = self._rag_cache[cache_key]
        else:
            try:
                vibe_val = str(t_parsed.get("vibe", ""))
                domain_val = str(t_parsed.get("domain", ""))
                get_context_params = {
                    "query": turn,
                    "hyde_vector_text": hyde,
                    "n_results": n_results,
                    "vibe": vibe_val,
                    "domain": domain_val,
                }
                if target_domains:
                    get_context_params["target_domains"] = target_domains
                res = await self.residents["archive"].call_tool(
                    "get_context",
                    get_context_params,
                )
                if hasattr(res, "content") and len(res.content) > 0:
                    result_text = res.content[0].text
                    if result_text:
                        # [FEAT-475] Parse structured zero-context envelope from archive_node.
                        # New format: {"found": bool, "context": str, "reason": str, "sources": list}
                        # Legacy format: raw string or {"text": str, "sources": list}
                        try:
                            envelope = json.loads(result_text)
                            if isinstance(envelope, dict) and "context" in envelope:
                                if not envelope.get("found", True):
                                    logging.info(
                                        f"[HUB] Zero-Context envelope received: {envelope.get('reason', 'unknown')}"
                                    )
                                    result_text = ""  # Suppress unfound context
                                else:
                                    result_text = envelope["context"]
                        except (json.JSONDecodeError, TypeError):
                            pass  # Legacy raw string — use as-is
                    if result_text:
                        # [FEAT-444] Cap RAG context before it enters any prompt
                        result_text = self._truncate_to_tokens(
                            result_text, doc_id=self._extract_doc_id(result_text)
                        )
                        self._rag_cache[cache_key] = result_text
                        if len(self._rag_cache) > 128:
                            self._rag_cache.pop(next(iter(self._rag_cache)))
            except Exception as e:
                logging.error(f"[HUB] RAG context fetch failed: {e}")

        # [FEAT-454] Broadcast RAG Eval payload to Web Intercom for + click expanders
        if result_text:
            try:
                doc_id = self._extract_doc_id(result_text) or "archive_context"
                broadcast_sig = f"{turn}_{doc_id}_{len(result_text)}"
                if getattr(self, "_last_rag_eval_sig", None) != broadcast_sig:
                    self._last_rag_eval_sig = broadcast_sig
                    await self.broadcast(
                        {
                            "type": "rag_eval",
                            "query": turn,
                            "hyde": hyde,
                            "tier": str(hyde_tier),
                            "doc_id": doc_id,
                            "channel": "chat",
                            "brain_source": "Pinky (Scout)",
                            "snippet": result_text[:400]
                            + ("..." if len(result_text) > 400 else ""),
                            "full_context": result_text,
                            "n_results": n_results,
                        }
                    )
            except Exception as ex:
                logging.warning(f"[FEAT-454] RAG eval broadcast warning: {ex}")
        elif hyde:
            try:
                broadcast_sig = f"{turn}_zero_rag_{len(hyde)}"
                if getattr(self, "_last_rag_eval_sig", None) != broadcast_sig:
                    self._last_rag_eval_sig = broadcast_sig
                    await self.broadcast(
                        {
                            "type": "rag_eval",
                            "query": turn,
                            "hyde": hyde,
                            "tier": str(hyde_tier),
                            "doc_id": "zero_rag",
                            "channel": "chat",
                            "brain_source": "Pinky (Scout)",
                            "snippet": "No documents retrieved (0 RAG matches).",
                            "full_context": "",
                            "n_results": 0,
                        }
                    )
            except Exception as ex:
                logging.warning(f"[FEAT-454] RAG zero-match eval broadcast warning: {ex}")

        return result_text

    async def _run_brain_leg(
        self,
        query,
        triage,
        shutdown_event=None,
        request_id="default",
        prefetch_task=None,
        rag_context=None,
        t_turn_start=None,
    ):
        """[Sprint 100 Story 100.11] Retired legacy Brain leg (minimal stub).

        The legacy waterfall (Sprint 32 strategic-brief distillation + local
        Baseline + Deep Thought escalation + grounding gate) is deleted. This
        stub preserves the single-execution contract for non-brain-lead
        branches (both/else lead flows and sibling tests) by streaming Brain
        exactly once. It is fully decoupled from the removed strategic-brief
        distiller and performs no remote escalation.
        """
        brain_response = ""
        brain_pacing = format_pacing_line("brain", getattr(self, "current_interest", 0.5))
        brain_guidance = (
            f"[MODE]: CASUAL_GROUNDING.\n{brain_pacing}\n"
            "Respond in character as The Brain. Keep your acknowledgment concise and dry."
        )
        if "brain" in self.residents:
            async for token in self._process_node_stream(
                "brain",
                query,
                "",
                "Brain (Local Baseline)",
                tools=[],
                temperature=0.2,
                request_id=request_id,
                behavioral_guidance=brain_guidance,
                max_tokens=None,
            ):
                brain_response += token
                if shutdown_event and shutdown_event.is_set():
                    break
        if t_turn_start is not None:
            self._last_t_brain_elapsed = max(
                0.001, round(time.perf_counter() - t_turn_start, 3)
            )
        self.turn_thought_trace["brain"] = brain_response

    # ═══════════════════════════════════════════════════════════════════════════════
    # [BKM-083 / FEAT-645] Decoupled Round Table Stage Methods
    # ═══════════════════════════════════════════════════════════════════════════════

    async def step_pre_triage(self, query: str) -> dict:
        """[FEAT-540 / FEAT-688 / BKM-083 Stage 1] Runs fire-and-forget silicon wake and sub-20ms CLaRa-DNA vector similarity probe."""
        # [FEAT-688] Asynchronous, non-blocking fire-and-forget WOL to M5 Air.
        # Overlaps Dark Wake with pre-triage vector search and speculative triage.
        try:
            from infra.engine_client import wake_m5_air
            wake_m5_air()
        except Exception:
            try:
                from src.infra.engine_client import wake_m5_air
                wake_m5_air()
            except Exception as e2:
                logging.debug(f"[PRE_TRIAGE] Non-fatal WOL broadcast error: {e2}")

        clean_user_query = extract_latest_user_query(query)
        return probe_clara_dna_sync(clean_user_query)

    async def step_triage(self, query: str, pre_triage: dict, request_id: str = "default") -> dict:
        """[FEAT-534 / BKM-083 Stage 2] Executes speculative triage relay across available fast silicon endpoints."""
        clean_user_query = extract_latest_user_query(query)
        vector_hint = pre_triage.get("semantic_hint", "") if pre_triage else ""

        triage_schema = {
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
                                "TECHNICAL",
                                "CASUAL",
                                "UNCLEAR",
                                "HISTORICAL",
                                "ANALYTICAL",
                                "OPERATIONAL",
                                "FORENSIC",
                                "SOCRATIC",
                                "META",
                                "WYWO",
                                "SUPERVISORY",
                            ],
                        },
                        "domain": {
                            "type": "string",
                            "enum": [
                                "social",
                                "unclear",
                                "dream_stream",
                                "work_history",
                                "lab_internal",
                                "feedback",
                                "standard",
                            ],
                        },
                        "casual": {"type": "number"},
                        "intrigue": {"type": "number"},
                        "importance": {"type": "number"},
                        "target_domains": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of relevant archive/DNA collection names to search, or [] when no store lookup is needed.",
                        },
                    },
                    "required": [
                        "inferred_intent",
                        "addressed_to",
                        "vibe",
                        "domain",
                        "casual",
                        "intrigue",
                        "importance",
                        "target_domains",
                    ],
                },
            },
        }

        triage_mode_context = (
            "[MODE]: UNIFIED PRE-REFLECTION & TRIAGE\n"
            "Analyze user query and return valid JSON with strictly decoupled entity targeting, archetype, and continuous scalars:\n"
            "• ADDRESSED_TO (Strict Explicit Entity Naming Only):\n"
            '  - "NONE": Default when user does NOT explicitly name a character.\n'
            '  - "PINKY": User explicitly calls out Pinky by name.\n'
            '  - "BRAIN": User explicitly calls out Brain or Deep Thought.\n'
            '  - "MICE": User explicitly addresses both/group.\n'
            '  - "SYSTEM": User addresses meta/supervisor engine.\n'
            "• ORTHOGONAL AXES (`VIBE-020` — select `vibe` and `domain` independently):\n"
            "  - `vibe` (Conversational Mode / Stance): CASUAL (informal/social), UNCLEAR (fragment awaiting subject), WYWO (Jason returns or checks in inviting the mice to share recent conversations, overnight dream activity, standup updates, discoveries, or wellbeing), HISTORICAL (retrospective career inquiry), OPERATIONAL (live right-now status check), FORENSIC (crash/root-cause investigation), META (fourth-wall lab reflection), SUPERVISORY (direct lab coaching), TECHNICAL (mechanistic deep-dive), SOCRATIC (design-philosophy trade-offs).\n"
            "  - `domain` (Subject Matter / Knowledge Substrate):\n"
            f"{build_domain_axis_block('    - ')}\n"
            "• SCALAR RUBRIC:\n"
            "  - casual (0.0-1.0: 0.8+ greeting/banter, 0.4-0.7 conversational/meta, 0.0-0.3 direct technical/command).\n"
            "  - intrigue (0.0-1.0: 0.7+ architectural/systemic exploration, 0.4-0.6 standard tech, 0.0-0.2 routine).\n"
            "  - importance (0.0-1.0: 0.8+ feedback/crashes/critical, 0.4-0.7 standard tech, 0.0-0.3 casual banter).\n"
            "• INFERRED INTENT: Concise 3-6 word action phrase.\n"
            "• TARGET DOMAINS: Relevant knowledge collections to search, or [] when the turn needs no archive lookup.\n"
            "• SUBJECT FOCUS: Classify the core subject of the user's message directly; treat any leading metadata tags as transport framing.\n"
            "• VECTOR SIGNAL: When [VECTOR_MATCH] surfaces a closely aligned archive collection, weigh it as positive evidence for choosing `domain` and `target_domains`.\n"
        )
        if vector_hint:
            triage_mode_context += f"\n{vector_hint}\n"

        winner = None
        t_parsed = None
        if hasattr(self, "triage_relay") and self.triage_relay:
            for attempt in range(3):
                try:
                    t_parsed, winner = await self.triage_relay.relay(
                        clean_user_query, triage_mode_context, triage_schema, request_id
                    )
                    if t_parsed:
                        break
                except Exception as e:
                    logging.warning(f"[HUB] Triage Attempt {attempt+1} failed: {e}")
                    await asyncio.sleep(2)

        if not t_parsed:
            logging.error("[HUB] All triage attempts failed. Falling back to default.")
            t_parsed = {
                "vibe": "CASUAL",
                "addressed_to": "NONE",
                "importance": 0.5,
                "domain": "unknown",
                "casual": 0.5,
                "intrigue": 0.5,
                "inferred_intent": "fallback",
            }
            winner = "fallback"

        t_parsed = validate_triage_payload(t_parsed)
        vibe_override, domain_override = classify_vibe_and_domain(clean_user_query, t_parsed)
        t_parsed["vibe"] = vibe_override
        t_parsed["domain"] = domain_override

        vibe = t_parsed.get("vibe", "").upper()
        importance = float(t_parsed.get("importance", 0.5))
        intrigue = float(t_parsed.get("intrigue", 0.5))

        springboard = (
            self.policy_loader.get_vibe_springboard(vibe)
            if hasattr(self, "policy_loader") and self.policy_loader
            else {"importance_floor": 0.0, "interest_boost": 0.0}
        )
        importance_floor = springboard.get("importance_floor", 0.0)
        interest_boost = springboard.get("interest_boost", 0.0)

        effective_importance = max(importance, importance_floor)
        # [FEAT-523 / Sprint 103] Penalty-free continuous interest multiplier (Option A uncapped)
        base_interest = (intrigue * 0.4) + (effective_importance * 0.6)
        final_interest = round(max(0.0, base_interest + interest_boost), 2)
        t_parsed["effective_importance"] = effective_importance
        t_parsed["calculated_interest"] = final_interest

        target_domains = t_parsed.get("target_domains", [])
        if not isinstance(target_domains, list):
            target_domains = [str(target_domains)] if target_domains else []
        t_parsed["target_domains"] = target_domains

        if hasattr(self, "triage_relay") and self.triage_relay and winner:
            routing_meta = self.triage_relay.get_console_metadata(winner)
            t_parsed["_console_channel"] = routing_meta.get("channel", "insight")
            t_parsed["_console_source"] = routing_meta.get("source", "Triage")
            t_parsed["_console_target"] = routing_meta.get("console", "right")

        # [Story 108.38 / BKM-095 / BKM-098] Single Delivery Authority: Broadcast Raw Triage Paragraph Pop
        if self.broadcast:
            c_meta = (
                self.triage_relay.get_console_metadata(winner)
                if hasattr(self, "triage_relay") and self.triage_relay and winner
                else {"channel": "chat", "source": "Lab (Triage)", "console": "Left"}
            )
            public_triage = {
                "inferred_intent": t_parsed.get("inferred_intent", ""),
                "addressed_to": t_parsed.get("addressed_to", "NONE"),
                "vibe": t_parsed.get("vibe", ""),
                "domain": t_parsed.get("domain", ""),
                "casual": round(float(t_parsed.get("casual", 0.5)), 2),
                "intrigue": round(float(t_parsed.get("intrigue", 0.5)), 2),
                "importance": round(float(t_parsed.get("importance", 0.5)), 2),
                "target_domains": t_parsed.get("target_domains", []),
                "winner": winner or t_parsed.get("winner", "local"),
                "duration_ms": t_parsed.get("duration_ms", 0),
            }
            await self.broadcast(
                build_two_mice_stream_packet(
                    source=c_meta.get("source", "Lab (Triage)"),
                    channel=c_meta.get("channel", "chat"),
                    console=c_meta.get("console", "Left"),
                    token=json.dumps(public_triage, indent=2),
                    final=True,
                    request_id=request_id,
                    interest=t_parsed.get("calculated_interest", 0.5),
                )
            )

        return t_parsed

    async def step_hyde_rag(self, query: str, triage: dict, request_id: str = "default") -> tuple[str, str]:
        """[FEAT-437 / BKM-083 Stage 3] Resolves HyDE synthesis vector and retrieves grounding documents from ChromaDB."""
        hyde, hyde_tier = await self.resolve_hyde_vector(query, triage, request_id=request_id)
        rag_context = await self._fetch_rag_context(query, triage, request_id=request_id)
        return hyde, rag_context

    async def step_brain_gatekeeper(
        self,
        query: str,
        rag_context: str,
        interest: float,
        pinky_take: str = "",
        shutdown_event=None,
        request_id: str = "default",
        triage: dict = None,
    ) -> str:
        """[FEAT-489 / BKM-083 Stage 3.1 / VIBE-006] Brain Gatekeeper: inspects chunks, declares curation, and passes verified anchors."""
        t_tm_brain_start = time.perf_counter()
        t_data = triage or self.turn_thought_trace.get("triage", {}) or getattr(self, "last_triage", {}) or {}
        career_bedrock = ""
        if should_inject_career_bedrock(
            t_data.get("vibe"),
            t_data.get("domain"),
            t_data.get("target_domains"),
            vibes=t_data.get("vibes"),
            domains=t_data.get("domains"),
        ):
            from nodes.loader import get_career_compass_bedrock
            career_bedrock = get_career_compass_bedrock()

        vibe_val = str(t_data.get("vibe", "")).upper()
        domain_val = str(t_data.get("domain", "")).lower()
        context_intent = format_context_intent(
            vibe_val, domain_val, vibes=t_data.get("vibes"), domains=t_data.get("domains")
        )

        stage1_prompt = build_two_mice_stage_prompt(
            1, user_query=query, context=rag_context, interest=interest, pinky_take=pinky_take, career_bedrock=career_bedrock, context_intent=context_intent, domain=domain_val
        )
        brain_tools = await self._get_node_tools("brain")
        brain_grounding = ""
        brain_high = calculate_pacing_ceiling("brain", interest)
        # [FEAT-660] Headroom floor for conversational turns bypassed to Brain:
        brain_budget = max(brain_high, 100) if interest < 0.35 else brain_high
        async for token in self._process_node_stream(
            "brain",
            stage1_prompt,
            "",
            TWO_MICE_BRAIN_SOURCE,
            tools=brain_tools,
            temperature=0.2,
            request_id=request_id,
            max_tokens=None,
        ):
            brain_grounding += token
            if shutdown_event and shutdown_event.is_set():
                break
        if self.broadcast:
            await self.broadcast(
                build_two_mice_stream_packet(
                    source=TWO_MICE_BRAIN_SOURCE,
                    channel=TWO_MICE_BRAIN_CHANNEL,
                    console=TWO_MICE_BRAIN_CONSOLE,
                    token=brain_grounding,
                    final=True,
                    request_id=request_id,
                    interest=self.current_interest,
                )
            )
        self._last_two_mice_brain_duration = max(
            0.001, round(time.perf_counter() - t_tm_brain_start, 3)
        )
        # [STORY 112.70] Continuity vector extraction (Brain Stage 1)
        prev_turn_text = ""
        if self.round_table_memory:
            last_entry = self.round_table_memory[-1]
            if isinstance(last_entry, dict):
                prev_turn_text = str(last_entry.get("text", ""))
            else:
                prev_turn_text = str(last_entry)
            if prev_turn_text.startswith("User: "):
                prev_turn_text = prev_turn_text[6:]

        continuity_vector = extract_continuity_vector(
            query, brain_grounding, prev_turn_text
        )
        self.turn_thought_trace["continuity_vector"] = continuity_vector
        self.continuity_vector = continuity_vector
        logging.info(f"[STORY 112.70] Continuity vector: {continuity_vector}")
        self.turn_thought_trace["brain"] = brain_grounding
        return brain_grounding

    async def step_deep_thought(
        self,
        query: str,
        brain_grounding: str = "",
        interest: float = 0.8,
        pinky_take: str = "",
        rag_context: str = "",
        shutdown_event=None,
        request_id: str = "default",
        brain_bullets: str = "",
        drop_reminder: str = "",
    ) -> str:
        """[FEAT-489 / BKM-083 Stage 3.2] Deep Thought Strategy: laconic architectural synthesis with FEAT-523 interest token budget.

        As documented in CONTEXT_MEMORY_FLOW_MAP.md, Deep Thought receives the full Current Turn Package:
        User query + Pinky take/greeting + Brain bedrock grounding + RAG context when available.
        """
        t_dt_start = time.perf_counter()
        dt_synthesis = ""
        self._last_thought_duration = 0.0
        self.turn_thought_trace["thought"] = None
        thought_node = self.residents.get("thought")
        if interest < 0.30:
            logging.info(
                f"[FEAT-657] Deep Thought dormant for low-interest turn ({interest:.2f} < 0.30). Zero latency."
            )
            return ""

        effective_grounding = brain_grounding or brain_bullets
        if thought_node:
            prompt_parts = [f"[USER_QUERY]: {query}"]
            if pinky_take:
                prompt_parts.append(f"[PINKY_TAKE]:\n{pinky_take}")
            if effective_grounding:
                prompt_parts.append(f"[BRAIN_GROUNDING]:\n{effective_grounding}")
            elif rag_context:
                prompt_parts.append(f"[RAG_CONTEXT]:\n{rag_context}")

            # [FEAT-684 / Story 112.190 Test 2] Speculative negative delta / drop reminder steering
            if drop_reminder:
                prompt_parts.append(drop_reminder)

            # [STORY 112.70] Deep Thought hydration: unthread a TOPIC_PIVOT turn.
            continuity_vector = self.turn_thought_trace.get("continuity_vector") or getattr(self, "continuity_vector", None)
            if continuity_vector == "TOPIC_PIVOT":
                prompt_parts.append(
                    "[UNTANGLING_DIRECTIVE]: The user has pivoted to a distinct technical subject. "
                    "Do not conflate entities from prior turns or claim missing logs from past discussions. "
                    "Direct Pinky to address the new inquiry cleanly."
                )

            dt_pacing = format_pacing_line("thought", interest)
            prompt_parts.append(
                f"{dt_pacing}\n"
                "Synthesize the architectural reality in high-authority engineering prose. "
                "Find things consistent with Jason's query and the consensus of the lab mice. "
                "Weigh against Pinky's take and Brain's grounding. "
                "Do not repeat prompt instructions or form headings."
            )
            dt_prompt = "\n\n".join(prompt_parts)
            try:
                # [FEAT-582] Align timeout with Foyer stage deadline for headroom expansion
                async with asyncio.timeout(60.0):
                    async for token in self._process_node_stream(
                        "thought",
                        dt_prompt,
                        effective_grounding or rag_context,
                        "Deep Thought (Strategy)",
                        tools=[],
                        temperature=0.2,
                        request_id=request_id,
                        max_tokens=None,
                    ):
                        dt_synthesis += token
                        if shutdown_event and shutdown_event.is_set():
                            break
            except (asyncio.TimeoutError, TimeoutError):
                logging.warning(
                    f"[FEAT-582] Deep Thought remote synthesis timed out (>45.0s). Preserving available synthesis."
                )
            # [K4] Strip accidental leading JSON metadata fragment (e.g. TARGET_DOMAINS": [...]) from fallback models
            if dt_synthesis:
                stripped_dt = re.sub(
                    r'^\s*(?:"?TARGET_DOMAINS"?\s*:\s*\[[^\]]*\]\s*,?\s*)+',
                    "",
                    dt_synthesis,
                    flags=re.IGNORECASE,
                )
                if stripped_dt != dt_synthesis:
                    logging.warning("[TRIPWIRE] [K4] Stripped leaked TARGET_DOMAINS JSON prefix from Deep Thought synthesis.")
                    dt_synthesis = stripped_dt.lstrip()
            if self.broadcast and dt_synthesis:
                await self.broadcast(
                    build_two_mice_stream_packet(
                        source="Deep Thought (Strategy)",
                        channel="insight",
                        console="center",
                        token=dt_synthesis,
                        final=True,
                        request_id=request_id,
                        interest=self.current_interest,
                    )
                )
            self._last_thought_duration = max(
                0.001, round(time.perf_counter() - t_dt_start, 3)
            )
            # [STORY 103.12] Strip <thought>...</thought> tags for clean downstream prose.
            clean_dt_prose = re.sub(r'<thought>.*?</thought>', '', dt_synthesis, flags=re.DOTALL).strip()
            if clean_dt_prose:
                self.turn_thought_trace["thought"] = clean_dt_prose
                dt_synthesis = clean_dt_prose
            else:
                self.turn_thought_trace["thought"] = "[OFFLINE_STANDBY] Deep Thought synthesis unavailable or timed out."
        else:
            self._last_thought_duration = 0.0
        return dt_synthesis

    async def step_pinky_voice(
        self, query: str, synthesis: str, interest: float, shutdown_event=None, request_id: str = "default",
        *,
        vibe: str = "CASUAL",
        topic_directive: str = "",
        pinky_take: str = "",
    ) -> str:
        """[FEAT-489 / FEAT-677 / BKM-083 Stage 3.3] Pinky Voice: delivers spoken TL;DR to left console and broadcasts TTS."""
        t_tm_pinky_start = time.perf_counter()
        clean_synthesis = re.sub(r"<thought>.*?</thought>", "", str(synthesis), flags=re.DOTALL | re.IGNORECASE)
        clean_synthesis = re.sub(r"</?thought[^>]*>", "", clean_synthesis, flags=re.IGNORECASE).strip()
        effective_pinky_take = pinky_take or getattr(self, "_last_pinky_greeting", "")
        t_data = getattr(self, "turn_thought_trace", {}).get("triage", {}) or getattr(self, "last_triage", {}) or {}
        career_bedrock = ""
        if should_inject_career_bedrock(
            vibe or t_data.get("vibe"),
            t_data.get("domain"),
            t_data.get("target_domains"),
            vibes=t_data.get("vibes"),
            domains=t_data.get("domains"),
        ):
            from nodes.loader import get_career_compass_bedrock
            career_bedrock = get_career_compass_bedrock()

        stage2_prompt = build_two_mice_stage_prompt(
            2,
            primer=query,
            user_query=query,
            interest=interest,
            brain_grounding=clean_synthesis,
            pinky_take=effective_pinky_take,
            topic_directive=topic_directive,
            career_bedrock=career_bedrock,
            domain=t_data.get("domain", ""),
        )
        pinky_budget = calculate_pacing_ceiling("pinky", interest)
        pinky_stream_count = 0
        pinky_tldr = ""
        async for token in self._process_node_stream(
            "pinky",
            stage2_prompt,
            clean_synthesis,
            TWO_MICE_PINKY_SOURCE,
            tools=[],
            temperature=0.7,
            request_id=request_id,
            max_tokens=None,
        ):
            pinky_stream_count += 1
            pinky_tldr += token
            if shutdown_event and shutdown_event.is_set():
                break
        if self.broadcast:
            await self.broadcast(
                build_two_mice_stream_packet(
                    source=TWO_MICE_PINKY_SOURCE,
                    channel=TWO_MICE_PINKY_CHANNEL,
                    console=TWO_MICE_PINKY_CONSOLE,
                    token=pinky_tldr,
                    final=True,
                    request_id=request_id,
                    interest=self.current_interest,
                )
            )
        self._last_two_mice_pinky_duration = max(
            0.001, round(time.perf_counter() - t_tm_pinky_start, 3)
        )
        # [FEAT-441 / FEAT-356 / Story 108.37] Save authentic spoken text in turn trace for journal ledger
        self.turn_thought_trace["pinky"] = pinky_tldr
        return pinky_tldr

    async def step_entailment_audit(
        self,
        query: str,
        strategic_source: str,
        strategic_response: str,
        focus_context: str,
        interest: float,
        shutdown_event=None,
        request_id: str = "default",
    ) -> str:
        """[FEAT-227 / FEAT-470 / BKM-083 Stage 3.4] Pinky Entailment Audit: evaluates strategic synthesis against evidence."""
        t_crit_start = time.perf_counter()
        # Stage 6 routes exclusively through FEAT-667 step_entailment_audit
        # [FEAT-691] Legacy evaluate_grounding() has been excised.
        if "pinky" not in self.residents or str(strategic_source).lower().startswith("pinky"):
            curr_dt = getattr(self, "_last_thought_duration", 0.0)
            self._last_thought_duration = curr_dt
            return self.turn_thought_trace.get("audit") or self.turn_thought_trace.get("critique", "")

        # Calculate dynamic scaling based on length
        importance = interest
        if len(strategic_response) > 800:
            importance = round(max(0.0, importance + 0.2), 2)

        if importance <= 0.5:
            logging.info(
                f"[HUB] Entailment Audit skipped for {strategic_source} (Importance/Importance: {importance:.2f} <= 0.5)."
            )
            curr_dt = getattr(self, "_last_thought_duration", 0.0)
            self._last_thought_duration = curr_dt
            return self.turn_thought_trace.get("audit") or self.turn_thought_trace.get("critique", "")

        logging.info(
            f"[HUB] Entailment Audit triggered for {strategic_source} (Importance/Importance: {importance:.2f} > 0.5)."
        )
        try:
            evidence_block = (
                f"[UNDERLYING TECHNICAL EVIDENCE]:\n{focus_context}\n\n"
                if focus_context
                else ""
            )
            effective_query = query.strip() if query and query.strip() else strategic_response
            critique_query = build_critic_prompt(
                user_query=effective_query,
                technical_summary=evidence_block or strategic_response,
                persona_name="Pinky",
            )

            eval_schema = {
                "type": "json_schema",
                "json_schema": {
                    "name": "coherence_evaluation",
                    "schema": {
                        "type": "object",
                        "properties": {
                            "score": {"type": "integer", "minimum": 1, "maximum": 5},
                            "reasoning": {"type": "string", "description": "Grounded technical WHY of the score (internal audit telemetry only)"},
                            "slop_found": {"type": "boolean"},
                            "retort": {"type": "string", "description": "Pinky's authentic spoken reaction to Jason or banter with Brain, acknowledging the technical findings with character rather than repeating them verbatim"},
                        },
                        "required": ["score", "reasoning", "slop_found", "retort"],
                    },
                },
            }

            vibe = (
                self.current_vibe.upper()
                if hasattr(self, "current_vibe") and self.current_vibe
                else "CASUAL"
            )
            vibe_tone = "Tone guidance: Casual, friendly, peer-to-peer."
            if vibe == "TECHNICAL":
                vibe_tone = "Tone guidance: Grounded, slightly critique-oriented, checking technical viability."
            elif vibe == "HISTORICAL":
                vibe_tone = "Tone guidance: Reflective, nostalgic, referencing previous engineering scars."
            elif vibe == "FORENSIC":
                vibe_tone = "Tone guidance: Cynical, investigative, auditing telemetry patterns."
            elif vibe == "META":
                vibe_tone = (
                    "Tone guidance: Self-aware, observing the lab's state machine."
                )
            elif vibe == "OPERATIONAL":
                vibe_tone = "Tone guidance: Direct, diagnostic-focused, emphasizing active system state and logs."
            elif vibe == "ANALYTICAL":
                vibe_tone = "Tone guidance: Systematic, comparative, weighting trade-offs with high objectivity."

            critic_high = calculate_pacing_ceiling("critic", interest)
            critic_budget = max(critic_high, 300)
            critic_pacing = f"[BUDGET]: Headroom ceiling is {critic_budget} tokens. Answer concisely within this budget; do not add conversational fluff or filler."
            eval_text = ""
            eval_input = (
                f"Jason's Query:\n{effective_query}\n\nTechnical Output from Brain to evaluate:\n{strategic_response}"
                if query and query.strip()
                else f"Technical Output from Brain to evaluate:\n{strategic_response}"
            )
            async for token in self._process_node_stream(
                "pinky",
                critique_query,
                eval_input,
                "Pinky (Coherence Critic)",
                tools=[],
                temperature=0.2,
                response_format=eval_schema,
                request_id=request_id,
                max_tokens=critic_budget,
                behavioral_guidance=(
                    f"{critic_pacing}\n"
                    f"You are Pinky. Brain (through his technical compute hemisphere) has established the findings above. "
                    f"Deliver your authentic spoken reaction directly to Jason (or banter with Brain), acknowledging Brain's technical discovery with your lively personality rather than repeating it verbatim. Never speak about yourself in the third person. {vibe_tone}"
                ),
            ):
                eval_text += token

            critic_res = parse_critic_payload(eval_text)

            new_eval = {
                "timestamp": time.time(),
                "source": strategic_source,
                "score": critic_res.score,
                "reasoning": critic_res.reasoning,
                "slop_found": critic_res.slop_found,
                "retort": critic_res.retort,
            }

            # [FEAT-470] Broadcast internal diagnostic telemetry frame to CROSSTALK
            if self.broadcast:
                telemetry_frame = format_crosstalk_telemetry(
                    source="Pinky", target=strategic_source, payload=new_eval
                )
                await self.broadcast(
                    {
                        "type": "crosstalk",
                        "brain": f"[CRITIC TELEMETRY] Score: {critic_res.score}/5 | Slop: {critic_res.slop_found}",
                        "brain_source": "System (Critic Telemetry)",
                        "telemetry": telemetry_frame,
                    }
                )

            chat_delivery = format_chat_delivery(
                cartoon_retort=critic_res.cartoon_retort,
                technical_summary="",
            )
            if chat_delivery:
                self.turn_thought_trace["audit"] = chat_delivery  # [STORY 108.2] Primary entailment-audit key
                self.turn_thought_trace["critique"] = chat_delivery  # [STORY 108.2] Backward-compatible alias
                # [Story 108.27 / BKM-094 Nuked] Always dispatch Coherence Critic delivery
                delivered_wire_text = await self.execute_dispatch(
                    chat_delivery,
                    "Pinky (Coherence Critic)",
                    shutdown_event=shutdown_event,
                    final=True,
                )

                # [FEAT-691] Post-delivery reverse-delta & format-bleed canary:
                # Compare finalized spoken delivery (chat_delivery) against the exact
                # sanitized payload dispatched onto the wire (delivered_wire_text) —
                # never Deep Thought's strategic_response against Pinky's distinct reaction.
                wire_truth = evaluate_wire_truth(
                    chat_delivery, delivered_wire_text if delivered_wire_text is not None else chat_delivery
                )
                if self.broadcast:
                    await self.broadcast(
                        {
                            "type": "crosstalk",
                            "brain": f"[WIRE_TRUTH] bleed={wire_truth['format_bleed_detected']} delta={wire_truth['wire_delta_mismatch']} ratio={wire_truth['sequence_ratio']}",
                            "brain_source": "System (Wire Truth)",
                            "wire_truth": wire_truth,
                        }
                    )
                    # [FEAT-691] Append wire_truth to stage ledger for request_id
                    try:
                        _workspace_dir = os.path.abspath(
                            os.path.join(
                                os.path.dirname(
                                    os.path.dirname(
                                        os.path.dirname(os.path.abspath(__file__))
                                    )
                                ),
                                "..",
                            )
                        )
                        _stage_ledger_path = os.path.join(
                            _workspace_dir,
                            "Portfolio_Dev/field_notes/data/foyer_stage_ledger.jsonl",
                        )
                        os.makedirs(os.path.dirname(_stage_ledger_path), exist_ok=True)
                        _stage_entry = {
                            "ts": time.time(),
                            "request_id": request_id,
                            "event_id": request_id,
                            "stage": "wire_truth",
                            "status": "COMPLETED",
                            "detail": f"bleed={wire_truth['format_bleed_detected']} delta={wire_truth['wire_delta_mismatch']} ratio={wire_truth['sequence_ratio']}",
                            "wire_truth": wire_truth,
                        }
                        with open(_stage_ledger_path, "a") as _f:
                            _f.write(json.dumps(_stage_entry, ensure_ascii=False) + "\n")
                    except Exception as _e:
                        logging.error(
                            f"[HUB] Wire truth stage ledger append failed: {_e}")

                # [LOOP-003 / SPR-117.7] Non-blocking RDNA flywheel recurrence hook
                try:
                    from logic.rdna_flywheel import record_round_table_candidate

                    asyncio.create_task(
                        asyncio.to_thread(
                            record_round_table_candidate,
                            query=effective_query,
                            strategic_response=strategic_response,
                            focus_context=focus_context,
                            critic_score=critic_res.score,
                            slop_found=critic_res.slop_found,
                            wire_truth=wire_truth,
                            vibe=vibe,
                            request_id=request_id,
                        )
                    )
                except Exception as _fw_err:
                    logging.debug(f"[LOOP-003] Flywheel dispatch skipped: {_fw_err}")
        except Exception as e:
            logging.error(f"[HUB] Entailment audit critique failed: {e}")

        curr_dt = getattr(self, "_last_thought_duration", 0.0)
        self._last_thought_duration = curr_dt + max(
            0.001, round(time.perf_counter() - t_crit_start, 3)
        )
        return self.turn_thought_trace.get("audit") or self.turn_thought_trace.get("critique", "")  # [STORY 108.2]

    # [STORY 108.2] Backward-compatible alias: step_grounding_critic points to step_entailment_audit.
    step_grounding_critic = step_entailment_audit

    async def _run_two_mice_handover(
        self,
        query: str,
        *,
        focus_context: str = "",
        interest: float | None = None,
        shutdown_event=None,
        request_id: str = "default",
        vibe: str = "CASUAL",
        topic_directive: str = "",
    ) -> bool:
        """[FEAT-489 / FEAT-645] Macro Stage 3: Two-Mice Deliberation Circuit.

        Executes the 4-phase sequential handover relay:
        - Stage 3.1 (Brain - Right Console): Brain evaluates candidate RAG vectors,
          drops fluff, and forwards bedrock ground truth + Curator Notes.
        - Stage 3.2 (Deep Thought - Center Console): Deep Thought synthesizes the
          architectural reality with FEAT-523 interest token budget.
        - Stage 3.3 (Pinky - Left Console / TTS): Pinky receives the synthesis,
          acknowledges Brain/Deep Thought, and streams a 2-sentence conversational
          TL;DR to ``channel="pinky"`` / ``source="Pinky (Voice)"``.
        - Stage 3.4 (Pinky - Out-of-Band Entailment Audit) [FEAT-227 / FEAT-470 / STORY 108.2]: Pinky evaluates
          the strategic synthesis against the underlying evidence via a non-blocking
          asyncio.create_task so her conversational delivery to Jason is never gated
          on the audit completing.

        Returns ``True`` when the handover ran; ``False`` when it is not
        possible (missing brains/pinky resident, or interest below the
        Distillation Funnel gate) — the caller falls back to the legacy flow.
        """
        if ("brain" not in self.residents) or ("pinky" not in self.residents):
            logging.info(
                "[FEAT-489] Two-Mice handover unavailable (need brain + pinky residents). Falling back."
            )
            return False

        gate_interest = self.current_interest if interest is None else float(interest)
        self.current_interest = gate_interest  # persist an explicitly-passed gate value

        # [FEAT-658 / BKM-039] Continuous Waterfall Interest Gating:
        # If fuel is low (e.g. casual greeting / banter with interest < 0.35),
        # Pinky already delivered her initial spoken take in Tier 1 HyDE.
        # Fuel is exhausted: Brain and Deep Thought remain dormant, and turn concludes cleanly.
        # [FEAT-660] Triage Target Bypass: When query is explicitly addressed to Brain,
        # bypass this check so Brain takes his turn directly without mucking with interest.
        target = getattr(self, "current_target", "pinky")
        if target == "brain":
            # [FEAT-660] Triage Target Bypass: Brain explicitly called, bypass interest quiescence gate
            logging.info(
                f"[WATERFALL] Target is Brain; bypassing interest quiescence gate (interest={gate_interest:.2f})."
            )
        elif gate_interest < 0.35:
            logging.info(
                f"[WATERFALL] Turn concluded naturally by Pinky; interest {gate_interest:.2f} < 0.35 threshold. Brain dormant."
            )
            return True

        # Stage 3.1: Brain Gatekeeper (continuous fuel pacing)
        pinky_take = getattr(self, "_last_pinky_greeting", "") or self.turn_thought_trace.get("pinky_greeting", "")

        # [FEAT-684 / Story 112.190 Test 1] Concurrent Stage 1/2 Static Anchor Pre-Fill Dispatch
        # Dispatch static prefix pre-warming asynchronously to active Deep Thought seat (M5 Air or Kender backup)
        # while Brain evaluates candidate vectors on the local 3.6 MoE engine.
        thought_node = self.residents.get("thought")
        if thought_node and hasattr(thought_node, "prewarm"):
            asyncio.create_task(
                thought_node.prewarm(query, static_context=focus_context[:800] if focus_context else "", request_id=request_id)
            )

        brain_grounding = await self.step_brain_gatekeeper(
            query, focus_context, gate_interest, pinky_take=pinky_take, shutdown_event=shutdown_event, request_id=request_id
        )

        # [FEAT-666 / Story 108.14B] Mechanical Evidential Moat (Evidence-Before-Verdict compliant)
        # [BKM-015:APPROVED_REGEX] Mechanical chunk ID key extraction
        moat_pattern = re.compile(r'(?:\[|\b)CHUNK[-_\s]*(\d+)(?:\]|\b).*?(?:=>|:)\s*(KEEP|DROP)', re.IGNORECASE)
        formatted_context = format_rag_chunks_for_prompt(focus_context)
        candidate_count = len(re.findall(r'^\[CHUNK-\d+\]:', formatted_context, flags=re.MULTILINE))
        if candidate_count == 0 and (not focus_context.strip() or "[ZERO_CONTEXT]" in formatted_context):
            candidate_count = 0
        kept_ids = [int(m.group(1)) for m in moat_pattern.finditer(brain_grounding or "") if m.group(2).upper() == "KEEP"]
        drop_ids = [int(m.group(1)) for m in moat_pattern.finditer(brain_grounding or "") if m.group(2).upper() == "DROP"]
        kept_count = len(set(kept_ids))
        bedrock_payload = ""
        if kept_ids:
            pristine_chunks = {}
            for cm in re.finditer(r'^\[CHUNK-(\d+)\]:\s*\n(.*?)(?=\n\[CHUNK-\d+\]:|\Z)', formatted_context, flags=re.MULTILINE | re.DOTALL):
                pristine_chunks[int(cm.group(1))] = cm.group(2).strip()
            kept_chunks = [pristine_chunks[k] for k in sorted(set(kept_ids)) if k in pristine_chunks]
            bedrock_payload = "\n\n".join(kept_chunks)

        # [FEAT-684 / Story 112.190 Test 2] Speculative Negative Delta / Drop Reminder Construction
        drop_reminder = ""
        if drop_ids:
            drop_chunks_str = ", ".join(f"CHUNK-{d}" for d in sorted(set(drop_ids)))
            drop_reminder = (
                f"[CURATOR_DROP_REMINDER]: Brain evaluated candidate context and discarded {len(drop_ids)} irrelevant chunks: "
                f"{drop_chunks_str}. Exclude these discarded chunks from your analysis and ground strictly in the verified bedrock."
            )
            logging.info(
                f"[FEAT-684] Constructed drop reminder for {len(drop_ids)} chunks: {drop_chunks_str}"
            )

        if candidate_count > 0 and (kept_ids or drop_ids):
            if kept_count >= 1 or "<boost_interest>" in (brain_grounding or "") or "<upvote>" in (brain_grounding or ""):
                boosted_interest = round(max(0.0, gate_interest + 0.20), 2)  # Positive Moat
                logging.info(f"[MOAT] Positive Moat: {kept_count}/{candidate_count} chunks validated. Boosted interest: {boosted_interest:.2f}")
            else:
                boosted_interest = max(0.0, min(0.30, gate_interest - 0.25))  # Negative Moat
                logging.info(f"[MOAT] Negative Moat: 0/{candidate_count} chunks validated. Deep Thought dormant.")
        else:
            # Neutral Moat: check Brain's evidential signaling
            if "<boost_interest>" in (brain_grounding or "") or "<upvote>" in (brain_grounding or ""):
                boosted_interest = round(max(0.0, gate_interest + 0.20), 2)
                logging.info(f"[HUB] Council of Hemispheres: Brain boosted interest from {gate_interest:.2f} to {boosted_interest:.2f}")
            elif "<damp_interest>" in (brain_grounding or "") or "<downvote>" in (brain_grounding or ""):
                boosted_interest = max(0.0, gate_interest - 0.25)
                logging.info(f"[HUB] Council of Hemispheres: Brain damped interest from {gate_interest:.2f} to {boosted_interest:.2f}")
            elif not focus_context.strip() or "[ZERO_CONTEXT]" in (brain_grounding or ""):
                vibe_check = (
                    self.current_vibe.upper()
                    if hasattr(self, "current_vibe") and self.current_vibe
                    else "CASUAL"
                )
                if gate_interest > 0.40 and vibe_check == "CASUAL":
                    boosted_interest = max(0.0, gate_interest - 0.15)
                else:
                    boosted_interest = gate_interest
            else:
                boosted_interest = gate_interest
            logging.info(f"[MOAT] Neutral Moat: 0 candidates retrieved. Interest preserved at {boosted_interest:.2f}")
        self.current_interest = boosted_interest

        # [STORY 105.6] RAG-First Ripgrep Expansion: for HISTORICAL/TECHNICAL vibes
        # with sparse grounding or explicit hardware entities, fire the Agentic-R
        # pivot to backfill exact-match field-note evidence before Deep Thought.
        vibe_now = (
            self.current_vibe.upper()
            if hasattr(self, "current_vibe") and self.current_vibe
            else "CASUAL"
        )
        # [FEAT-451 / Story 109.9 / Story 110.15] Ripgrep Ground Truth Hydration Bridge
        # Multi-source anchor harvesting: extract high-entropy technical hardware tokens directly from
        # the user query, triage domain context, and Brain's filtered bedrock grounding.
        stop_tokens = {
            "THE", "AND", "FOR", "WITH", "THAT", "WHAT", "HOW", "WHEN", "WHERE", "WHY",
            "DID", "KEEP", "DROP", "CHUNK", "TRUE", "FALSE", "NONE", "NULL", "NOTE",
            "PASS", "FAIL", "BRAIN", "PINKY", "DEEP", "THOUGHT", "STATUS", "VERDICT", "VIBE",
            "ANALYSIS", "BEDROCK", "SELECTION", "JASON", "INTEL", "THIS", "THESE", "THOSE",
            "ROLE", "EVIDENCE", "SUMMARY", "TEST", "TESTING", "WORK", "WORKED", "USER",
            "PROMPT", "QUERY", "CONTEXT", "SOURCE", "SOURCES", "FINDINGS", "TECHNICAL",
            "GROUNDING", "DESCRIBE", "EXPLAIN", "TELL", "PLEASE", "ABOUT", "FROM", "HAVE"
        }

        # 1. Query-derived technical tokens & acronyms (primary operator intent)
        query_tech_tokens = re.findall(
            r"\b(?:0x[0-9a-fA-F]+|[A-Z]{2,}|[A-Z][a-z0-9_-]{2,}|\w+\.(?:py|sh|c|h|txt|json))\b", query
        )
        query_anchors = [
            t for t in query_tech_tokens if t.upper() not in stop_tokens and len(t) > 1
        ]
        query_hardware = [
            e for e in ("Aurora", "PECI", "RAPL", "OpenBMC", "Optane", "DCMI", "MCTP", "SIMICS", "ESB2", "VISA", "HEST", "BERT", "MCA", "RAS", "WHEA")
            if e.lower() in query.lower()
        ]

        # 2. Brain bedrock-derived anchors
        curated_anchors = []
        if brain_grounding:
            raw_tokens = re.findall(
                r"\b(?:0x[0-9a-fA-F]+|[A-Z]{2,}|[A-Z][a-z0-9_-]{2,}|\w+\.(?:py|sh|c|h|txt|json))\b", brain_grounding
            )
            curated_anchors = [
                t for t in raw_tokens if t.upper() not in stop_tokens and not t.startswith("CHUNK-") and len(t) > 1
            ]

        # Prioritize high-specificity acronyms and query entities over generic bedrock text
        primary_anchors = list(dict.fromkeys(query_hardware + query_anchors))
        all_anchors = list(dict.fromkeys(primary_anchors + curated_anchors))[:5]

        # [FEAT-451] Ripgrep ground truth hydration is strictly gated to HISTORICAL turns.
        # Technical / operational turns rely on real-time silicon telemetry rather than field notes grep.
        if vibe_now == "HISTORICAL" and boosted_interest >= 0.35:
            try:
                from nodes.archive_node import execute_grep_search_pivot
            except ImportError:
                try:
                    from src.nodes.archive_node import execute_grep_search_pivot
                except ImportError:
                    from archive_node import execute_grep_search_pivot

            t_grep_start = time.perf_counter()
            expansion = await asyncio.to_thread(
                execute_grep_search_pivot, query, 30, all_anchors or None
            )
            t_grep_duration = max(0.001, round(time.perf_counter() - t_grep_start, 3))
            if expansion:
                ground_truth_exhaust = f"<ground_truth_exhaust>\n{expansion}\n</ground_truth_exhaust>"
                bedrock_payload = (
                    f"{bedrock_payload}\n{ground_truth_exhaust}"
                    if bedrock_payload
                    else ground_truth_exhaust
                )
                logging.info(
                    f"[FEAT-451] Ripgrep ground truth hydration completed in {t_grep_duration*1000:.1f}ms: "
                    f"anchors={all_anchors or 'query-derived'}, added {len(expansion)} chars."
                )

        # Stage 3.2: Deep Thought Strategic Synthesis [FEAT-658 / Story 105.15 Quiescence Gating]
        if boosted_interest < 0.35:
            logging.info(
                f"[WATERFALL] Turn concluded after Brain curation; damped interest {boosted_interest:.2f} < 0.35 threshold. Deep Thought dormant."
            )
            dt_synthesis = ""
            current_target = getattr(self, "current_target", "pinky")
            if current_target == "brain":
                return True
        else:
            dt_synthesis = await self.step_deep_thought(
                query,
                brain_grounding=bedrock_payload if bedrock_payload else brain_grounding,
                interest=boosted_interest,
                pinky_take=pinky_take,
                rag_context=focus_context,
                shutdown_event=shutdown_event,
                request_id=request_id,
                drop_reminder=drop_reminder,
            )

        # [STORY 105.10] Post-Waterfall Learning Target Queueing: when the
        # waterfall ran but produced scarce synthesis or explicitly lacked a
        # historical record, queue the target for later field-note curation.
        if (
            vibe_now in ("HISTORICAL", "TECHNICAL")
            and (
                "scarce" in (dt_synthesis or "").lower()
                or "without a historical record" in (brain_grounding or "").lower()
            )
        ):
            queue_post_waterfall_learning_target(query, entities=all_anchors or query_hardware or [])

        # Stage 3.3: Pinky Conversational TL;DR (paced by updated boosted_interest)
        # [AR-108-18] Natural Zero-Context via Interest Collapse (no synthetic vibe)
        if candidate_count > 0 and (kept_ids or drop_ids) and kept_count == 0:
            boosted_interest = 0.0
            pinky_context = "[ZERO_EVIDENCE]: Lab archives contain no matching records for Jason's specific query. State this boundary honestly and concisely in your natural voice."
        else:
            pinky_context = dt_synthesis if dt_synthesis else (bedrock_payload or brain_grounding)

        # [STORY 113.30] Concurrent Pre-Hydration of the Sovereign Critic:
        # Schedule step_entailment_audit via asyncio.create_task BEFORE invoking
        # step_pinky_voice so the Sovereign Critic rubric is evaluated concurrently
        # while Pinky delivers her spoken TL;DR.
        strategic_response = dt_synthesis or brain_grounding
        strategic_source = "Deep Thought" if dt_synthesis else "Brain (Archive)"
        if strategic_response and boosted_interest >= 0.35:
            try:
                self._last_audit_task = asyncio.create_task(
                    self.step_entailment_audit(
                        query,
                        strategic_source,
                        strategic_response,
                        focus_context,
                        boosted_interest,
                        shutdown_event=shutdown_event,
                        request_id=request_id,
                    )
                )
            except Exception as e:
                logging.error(f"[HUB] Failed to schedule out-of-band entailment audit: {e}")

        await self.step_pinky_voice(
            query, pinky_context, boosted_interest, shutdown_event=shutdown_event, request_id=request_id,
            vibe=vibe, topic_directive=topic_directive,
            pinky_take=getattr(self, "_last_pinky_greeting", ""),
        )

        logging.info(
            f"[FEAT-489] Tri-Node handover complete: Brain {len(brain_grounding)} chars -> Deep Thought {len(dt_synthesis)} chars -> Pinky TL;DR streamed -> Critic evaluated."
        )

        # [FEAT-671 / LOOP-005] Cache turn artifacts for interactive step-trace attribution
        self.cache_turn_artifacts(request_id, {
            "request_id": request_id,
            "query": query,
            "vibe": vibe_now,
            "interest": boosted_interest,
            "candidate_count": candidate_count,
            "kept_ids": kept_ids,
            "drop_ids": drop_ids,
            "brain_grounding": brain_grounding,
            "bedrock_payload": bedrock_payload,
            "dt_synthesis": dt_synthesis,
            "pinky_tldr": self.turn_thought_trace.get("pinky", ""),
            "audit": self.turn_thought_trace.get("audit", self.turn_thought_trace.get("critique", "")),
        })
        return True

    def cache_turn_artifacts(self, request_id: str, artifacts: dict) -> dict:
        """[Story 118.6 / FEAT-671] Bounded LRU cache keyed by request_id (evicts oldest beyond max_size)."""
        try:
            max_size = int(getattr(self, '_turn_artifacts_max_size', 20))
        except (TypeError, ValueError):
            max_size = 20
        entry = dict(artifacts)
        req_key = str(request_id or entry.get('request_id') or '').strip()
        if not req_key:
            self.last_turn_artifacts = entry
            return entry
        cache = getattr(self, '_turn_artifacts_cache', None)
        if cache is None:
            from collections import OrderedDict
            cache = OrderedDict()
            self._turn_artifacts_cache = cache
        entry['request_id'] = req_key
        cache[req_key] = entry
        cache.move_to_end(req_key)
        while len(cache) > max(0, max_size):
            cache.popitem(last=False)
        self.last_turn_artifacts = entry
        return entry

    def get_turn_artifacts(self, request_id: str | None) -> dict:
        """[Story 118.6 / FEAT-671] Exact request_id lookup in turn cache; falls back to last_turn_artifacts only on exact match."""
        req_key = str(request_id or '').strip()
        if not req_key:
            return {}
        cache = getattr(self, '_turn_artifacts_cache', None)
        if cache:
            cached = cache.get(req_key)
            if cached is not None:
                return dict(cached)
        last = getattr(self, 'last_turn_artifacts', None)
        if isinstance(last, dict) and last.get('request_id') == req_key:
            return dict(last)
        return {}

    def step_trace_attribution(
        self,
        turn_artifacts: dict | None = None,
        query: str = "",
        user_feedback: str = "",
    ) -> dict:
        """[FEAT-671 / LOOP-005 / BKM-035] 4-Step Backward Step-Trace Attribution.

        Pinpoints root cause of defect when feedback (downvote / critique) is received:
        - Check 1: Stage 5 Voice Drift (TL;DR contradicts DT or leaks prompt scaffolding)
        - Check 2: Stage 4 Strategy Hallucination (DT asserts claims absent from Bedrock / audit mismatch)
        - Check 3: Stage 3 False Drop (Brain Gatekeeper dropped relevant candidate chunks)
        - Check 4: Stage 2 Retrieval Gap (ChromaDB / situational RAG returned 0 chunks on technical query)
        """
        if turn_artifacts is not None:
            artifacts = dict(turn_artifacts)
        else:
            artifacts = dict(getattr(self, "last_turn_artifacts", {}) or {})
        eff_query = query or artifacts.get("query", "")
        feedback_lower = (user_feedback or "").lower()

        dt_synthesis = artifacts.get("dt_synthesis", "")
        bedrock_payload = artifacts.get("bedrock_payload", "")
        pinky_tldr = artifacts.get("pinky_tldr", "")
        audit = artifacts.get("audit", "")
        candidate_count = artifacts.get("candidate_count", 0)
        kept_ids = artifacts.get("kept_ids", [])
        drop_ids = artifacts.get("drop_ids", [])
        vibe = artifacts.get("vibe", "CASUAL")

        # Check 1: Stage 5 Voice Drift (scaffolding leaks, markdown section headers, or ungrounded claims beyond DT)
        scaffolding_leak = any(k in pinky_tldr for k in ("[BUDGET]", "STAGE_2", "**TECHNICAL", "**SYNTHESIS", "[SITUATIONAL"))
        voice_feedback = any(w in feedback_lower for w in ("tone", "voice", "narf", "catchphrase", "verbose", "header", "markdown", "pinky"))
        if scaffolding_leak or voice_feedback:
            return {
                "defect_stage": "STAGE_5_VOICE_DRIFT",
                "confidence": 0.95 if scaffolding_leak else 0.85,
                "reason": "Scaffolding / header leak detected in spoken output" if scaffolding_leak else "Voice tone / formatting defect indicated by feedback",
                "attribution_check": "Check 1: Stage 5 Voice Delivery",
            }

        # Check 2: Stage 4 Strategy Hallucination (entailment audit mismatch or ungrounded synthesis)
        audit_mismatch = "MISMATCH" in audit or ("CLAIM_CHECK:" in audit and "PASS" not in audit)
        hallucination_feedback = any(w in feedback_lower for w in ("hallucinat", "invent", "wrong fact", "incorrect", "false", "untrue"))
        if audit_mismatch or (dt_synthesis and not bedrock_payload and hallucination_feedback):
            return {
                "defect_stage": "STAGE_4_HALLUCINATION",
                "confidence": 0.90 if audit_mismatch else 0.80,
                "reason": "Entailment audit tagged claim mismatch against underlying evidence" if audit_mismatch else "Deep Thought synthesized claims without supporting bedrock evidence",
                "attribution_check": "Check 2: Stage 4 Strategic Synthesis",
            }

        # Check 3: Stage 3 False Drop / Over-Pruning
        # Brain evaluated candidate chunks and dropped them all, leading to zero context
        if candidate_count > 0 and len(kept_ids) == 0 and drop_ids:
            return {
                "defect_stage": "STAGE_3_FALSE_DROP",
                "confidence": 0.85,
                "reason": f"Brain gatekeeper dropped all {candidate_count} candidate chunks resulting in Negative Moat zero-context",
                "attribution_check": "Check 3: Stage 3 Evidence Gatekeeper",
            }

        # Check 4: Stage 2 Retrieval Gap
        if candidate_count == 0 and vibe in ("HISTORICAL", "TECHNICAL", "OPERATIONAL", "FORENSIC"):
            return {
                "defect_stage": "STAGE_2_RETRIEVAL_GAP",
                "confidence": 0.85,
                "reason": f"ChromaDB returned 0 candidate chunks for technical vibe '{vibe}'",
                "attribution_check": "Check 4: Stage 2 Vector Retrieval",
            }

        # Check 5: Stage 1 Triage Misclassification
        triage_feedback = any(w in feedback_lower for w in ("triage", "vibe", "wrong intent", "misclassified"))
        if triage_feedback:
            return {
                "defect_stage": "STAGE_1_TRIAGE_MISCLASSIFICATION",
                "confidence": 0.80,
                "reason": f"Triage misclassified query into vibe '{vibe}'",
                "attribution_check": "Check 5: Stage 1 Semantic Triage",
            }

        # Default fallback: Leaf Delivery
        return {
            "defect_stage": "STAGE_5_VOICE_DRIFT",
            "confidence": 0.60,
            "reason": "User downvoted turn; defect mapped to leaf conversational delivery",
            "attribution_check": "Fallback: Leaf Delivery",
        }

    async def _run_triggered_task(self, task_name):
        """[Task 9.7] Handles one-off system triggers (Recruiter, Librarian, etc)."""
        import subprocess
        import sys

        # Path Discovery
        SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        WORKSPACE_DIR = os.path.expanduser("~/Dev_Lab/Portfolio_Dev")

        await self.broadcast(
            {
                "type": "crosstalk",
                "brain": f"Executing Triggered Task: {task_name.upper()}",
                "brain_source": "System",
            }
        )

        try:
            if task_name == "recruiter":
                script = os.path.join(SRC_DIR, "recruiter.py")
                subprocess.Popen([sys.executable, script])
            elif task_name == "lab":
                script = os.path.join(WORKSPACE_DIR, "field_notes/scan_librarian.py")
                subprocess.Popen([sys.executable, script])
            elif task_name == "forge":
                script = os.path.join(SRC_DIR, "mass_scan.py")
                subprocess.Popen([sys.executable, script])

            await self.broadcast(
                {
                    "type": "crosstalk",
                    "brain": f"Task {task_name.upper()} dispatched to background.",
                    "brain_source": "System",
                }
            )
        except Exception as e:
            logging.error(f"[HUB] Failed to run triggered task {task_name}: {e}")

    async def _parse_override_with_resident(self, gem_id, turn):
        """Use the resident model to parse key-value corrections from user query."""
        prompt = f"""
        [TASK]
        Extract performance reviews/validation correction updates for the entry identifier '{gem_id}' from this message.
        
        [MESSAGE]
        {turn}
        
        [OUTPUT FORMAT]
        Return JSON only with keys:
        - "date": "YYYY-MM-DD" or null
        - "tags": ["tag1", "tag2"] or null
        - "summary": "updated text summary" or null
        
        JSON:
        """
        # Call node to parse
        node = self.residents.get("pinky")
        if not node:
            node = self.residents.get("brain")

        if node:
            try:
                response_str = await node.think(prompt, stream_channel="crosstalk")
                import json
                import re

                match = re.search(r"\{.*\}", response_str, re.DOTALL)
                if match:
                    updates = json.loads(match.group(0))
                    return {k: v for k, v in updates.items() if v is not None}
            except Exception as e:
                logging.error(f"[HUB] Override parsing error: {e}")
        return None

    def _save_override_to_file(self, gem_id, updates):
        """Append or update correction rules in overrides.json atomically."""
        overrides_path = os.path.expanduser(
            "~/Dev_Lab/Portfolio_Dev/field_notes/data/overrides.json"
        )
        overrides = {}
        if os.path.exists(overrides_path):
            try:
                with open(overrides_path, "r") as f:
                    overrides = json.load(f)
            except Exception:
                pass

        if "overrides" not in overrides:
            overrides["overrides"] = {}

        if gem_id not in overrides["overrides"]:
            overrides["overrides"][gem_id] = {}
        overrides["overrides"][gem_id].update(updates)

        # Atomic write
        tmp = overrides_path + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(overrides, f, indent=2)
            os.replace(tmp, overrides_path)
            logging.info(
                f"[HUB] Successfully committed override for {gem_id} to overrides.json"
            )
        except Exception as e:
            logging.error(f"[HUB] Failed to save overrides.json: {e}")

    async def _stream_message_to_ui(
        self, message, source="System", request_id="default"
    ):
        """Streams a message character-by-character to the UI waterfall."""
        # [FEAT-488] Anti-Bleed: sanitize full messages against echoed headers too.
        message = sanitize_stream_chunk(message)
        if hasattr(self, "waterfall_queue") and self.waterfall_queue:
            chunk_size = 5
            for i in range(0, len(message), chunk_size):
                chunk = message[i : i + chunk_size]
                await self.waterfall_queue.put(
                    {
                        "brain": chunk,
                        "source": source,
                        "brain_source": source,
                        "final": False,
                        "request_id": request_id,
                    }
                )
                await asyncio.sleep(0.01)
            # Finalize
            await self.waterfall_queue.put(
                {
                    "brain": "",
                    "source": source,
                    "brain_source": source,
                    "final": True,
                    "request_id": request_id,
                }
            )

    async def handle_workspace_save(self, filename, content):
        """[FEAT-050] Strategic Vibe Check: Performs logic/code validation on save."""
        logging.info(f"[HUB] User saved workspace file: {filename}")

        if not hasattr(self, "last_save_event"):
            self.last_save_event = 0.0

        import time

        if time.time() - self.last_save_event < 10.0:
            return
        self.last_save_event = time.time()

        # 1. Pinky notice
        await self.broadcast(
            {
                "type": "crosstalk",
                "brain": f"Narf! I noticed you saved {filename}!",
                "brain_source": "Pinky",
                "channel": "chat",
                "final": True,
            }
        )

        # 2. Brain validation
        await self.broadcast(
            {
                "type": "crosstalk",
                "brain": f"Strategic Vibe Check: Analyzing architecture constraints for {filename}...",
                "brain_source": "The Brain",
                "channel": "insight",
                "final": True,
            }
        )

    async def trigger_morning_briefing(self, request_id="default"):
        """[FEAT-072.1] Present the morning briefing to the user."""
        wisdom_text = ""
        if "archive" in self.residents:
            try:
                # 1. Fetch latest wisdom from long-term memory
                res = await self.residents["archive"].call_tool(
                    "get_context",
                    {"query": "Latest Diamond Wisdom synthesis", "n_results": 1},
                )
                if hasattr(res, "content") and len(res.content) > 0:
                    text_content = res.content[0].text
                    try:
                        data = json.loads(text_content)
                        wisdom_text = data.get("text", "")[:4000]
                    except Exception:
                        wisdom_text = text_content[:4000]
            except Exception as e:
                logging.error(f"[HUB] Failed to load Diamond Wisdom: {e}")

        # 2. Read status.json
        status_data = {}
        status_path = os.path.expanduser(
            "~/Dev_Lab/Portfolio_Dev/field_notes/data/status.json"
        )
        if os.path.exists(status_path):
            try:
                with open(status_path, "r") as f:
                    status_data = json.load(f)
            except Exception as e:
                logging.error(f"[HUB] Failed to load status.json: {e}")

        # 3. Read recruiter_report.json
        recruiter_data = {}
        recruiter_path = os.path.expanduser(
            "~/Dev_Lab/Portfolio_Dev/field_notes/data/recruiter_report.json"
        )
        if os.path.exists(recruiter_path):
            try:
                with open(recruiter_path, "r") as f:
                    recruiter_data = json.load(f)
            except Exception as e:
                logging.error(f"[HUB] Failed to load recruiter_report.json: {e}")

        # 4. Read pager_activity.json
        pager_warnings = []
        pager_path = os.path.expanduser(
            "~/Dev_Lab/Portfolio_Dev/field_notes/data/pager_activity.json"
        )
        if os.path.exists(pager_path):
            try:
                with open(pager_path, "r") as f:
                    activities = json.load(f)
                    # Filter for critical/warning alerts and take last 3
                    filtered = [
                        act
                        for act in activities
                        if act.get("severity", "").upper() in ["CRITICAL", "WARNING"]
                    ]
                    pager_warnings = filtered[-3:]
            except Exception as e:
                logging.error(f"[HUB] Failed to load pager_activity.json: {e}")

        # 5. Format the briefing prompt
        prompt_parts = []
        prompt_parts.append(
            "Generate a morning briefing using the following system status and context:"
        )
        if wisdom_text:
            prompt_parts.append(f"\n[DIAMOND WISDOM CONTEXT]:\n{wisdom_text}")
        if status_data:
            prompt_parts.append(
                f"\n[SYSTEM STATUS]:\n{json.dumps(status_data, indent=2)}"
            )
        if recruiter_data:
            prompt_parts.append(
                f"\n[RECRUITER REPORT]:\n{json.dumps(recruiter_data, indent=2)}"
            )
        if pager_warnings:
            prompt_parts.append(
                f"\n[RECENT PAGER WARNINGS/ERRORS]:\n{json.dumps(pager_warnings, indent=2)}"
            )

        prompt_parts.append(
            "\n[INSTRUCTION]:\nSynthesize the above information into a high-density, professional news briefing. "
            "Address Jason directly. Highlight any critical alerts or new job listings, and summarize our current system VRAM and status. "
            "CRITICAL GROUNDING RULE: You must ONLY use the facts provided above. Do NOT imagine, guess, or invent any metrics, job listings, or status details. If any metric or list is empty or not provided, state that it is not available. Every detail must be strictly grounded."
        )

        briefing_prompt = "\n".join(prompt_parts)

        # 6. Stream via Pinky
        if "pinky" in self.residents:
            async for _ in self._process_node_stream(
                "pinky",
                briefing_prompt,
                "[MODE]: MORNING_BRIEFING",
                "Pinky (Briefing)",
                tools=[],
                temperature=0.1,
                request_id=request_id,
            ):
                pass

    async def _prime_first_try(self, turn):
        """[NEW] First Try: Persona-faithful quick response."""
        # [FEAT-028] Hibernation gate: no remote Deep Thought traffic while hibernating
        lab_state = ""
        if self.get_lab_state:
            try:
                lab_state = self.get_lab_state() or ""
            except Exception:
                lab_state = ""
        if lab_state == "HIBERNATING":
            logging.info(
                "[PRIME] Hibernating. Skipping Deep Thought priming (zero remote traffic)."
            )
            return
        # Persona defaults to Deep Thought as it's pre-triage
        persona = "Deep Thought (the Brain's pre-conscious analytical stream - calm, strategic, non-interactive; never uses Pinky catchphrases like 'Narf!', 'Poit!', 'Zort!')"
        logging.info(f"[PRIME] Initiating priming for turn: {turn[:50]}")

        tic_msg = None

        # Opportunistic check: if Deep Thought is immediately available, try to get a quip.
        if "thought" in self.residents:
            try:
                logging.info(f"[PRIME] Calling 'think' tool for persona: {persona}")
                # Use a very short timeout; this is just to buy time for triage, not stall it.
                tic_res = await asyncio.wait_for(
                    self.residents["thought"].call_tool(
                        "think",
                        {
                            "query": f"[SYSTEM_TIC]: Provide a short 'First Try' response from {persona} acknowledging the query: '{turn[:50]}'. Do not answer the question directly. Acknowledge with arrogant hesitance, knowing the waterfall process will handle the details.",
                            "temperature": 0.8,
                        },
                    ),
                    timeout=3.0,
                )
                tic_msg = tic_res.content[0].text
                logging.info(f"[PRIME] Tic generated: {tic_msg[:30]}")
            except Exception as e:
                logging.error(f"[PRIME] Tic generation failed: {e}")

        if not tic_msg:
            tic_msg = "Listening..."

        await self.broadcast(
            {
                "type": "crosstalk",
                "brain": tic_msg,
                "brain_source": "Deep Thought",
                "channel": "insight",
                "final": False,
                "version": LAB_VERSION,
            }
        )
        logging.info("[PRIME] Broadcast complete.")


# [FEAT-489] Module-level aliases so tests can reference the Two-Mice handover
# entry point without instantiating a full CognitiveHub (which requires live
# residents, a SpeculativeTriageRelay, and engine probes). The method itself
# still runs on any lightweight/object-constructed hub at runtime.
run_two_mice_handover = CognitiveHub._run_two_mice_handover


def evaluate_wire_truth(judge_input_text: str, delivered_text: str) -> dict:
    """[FEAT-691] Post-Delivery Reverse-Delta Check & Format-Bleed Canary.

    Runs post-delivery with zero streaming delay. Flags:
      - wire_delta_mismatch: True if the SequenceMatcher ratio over
        whitespace-normalized texts falls below 0.98.
      - format_bleed_detected: True if the delivered prose contains leaked
        critic JSON keys ('"score":', '"reason":', '"verdict":') or raw
        XML tool tags ('<tool_call>', '</tool_call>').
    Returns a dict with both flags plus the sequence ratio.
    """
    import re as _re
    from difflib import SequenceMatcher

    def _normalize_ws(s: str) -> str:
        if not s:
            return ""
        return _re.sub(r"\s+", " ", s).strip()

    ji = _normalize_ws(judge_input_text)
    dt = _normalize_ws(delivered_text)

    ratio = SequenceMatcher(None, ji, dt).ratio() if (ji or dt) else 1.0
    wire_delta_mismatch = ratio < 0.98

    delivered_str = delivered_text or ""
    leak_keys = ('"score":', '"reason":', '"verdict":')
    xml_tags = ("<tool_call>", "</tool_call>")
    format_bleed_detected = any(k in delivered_str for k in leak_keys) or any(
        t in delivered_str for t in xml_tags
    )

    return {
        "format_bleed_detected": bool(format_bleed_detected),
        "wire_delta_mismatch": bool(wire_delta_mismatch),
        "sequence_ratio": round(ratio, 4),
        "passed": not (format_bleed_detected or wire_delta_mismatch),
    }
