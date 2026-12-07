# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[FEAT-117/467] Bidirectional Traversal Dispatcher

Pure, decoupled module implementing traversal mode routing for the RAG
retrieval pipeline. Supports bidirectional query synthesis:

  - TOPIC_FIRST: Keyword / Silicon Spec → Epochs / Gems / BKMs
  - TIME_FIRST: Time / Era / Year Anchor → Keywords / Narratives
  - STREAM_REPLAY: Short-term stream (zero career notes)

BKM-015 Compliant: zero third-party dependencies beyond the Python standard library.
Class 1 Design: no test-framework imports in production code.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any

# ─── Traversal Mode Enum ────────────────────────────────────────────────────


class TraversalMode(str, Enum):
    """Supported traversal modes for bidirectional RAG routing."""

    TOPIC_FIRST = "TOPIC_FIRST"
    TIME_FIRST = "TIME_FIRST"
    STREAM_REPLAY = "STREAM_REPLAY"


# ─── Collection Scope Constants ─────────────────────────────────────────────

# Primary collections for each traversal mode
_MODE_COLLECTIONS: dict[TraversalMode, list[str]] = {
    TraversalMode.TOPIC_FIRST: ["artifact_vault", "behavioral_dna"],
    TraversalMode.TIME_FIRST: ["career_ledger", "artifact_vault"],
    TraversalMode.STREAM_REPLAY: ["short_term_stream"],
}

# Keyword families for TOPIC_FIRST synthesis
_TOPIC_KEYWORD_FAMILIES: dict[str, list[str]] = {
    "silicon": [
        "silicon",
        "validation",
        "silicon_spec",
        "silicon_telemetry",
        "exp_tlm",
    ],
    "protocol": ["protocol", "bkm", "best_known_method", "sre", "playbook"],
    "code": ["code", "implementation", "module", "node", "engine", "adapter"],
    "architecture": ["architecture", "system", "design", "topology", "wiring"],
    "forensic": ["forensic", "log", "telemetry", "diagnostic", "telemetry_collector"],
    "career": ["career", "experience", "role", "position", "responsibility"],
}

# Temporal anchor patterns
_YEAR_PATTERN = re.compile(r"\b(19|20)\d{2}\b")
_SPRINT_PATTERN = re.compile(r"(?i)\bsprint\s+(\d+)\b")
_ERA_PATTERN = re.compile(
    r"(?i)\b(early|mid|late|recent|current)\s*(career|phase|era|period)\b"
)


# ─── Temporal Extraction ────────────────────────────────────────────────────


# [FEAT-659] Semantic domain token to ChromaDB collection mapping.
_KNOWN_CHROMA_COLLECTIONS: set[str] = {
    "career_ledger",
    "feature_dna",
    "behavioral_dna",
    "long_term_wisdom",
    "wisdom_dna",
    "philosophy_dna",
    "sprint_dna",
    "artifact_vault",
    "lab_infrastructure",
    "lab_journal",
    "discovery",
    "rdna",
    "protocols",
    "short_term_stream",
}

_DOMAIN_COLLECTION_MAP: dict[str, list[str]] = {
    "bkm": ["behavioral_dna"],
    "protocol": ["behavioral_dna"],
    "protocols": ["behavioral_dna"],
    "behavioral_dna": ["behavioral_dna"],
    "feat": ["feature_dna"],
    "feature": ["feature_dna"],
    "feature_dna": ["feature_dna"],
    "sprint": ["sprint_dna"],
    "sprint_dna": ["sprint_dna"],
    "history": ["sprint_dna"],
    "wisdom": ["wisdom_dna", "philosophy_dna"],
    "wisdom_dna": ["wisdom_dna"],
    "long_term_wisdom": ["long_term_wisdom", "wisdom_dna"],
    "philosophy": ["philosophy_dna", "wisdom_dna"],
    "philosophy_dna": ["philosophy_dna"],
    "infra": ["lab_infrastructure", "lab_journal"],
    "lab": ["lab_journal", "lab_infrastructure"],
    "lab_infrastructure": ["lab_infrastructure"],
    "lab_journal": ["lab_journal"],
    "lab_internal": ["lab_infrastructure", "behavioral_dna", "feature_dna", "lab_journal"],
    "career": ["career_ledger", "artifact_vault", "lab_journal", "discovery"],
    "career_ledger": ["career_ledger", "artifact_vault", "lab_journal", "discovery"],
    "work_history": ["career_ledger", "artifact_vault", "lab_journal", "discovery"],
    "artifact_vault": ["artifact_vault"],
}


# [FEAT-659] Sprint 61/64 vibe priority ordering.
# [FEAT-469] META vibe prioritizes live-ops collections, suppressing behavioral_dna and career_ledger.
_VIBE_PRIORITY: dict[str, list[str]] = {
    "HISTORICAL": ["career_ledger", "sprint_dna", "artifact_vault", "wisdom_dna", "philosophy_dna", "behavioral_dna", "feature_dna", "lab_infrastructure", "lab_journal"],
    "TECHNICAL": ["behavioral_dna", "feature_dna", "lab_infrastructure", "lab_journal", "sprint_dna", "wisdom_dna", "philosophy_dna", "career_ledger", "artifact_vault"],
    "META": ["feature_dna", "lab_infrastructure", "lab_journal"],
    "DEFAULT": ["feature_dna", "lab_infrastructure", "lab_journal", "sprint_dna", "behavioral_dna", "wisdom_dna", "philosophy_dna", "career_ledger", "artifact_vault"],
}


def _order_collections_by_vibe(collections: list[str], vibe: str) -> list[str]:
    """[FEAT-659] Order candidate collections by Sprint 61/64 vibe priority."""
    priority = _VIBE_PRIORITY.get(vibe.upper() if vibe else "", _VIBE_PRIORITY["DEFAULT"])
    rank = {coll: idx for idx, coll in enumerate(priority)}
    return sorted(collections, key=lambda c: rank.get(c, len(priority)))


def extract_temporal_anchors(query: str) -> dict[str, Any]:
    """
    Extract temporal year anchors, sprint references, and era markers from query.

    Args:
        query: The raw user query string.

    Returns:
        Dict with keys:
          - years: list of int years found (e.g. [2018, 2024])
          - sprints: list of int sprint numbers (e.g. [35, 62])
          - eras: list of str era markers (e.g. ["early career"])
          - has_temporal: bool indicating any temporal anchor found
    """
    years = [int(y) for y in _YEAR_PATTERN.findall(query)]
    # findall returns tuples, reconstruct full years
    year_matches = re.findall(r"\b((?:19|20)\d{2})\b", query)
    years = [int(y) for y in year_matches]

    sprint_matches = _SPRINT_PATTERN.findall(query)
    sprints = [int(s) for s in sprint_matches]

    era_matches = _ERA_PATTERN.findall(query)
    eras = [f"{e[0]} {e[1]}" for e in era_matches] if era_matches else []

    return {
        "years": years,
        "sprints": sprints,
        "eras": eras,
        "has_temporal": bool(years or sprints or eras),
    }


# ─── Query Formatting ───────────────────────────────────────────────────────


def _prioritize_topic_keywords(query: str) -> list[str]:
    """
    Identify and prioritize topic keywords from query by family.

    Returns a list of (family, keyword) tuples sorted by relevance.
    """
    query_lower = query.lower()
    prioritized = []

    for family, keywords in _TOPIC_KEYWORD_FAMILIES.items():
        for kw in keywords:
            if kw.lower() in query_lower:
                prioritized.append((family, kw))

    # Silicon and protocol get highest priority
    priority_order = {
        "silicon": 0,
        "protocol": 1,
        "code": 2,
        "forensic": 3,
        "architecture": 4,
        "career": 5,
    }
    prioritized.sort(key=lambda x: priority_order.get(x[0], 99))

    return [kw for _, kw in prioritized]


def _build_topic_first_query(
    query: str, metadata: dict[str, Any] | None = None
) -> dict[str, Any]:
    """
    Build a TOPIC_FIRST traversal query focusing on protocol/silicon/code keywords.

    Synthesizes a topic-centric query that prioritizes artifact_vault and
    behavioral_dna collections, enriching with keyword families.
    """
    keywords = _prioritize_topic_keywords(query)
    meta = metadata or {}

    # Build enriched query with keyword families
    enriched_terms = list(keywords) if keywords else [query]

    # Add metadata hints (e.g. domain from triage)
    if "domain" in meta:
        enriched_terms.insert(0, meta["domain"])

    return {
        "query_text": query,
        "enriched_terms": enriched_terms,
        "mode": TraversalMode.TOPIC_FIRST.value,
        "collections": _MODE_COLLECTIONS[TraversalMode.TOPIC_FIRST],
        "temporal_bounds": None,
        "boost_artifact_vault": True,
        "boost_behavioral_dna": True,
    }


def _build_time_first_query(
    query: str, metadata: dict[str, Any] | None = None
) -> dict[str, Any]:
    """
    Build a TIME_FIRST traversal query extracting temporal year anchors.

    Parses temporal references and sets bounds for career_ledger/artifact_vault.
    """
    temporal = extract_temporal_anchors(query)
    meta = metadata or {}

    # Determine temporal bounds
    years = temporal["years"]
    sprints = temporal["sprints"]
    eras = temporal["eras"]

    temporal_bounds = None
    if years:
        temporal_bounds = {
            "type": "year_range",
            "start_year": min(years),
            "end_year": max(years),
        }
    elif sprints:
        temporal_bounds = {
            "type": "sprint_range",
            "sprints": sprints,
        }
    elif eras:
        temporal_bounds = {
            "type": "era",
            "eras": eras,
        }

    # Allow metadata override
    if "temporal_bounds" in meta:
        temporal_bounds = meta["temporal_bounds"]

    return {
        "query_text": query,
        "enriched_terms": temporal["years"] + [f"sprint {s}" for s in sprints] + eras,
        "mode": TraversalMode.TIME_FIRST.value,
        "collections": _MODE_COLLECTIONS[TraversalMode.TIME_FIRST],
        "temporal_bounds": temporal_bounds,
        "boost_career_ledger": True,
        "boost_artifact_vault": True,
    }


def _build_stream_replay_query(
    query: str, metadata: dict[str, Any] | None = None
) -> dict[str, Any]:
    """
    Build a STREAM_REPLAY traversal query targeting recent session/dream history.

    Zero career notes - only short-term stream.
    """
    meta = metadata or {}
    session_limit = meta.get("session_limit", 10)

    return {
        "query_text": query,
        "enriched_terms": [query],
        "mode": TraversalMode.STREAM_REPLAY.value,
        "collections": ["short_term_stream"],
        "temporal_bounds": None,
        "session_limit": session_limit,
        "exclude_career_notes": True,
    }


# ─── Mode Dispatch Table ────────────────────────────────────────────────────

_MODE_BUILDERS: dict[TraversalMode, Any] = {
    TraversalMode.TOPIC_FIRST: _build_topic_first_query,
    TraversalMode.TIME_FIRST: _build_time_first_query,
    TraversalMode.STREAM_REPLAY: _build_stream_replay_query,
}


# ─── Public API ─────────────────────────────────────────────────────────────


def format_traversal_query(
    query: str,
    traversal_mode: str | TraversalMode,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Format a traversal query based on the specified mode.

    This is the primary entry point for query synthesis. It dispatches to the
    appropriate mode-specific builder to produce a structured query dict
    suitable for the RAG retrieval pipeline.

    Args:
        query: The raw user query string.
        traversal_mode: One of the TraversalMode values (str or enum).
        metadata: Optional dict with mode-specific overrides (e.g. temporal_bounds,
                  domain, feature_ids, session_limit).

    Returns:
        Dict containing:
          - query_text: Original query
          - enriched_terms: List of synthesized/extracted terms
          - mode: The traversal mode string
          - collections: List of target collection names
          - temporal_bounds: Optional temporal bounds dict
          - Additional mode-specific fields

    Raises:
        ValueError: If traversal_mode is not a valid TraversalMode value.
    """
    if not query or not query.strip():
        return {
            "query_text": query or "",
            "enriched_terms": [],
            "mode": (
                traversal_mode.value
                if isinstance(traversal_mode, TraversalMode)
                else str(traversal_mode)
            ),
            "collections": [],
            "temporal_bounds": None,
        }

    # Normalize to enum
    if isinstance(traversal_mode, str):
        try:
            mode = TraversalMode(traversal_mode)
        except ValueError:
            raise ValueError(
                f"Invalid traversal mode: {traversal_mode!r}. "
                f"Valid modes: {[m.value for m in TraversalMode]}"
            )
    else:
        mode = traversal_mode

    builder = _MODE_BUILDERS[mode]
    return builder(query.strip(), metadata)


def resolve_collection_scope(
    vibe: str,
    target_domains_or_domain: list[str] | str | None = None,
    domain_or_mode: str | TraversalMode | None = None,
    traversal_mode: str | TraversalMode = TraversalMode.TOPIC_FIRST,
) -> list[str]:
    """
    Resolve the target collection scope based on vibe, target_domains, domain,
    and traversal mode. [FEAT-659]

    Backward-compatible signature: legacy positional callers passing a string
    as the second argument are interpreted as the legacy domain hint. New
    callers pass target_domains as the second argument (a list of semantic
    tokens) and optionally domain as the third argument.

    Args:
        vibe: The classified vibe (e.g. "TECHNICAL", "HISTORICAL").
        target_domains_or_domain: target_domains (list[str]) or legacy domain (str).
        domain_or_mode: Legacy traversal_mode when second arg is domain, or
            None/ignored when second arg is target_domains.
        traversal_mode: The traversal mode to resolve collections for.

    Returns:
        List of collection name strings to query.
    """
    # [BACKWARD-COMPAT] Detect legacy positional domain string.
    target_domains: list[str] | None = None
    domain: str | None = None
    if isinstance(target_domains_or_domain, str):
        # Legacy: resolve_collection_scope(vibe, domain, mode)
        domain = target_domains_or_domain
        if domain_or_mode is not None:
            traversal_mode = domain_or_mode
    elif isinstance(target_domains_or_domain, list):
        # New: resolve_collection_scope(vibe, target_domains, domain, mode)
        target_domains = target_domains_or_domain
        if domain_or_mode is not None:
            domain = domain_or_mode
    elif target_domains_or_domain is None:
        # resolve_collection_scope(vibe, mode) - no domain
        if domain_or_mode is not None:
            traversal_mode = domain_or_mode
    else:
        raise TypeError(
            "target_domains_or_domain must be list[str], str, or None"
        )

    # [FEAT-659 / Phase 3 #1.1] Primary path: explicit target_domains from Triage.
    if target_domains is not None:
        if not target_domains:
            return []
        candidate_set: set[str] = set()
        unmapped_tokens: list[str] = []
        for token in target_domains:
            token_lower = token.lower().strip()
            if token_lower in _KNOWN_CHROMA_COLLECTIONS:
                candidate_set.add(token_lower)
            elif token_lower in _DOMAIN_COLLECTION_MAP:
                candidate_set.update(_DOMAIN_COLLECTION_MAP[token_lower])
            else:
                unmapped_tokens.append(token)

        if not candidate_set:
            v_upper = vibe.upper() if vibe else ""
            if v_upper in _VIBE_PRIORITY and v_upper not in ("CASUAL", "UNCLEAR", "SUPERVISORY"):
                # [Phase 3 #1.1] Inclusive recovery via vibe priority
                fallback = _VIBE_PRIORITY[v_upper][:3]
                import logging
                logging.warning(
                    f"[CROSSTALK:SCOPE_RECOVERY] Unmapped target_domains {target_domains!r} for vibe '{vibe}'; "
                    f"recovered scope {fallback} via vibe priority."
                )
                return fallback
            return []

        if unmapped_tokens:
            import logging
            logging.info(
                f"[CROSSTALK:SCOPE_RECOVERY] Partially unmapped target_domains {unmapped_tokens!r}; "
                f"retaining resolved scope: {list(candidate_set)}"
            )

        return _order_collections_by_vibe(list(candidate_set), vibe)

    # [LEGACY] Fallback path: preserve exact legacy behavior.
    if isinstance(traversal_mode, str):
        try:
            mode = TraversalMode(traversal_mode)
        except ValueError:
            mode = TraversalMode.TOPIC_FIRST
    else:
        mode = traversal_mode

    base_collections = list(_MODE_COLLECTIONS.get(mode, ["artifact_vault"]))
    vibe_lower = vibe.upper() if vibe else ""

    if vibe_lower in ("CASUAL", "SUPERVISORY", "META"):
        return ["short_term_stream"]

    if mode == TraversalMode.STREAM_REPLAY:
        return ["short_term_stream"]

    if vibe_lower == "HISTORICAL":
        if "career_ledger" not in base_collections:
            base_collections.append("career_ledger")

    if vibe_lower == "TECHNICAL":
        if "behavioral_dna" not in base_collections:
            base_collections.append("behavioral_dna")

    if domain:
        domain_lower = domain.lower()
        if domain_lower in ("exp_tlm", "silicon", "tlm"):
            if "artifact_vault" not in base_collections:
                base_collections.append("artifact_vault")
        elif domain_lower in ("dna", "exp_dna", "exp_bkm", "sre"):
            if "behavioral_dna" not in base_collections:
                base_collections.append("behavioral_dna")
        elif domain_lower in ("forensics", "exp_for"):
            if "artifact_vault" not in base_collections:
                base_collections.append("artifact_vault")
        elif domain_lower == "lab_internal":
            if "behavioral_dna" not in base_collections:
                base_collections.append("behavioral_dna")
        elif domain_lower in ("work_history", "lab_history", "career"):
            if "career_ledger" not in base_collections:
                base_collections.append("career_ledger")

    seen: set[str] = set()
    result: list[str] = []
    for coll in base_collections:
        if coll not in seen:
            seen.add(coll)
            result.append(coll)

    return result


def resolve_multi_axis_collections(
    vibes: list[str] | None = None,
    domains: list[str] | None = None,
    target_domains: list[str] | None = None,
) -> list[str]:
    """[FEAT-692] Union target collections across all additive vibes and domains.

    Preserves first-seen order without duplicates. Used on hybrid edge-case
    turns where multiple triage voters returned distinct domains/vibes.
    """
    seen: set[str] = set()
    merged: list[str] = []
    for tok in (target_domains or []):
        low = str(tok or "").strip().lower()
        if not low:
            continue
        cols = [low] if low in _KNOWN_CHROMA_COLLECTIONS else _DOMAIN_COLLECTION_MAP.get(low, [])
        for c in cols:
            if c not in seen:
                seen.add(c)
                merged.append(c)

    for d in (domains or []):
        d_low = str(d or "").strip().lower()
        for c in _DOMAIN_COLLECTION_MAP.get(d_low, []):
            if c not in seen:
                seen.add(c)
                merged.append(c)

    for v in (vibes or []):
        v_up = str(v or "").strip().upper()
        if v_up == "HISTORICAL" and "career_ledger" not in seen:
            seen.add("career_ledger")
            merged.append("career_ledger")
        elif v_up in ("TECHNICAL", "OPERATIONAL", "FORENSIC") and "behavioral_dna" not in seen:
            seen.add("behavioral_dna")
            merged.append("behavioral_dna")

    return merged


# ─── Convenience Aliases ────────────────────────────────────────────────────


def get_temporal_bounds(query: str) -> dict[str, Any] | None:
    """
    Quick extraction of temporal bounds from a query string.

    Returns None if no temporal anchors found.
    """
    temporal = extract_temporal_anchors(query)
    if not temporal["has_temporal"]:
        return None

    if temporal["years"]:
        return {
            "type": "year_range",
            "start_year": min(temporal["years"]),
            "end_year": max(temporal["years"]),
        }
    elif temporal["sprints"]:
        return {
            "type": "sprint_range",
            "sprints": temporal["sprints"],
        }
    elif temporal["eras"]:
        return {
            "type": "era",
            "eras": temporal["eras"],
        }
    return None


def is_temporal_query(query: str) -> bool:
    """Check if a query contains temporal anchors (years, sprints, eras)."""
    return extract_temporal_anchors(query)["has_temporal"]
