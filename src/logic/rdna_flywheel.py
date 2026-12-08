#!/usr/bin/env python3
# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[LOOP-003 / FEAT-630 / FEAT-633 / FEAT-634 / SPR-117.6]
Self-Learning RDNA Flywheel Core.

Architecture:
- Two-Tier Storage: Hand-curated Portfolio_Dev/dna/rdna_questions.json stays clean in git.
  Auto-generated cards & pending recurrence candidates persist to
  Portfolio_Dev/field_notes/data/rdna_flywheel_cache.json and upsert immediately into
  ChromaDB :8001 `rdna` (source="rdna_flywheel_cache.json").
- Pure-LLM RDNA Synthesis (BKM-015): Dedicated out-of-band LLM pass on local silicon
  (:8088 vLLM, fallback M5 Air :8002 `default`). Fail-closed (returns None / defers)
  when LLM is offline or returns invalid JSON — NEVER deterministic string templates.
- Ultra-Conservative Quality Gates:
  * Round Table: Critic >= 0.80 (>=4/5), slop_found=False, wire_truth clean, non-casual,
    cited target_dna present, rdna novelty (dist >= 0.35), and 2+ recurring hits in cluster.
  * Gem Graduation: saturation_reason == "mastery_convergence" (or explicit backfill) AND
    >= 3 edges in graph_relations.json.
  * Runner-Up Margin Guard: Near-duplicates (dist < 0.25) pointing to the same target_dna
    merge as a question_variant (capped at 5) instead of creating colliding siblings that
    would break speculative_triage's dist_2 - dist_1 >= 0.05 bypass gate.
"""

from __future__ import annotations

import argparse
import glob
import json
import logging
import os
import re
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

FLYWHEEL_CACHE_PATH = os.path.expanduser(
    "~/Dev_Lab/Portfolio_Dev/field_notes/data/rdna_flywheel_cache.json"
)
GRAPH_RELATIONS_PATH = os.path.expanduser(
    "~/Dev_Lab/Portfolio_Dev/field_notes/data/graph_relations.json"
)
ARCHIVE_DATA_DIR = os.path.expanduser("~/Dev_Lab/Portfolio_Dev/field_notes/data")
FLYWHEEL_SOURCE_TAG = "rdna_flywheel_cache.json"
CURATED_SOURCE_TAG = "rdna_questions.json"

DEFAULT_LLM_ENDPOINTS: list[tuple[str, str]] = [
    ("http://127.0.0.1:8088/v1/chat/completions", "local"),
    ("http://192.168.1.46:8002/v1/chat/completions", "default"),
]

CRITIC_SCORE_MIN = 0.80
NOVELTY_MIN_DIST = 0.35
DEDUPE_MERGE_DIST = 0.25
RECURRENCE_MATCH_DIST = 0.30
RECURRENCE_MIN_HITS = 2
MIN_GEM_EDGES = 3
MAX_VARIANTS = 5
MAX_PENDING_CANDIDATES = 200

_CASUAL_VIBES = {"casual", "greeting", "social", "banter", "chit_chat", "feedback"}

_PREFIX_TO_COLLECTION = {
    "WIS": "wisdom_dna",
    "PHL": "philosophy_dna",
    "FEAT": "feature_dna",
    "BKM": "behavioral_dna",
    "LAB": "behavioral_dna",
    "INS": "inspiration_dna",
    "GEM": "long_term_wisdom",
    "DISC": "wisdom_dna",
}

# [BKM-015:APPROVED_REGEX] Exact symbolic DNA anchor ID extraction after semantic intent is resolved
_DNA_ANCHOR_RE = re.compile(
    r"\b((?:WIS|PHL|FEAT|BKM|LAB|INS|DISC)-\d{3,4}(?:\.\d+)?|GEM-[A-Za-z0-9_-]{3,16})\b"
)

# [BKM-015:APPROVED_REGEX] Mechanical markdown code-fence stripping around LLM JSON payloads
_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

_STOPWORDS = {
    "the", "a", "an", "and", "or", "for", "to", "of", "in", "on", "at", "by", "with",
    "is", "are", "was", "were", "be", "been", "do", "does", "did", "how", "what",
    "why", "when", "where", "who", "you", "your", "we", "our", "it", "this", "that",
    "about", "from", "into", "can", "could", "should", "would", "me", "my",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_critic_score(score: float) -> float:
    val = float(score or 0.0)
    return val / 5.0 if val > 1.0 else val


def load_flywheel_cache(cache_path: str = FLYWHEEL_CACHE_PATH) -> dict[str, Any]:
    """Load persistent two-tier RDNA flywheel cache from disk."""
    default: dict[str, Any] = {
        "version": 1,
        "active_cards": [],
        "pending_candidates": [],
    }
    if not cache_path or not os.path.exists(cache_path):
        return default
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return default
        data.setdefault("version", 1)
        data.setdefault("active_cards", [])
        data.setdefault("pending_candidates", [])
        return data
    except Exception as e:
        logging.warning(f"[LOOP-003] Failed to read flywheel cache {cache_path}: {e}")
        return default


def save_flywheel_cache(data: dict[str, Any], cache_path: str = FLYWHEEL_CACHE_PATH) -> None:
    """Atomically write flywheel cache to disk via temp file + os.replace."""
    parent = os.path.dirname(os.path.abspath(cache_path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".rdna_fw_", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, cache_path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def extract_target_dna_from_text(text: str) -> dict[str, str] | None:
    """Extract first canonical DNA anchor ID from evidence/response text."""
    if not text:
        return None
    match = _DNA_ANCHOR_RE.search(text)
    if not match:
        return None
    dna_id = match.group(1)
    prefix = dna_id.split("-", 1)[0].upper()
    collection = _PREFIX_TO_COLLECTION.get(prefix, "wisdom_dna")
    return {"collection": collection, "id": dna_id, "title": dna_id}


def _next_flywheel_id(cache_data: dict[str, Any]) -> str:
    max_num = 0
    for card in cache_data.get("active_cards", []):
        cid = str(card.get("id", ""))
        m = re.match(r"^RDNA-FW-(\d+)$", cid)
        if m:
            max_num = max(max_num, int(m.group(1)))
    return f"RDNA-FW-{max_num + 1:03d}"


def _build_synthesis_prompt(
    source_text: str,
    target_dna: dict[str, Any],
    seed_queries: list[str] | None = None,
) -> str:
    target_col = target_dna.get("collection", "wisdom_dna")
    target_id = target_dna.get("id", "")
    target_title = target_dna.get("title", "") or target_id
    seeds_block = ""
    if seed_queries:
        cleaned = [q.strip() for q in seed_queries if q and q.strip()]
        if cleaned:
            seeds_block = "\nObserved user queries that led to this anchor:\n" + "\n".join(
                f"- {q}" for q in cleaned[:5]
            )
    return (
        "You are synthesizing a Reverse DNA (RDNA) question-space routing card for a technical knowledge base.\n"
        "Given the authoritative engineering artifact below, produce a canonical question that a technical reviewer, "
        "interviewer, or engineer would ask when seeking this exact knowledge, plus 3-4 distinct natural phrasing variants.\n"
        f"Target DNA: [{target_col}] {target_id} - {target_title}\n"
        f"Artifact Content:\n{source_text[:1800]}\n"
        f"{seeds_block}\n\n"
        "Respond with ONLY valid JSON (no markdown prose) matching this exact schema:\n"
        "{\n"
        '  "question": "One crisp canonical technical question (<= 160 chars)",\n'
        '  "question_variants": ["Natural variant 1", "Natural variant 2", "Natural variant 3"],\n'
        '  "intent_category": "snake_case_category (e.g. systems_architecture, validation_methodology, silicon_debug, engineering_leadership, lab_operations)",\n'
        '  "tags": ["lowercase-tag-1", "lowercase-tag-2", "lowercase-tag-3"]\n'
        "}"
    )


def _call_local_llm(
    prompt: str,
    endpoints: list[tuple[str, str]] | None = None,
    timeout: float = 25.0,
) -> str | None:
    """Call local OpenAI-compatible silicon (:8088 vLLM, fallback M5 Air :8002)."""
    for url, model_name in (endpoints or DEFAULT_LLM_ENDPOINTS):
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [
                {
                    "role": "system",
                    "content": "You output strict JSON objects only. Never output commentary.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
            "max_tokens": 512,
            "response_format": {"type": "json_object"},
        }
        if ":8002" in url:
            payload["reasoning_effort"] = "minimal"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            choices = body.get("choices") or []
            if choices:
                content = (choices[0].get("message") or {}).get("content") or ""
                if content.strip():
                    return content.strip()
        except Exception as e:
            logging.debug(f"[LOOP-003] LLM endpoint {url} unavailable: {e}")
            continue
    return None


def _parse_synthesized_json(raw: str | dict[str, Any] | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    if isinstance(raw, dict):
        parsed = raw
    else:
        text = _JSON_FENCE_RE.sub("", str(raw).strip()).strip()
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            return None

    if not isinstance(parsed, dict):
        return None
    question = str(parsed.get("question") or "").strip()
    raw_variants = parsed.get("question_variants")
    if not question or len(question) < 10 or not isinstance(raw_variants, list):
        return None

    variants: list[str] = []
    seen = {question.lower()}
    for v in raw_variants:
        vs = str(v or "").strip()
        if len(vs) >= 8 and vs.lower() not in seen:
            seen.add(vs.lower())
            variants.append(vs)
        if len(variants) >= MAX_VARIANTS:
            break
    if len(variants) < 2:
        return None

    intent_category = str(parsed.get("intent_category") or "systems_architecture").strip()
    intent_category = re.sub(r"[^a-z0-9_]+", "_", intent_category.lower()).strip("_") or "systems_architecture"
    raw_tags = parsed.get("tags") or []
    tags = [
        re.sub(r"[^a-z0-9_-]+", "-", str(t).strip().lower()).strip("-")
        for t in (raw_tags if isinstance(raw_tags, list) else [])
        if str(t).strip()
    ]
    tags = [t for t in dict.fromkeys(tags) if t][:8]

    return {
        "question": question,
        "question_variants": variants,
        "intent_category": intent_category,
        "tags": tags,
    }


def synthesize_rdna_card(
    source_text: str,
    target_dna: dict[str, Any],
    seed_queries: list[str] | None = None,
    llm_fn: Callable[[str], Any] | None = None,
    timeout: float = 25.0,
) -> dict[str, Any] | None:
    """[BKM-015] Pure-LLM RDNA synthesis pass. Fail-closed (returns None) — never templates."""
    if not source_text or not source_text.strip() or not target_dna or not target_dna.get("id"):
        return None
    prompt = _build_synthesis_prompt(source_text, target_dna, seed_queries=seed_queries)
    try:
        raw = llm_fn(prompt) if llm_fn is not None else _call_local_llm(prompt, timeout=timeout)
    except Exception as e:
        logging.warning(f"[LOOP-003] LLM RDNA synthesis failed: {e}")
        return None
    return _parse_synthesized_json(raw)


def build_chroma_records(card: dict[str, Any]) -> list[dict[str, Any]]:
    """Build ChromaDB records matching sync_chroma_dna.py:parse_rdna schema exactly."""
    qid = card.get("id", "RDNA-FW-UNK")
    primary_q = card.get("question", "")
    intent_cat = card.get("intent_category", "systems_architecture")
    variants = card.get("question_variants", []) or []
    target_dna = card.get("target_dna", {}) or {}
    target_col = target_dna.get("collection", "wisdom_dna")
    target_id = target_dna.get("id", "")
    target_title = target_dna.get("title", "") or target_id
    confidence_floor = float(card.get("confidence_floor", 0.75))
    tags = (card.get("metadata") or {}).get("tags", []) or []

    records: list[dict[str, Any]] = []
    doc_primary = (
        f"Question: {primary_q}\n"
        f"Intent: {intent_cat}\n"
        f"Target DNA: [{target_col}] {target_id} - {target_title}\n"
        f"Tags: {', '.join(tags)}"
    )
    records.append(
        {
            "id": f"{qid}_primary",
            "document": doc_primary,
            "metadata": {
                "rdna_id": qid,
                "variant_type": "primary",
                "question_text": primary_q,
                "intent_category": intent_cat,
                "target_collection": target_col,
                "target_dna_id": target_id,
                "target_dna_title": target_title,
                "confidence_floor": confidence_floor,
                "tags": ",".join(tags),
                "source": FLYWHEEL_SOURCE_TAG,
                "type": "RDNA",
            },
        }
    )

    for idx, var in enumerate(variants[:MAX_VARIANTS]):
        doc_var = (
            f"Question Variant: {var}\n"
            f"Canonical Question: {primary_q}\n"
            f"Intent: {intent_cat}\n"
            f"Target DNA: [{target_col}] {target_id} - {target_title}\n"
            f"Tags: {', '.join(tags)}"
        )
        records.append(
            {
                "id": f"{qid}_v{idx + 1}",
                "document": doc_var,
                "metadata": {
                    "rdna_id": qid,
                    "variant_type": "synonym",
                    "question_text": var,
                    "canonical_question": primary_q,
                    "intent_category": intent_cat,
                    "target_collection": target_col,
                    "target_dna_id": target_id,
                    "target_dna_title": target_title,
                    "confidence_floor": confidence_floor,
                    "tags": ",".join(tags),
                    "source": FLYWHEEL_SOURCE_TAG,
                    "type": "RDNA",
                },
            }
        )
    return records


def _get_chroma_client(client=None):
    if client is not None:
        return client
    import chromadb

    return chromadb.HttpClient(host="127.0.0.1", port=8001)


def upsert_rdna_card_to_chroma(card: dict[str, Any], client=None) -> list[str]:
    """Upsert an RDNA flywheel card (primary + variants) into ChromaDB :8001 `rdna`."""
    records = build_chroma_records(card)
    if not records:
        return []
    c = _get_chroma_client(client)
    col = c.get_or_create_collection("rdna")
    ids = [r["id"] for r in records]
    docs = [r["document"] for r in records]
    metas = [r["metadata"] for r in records]
    if hasattr(col, "upsert"):
        col.upsert(ids=ids, documents=docs, metadatas=metas)
    else:
        col.add(ids=ids, documents=docs, metadatas=metas)
    return ids


def _query_nearest_rdna(query: str, client=None) -> tuple[float, dict[str, Any], str] | None:
    if not query or not query.strip():
        return None
    try:
        c = _get_chroma_client(client)
        col = c.get_collection("rdna")
        res = col.query(query_texts=[query[:300]], n_results=1)
        dists = (res.get("distances") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        ids = (res.get("ids") or [[]])[0]
        if dists and metas and ids:
            return float(dists[0]), metas[0] or {}, str(ids[0])
    except Exception as e:
        logging.debug(f"[LOOP-003] Nearest RDNA lookup skipped: {e}")
    return None


def _check_rdna_novelty_and_merge(
    query_text: str,
    target_dna: dict[str, Any],
    cache_data: dict[str, Any],
    client=None,
    cache_path: str = FLYWHEEL_CACHE_PATH,
) -> tuple[str, dict[str, Any] | None]:
    """Protect speculative_triage's dist_2 - dist_1 >= 0.05 runner-up margin.
    - If dist < DEDUPE_MERGE_DIST (0.25) & same target_dna & flywheel-owned: merge variant.
    - If dist < NOVELTY_MIN_DIST (0.35) & existing match: treat as already covered.
    - Otherwise: novel.
    """
    nearest = _query_nearest_rdna(query_text, client=client)
    if nearest is None:
        return "novel", None

    dist, meta, _doc_id = nearest
    existing_target_id = str(meta.get("target_dna_id") or "")
    existing_rdna_id = str(meta.get("rdna_id") or "")
    existing_source = str(meta.get("source") or "")
    target_id = str(target_dna.get("id") or "")

    if dist < DEDUPE_MERGE_DIST and target_id and existing_target_id == target_id:
        if existing_source == FLYWHEEL_SOURCE_TAG:
            for card in cache_data.get("active_cards", []):
                if card.get("id") == existing_rdna_id:
                    variants = list(card.get("question_variants") or [])
                    existing_lower = {card.get("question", "").lower()} | {v.lower() for v in variants}
                    clean_q = query_text.strip()
                    if clean_q.lower() not in existing_lower and len(variants) < MAX_VARIANTS:
                        variants.append(clean_q)
                        card["question_variants"] = variants
                        card.setdefault("metadata", {})["updated_at"] = _utc_now_iso()
                        save_flywheel_cache(cache_data, cache_path)
                        upsert_rdna_card_to_chroma(card, client=client)
                    return "merged", card
        return "duplicate", None

    if dist < NOVELTY_MIN_DIST:
        return "duplicate", None

    return "novel", None


def _query_token_distance(q1: str, q2: str) -> float:
    """Normalized Jaccard distance over content tokens for fast candidate cluster matching."""
    t1 = {w for w in re.findall(r"[a-z0-9]+", q1.lower()) if w not in _STOPWORDS and len(w) > 1}
    t2 = {w for w in re.findall(r"[a-z0-9]+", q2.lower()) if w not in _STOPWORDS and len(w) > 1}
    if not t1 or not t2:
        return 1.0
    inter = len(t1 & t2)
    union = len(t1 | t2)
    return 1.0 - (inter / union) if union else 1.0


def _queries_match_cluster(q1: str, q2: str, max_dist: float = RECURRENCE_MATCH_DIST) -> bool:
    if q1.strip().lower() == q2.strip().lower():
        return True
    # Try token Jaccard first (cheap, zero network, works identically in tests & runtime)
    if _query_token_distance(q1, q2) <= max_dist:
        return True
    # Optional fastembed cosine fallback if installed for paraphrases with disjoint tokens
    try:
        from fastembed import TextEmbedding

        model = TextEmbedding(model_name="sentence-transformers/all-MiniLM-L6-v2")
        vecs = list(model.embed([q1.strip(), q2.strip()]))
        if len(vecs) == 2:
            v1, v2 = vecs[0], vecs[1]
            dot = float(sum(a * b for a, b in zip(v1, v2)))
            n1 = float(sum(a * a for a in v1)) ** 0.5
            n2 = float(sum(b * b for b in v2)) ** 0.5
            if n1 > 0 and n2 > 0:
                cos_dist = 1.0 - (dot / (n1 * n2))
                return cos_dist <= max_dist
    except Exception:
        pass
    return False


def _materialize_card(
    cache_data: dict[str, Any],
    synthesized: dict[str, Any],
    target_dna: dict[str, Any],
    provenance: str,
    extra_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    card_id = _next_flywheel_id(cache_data)
    meta = {
        "tags": synthesized.get("tags", []),
        "created_at": _utc_now_iso(),
        "provenance": provenance,
    }
    if extra_meta:
        meta.update(extra_meta)
    return {
        "id": card_id,
        "question": synthesized["question"],
        "intent_category": synthesized["intent_category"],
        "question_variants": synthesized["question_variants"][:MAX_VARIANTS],
        "target_dna": {
            "collection": target_dna.get("collection", "wisdom_dna"),
            "id": target_dna.get("id", ""),
            "title": target_dna.get("title") or target_dna.get("id", ""),
        },
        "confidence_floor": 0.75,
        "metadata": meta,
    }


def record_round_table_candidate(
    query: str,
    strategic_response: str,
    focus_context: str = "",
    critic_score: float = 0.0,
    slop_found: bool = False,
    wire_truth: dict[str, Any] | None = None,
    vibe: str = "TECHNICAL",
    target_dna: dict[str, Any] | None = None,
    request_id: str = "",
    llm_fn: Callable[[str], Any] | None = None,
    client=None,
    cache_path: str = FLYWHEEL_CACHE_PATH,
) -> dict[str, Any]:
    """Emitter 1: Ultra-conservative Round Table post-turn 2x-recurrence flywheel gate."""
    if not query or len(query.strip()) < 8 or not strategic_response:
        return {"action": "rejected", "reason": "empty_payload"}

    norm_score = _normalize_critic_score(critic_score)
    if norm_score < CRITIC_SCORE_MIN or slop_found:
        return {
            "action": "rejected",
            "reason": "low_critic_quality",
            "score": round(norm_score, 3),
            "slop_found": bool(slop_found),
        }

    if wire_truth is not None:
        if wire_truth.get("format_bleed_detected") or wire_truth.get("wire_delta_mismatch"):
            return {"action": "rejected", "reason": "wire_truth_dirty"}

    if str(vibe or "").strip().lower() in _CASUAL_VIBES:
        return {"action": "rejected", "reason": "casual_vibe"}

    resolved_target = target_dna or extract_target_dna_from_text(
        f"{focus_context}\n{strategic_response}"
    )
    if not resolved_target or not resolved_target.get("id"):
        return {"action": "rejected", "reason": "missing_target_dna"}

    cache_data = load_flywheel_cache(cache_path)

    status, merged_card = _check_rdna_novelty_and_merge(
        query, resolved_target, cache_data, client=client, cache_path=cache_path
    )
    if status == "merged":
        return {"action": "merged_variant", "card": merged_card}
    if status == "duplicate":
        return {"action": "skipped_covered"}

    # Check pending_candidates for same target_dna cluster recurrence
    pending: list[dict[str, Any]] = cache_data.get("pending_candidates", [])
    matched_idx = None
    for idx, cand in enumerate(pending):
        if (cand.get("target_dna") or {}).get("id") != resolved_target["id"]:
            continue
        prior_queries = cand.get("queries") or []
        if any(_queries_match_cluster(query, pq) for pq in prior_queries):
            matched_idx = idx
            break

    if matched_idx is None:
        pending.append(
            {
                "target_dna": resolved_target,
                "queries": [query.strip()],
                "hits": 1,
                "last_response_snippet": strategic_response[:1200],
                "last_context_snippet": focus_context[:800],
                "first_seen": _utc_now_iso(),
                "last_seen": _utc_now_iso(),
                "request_ids": [request_id] if request_id else [],
            }
        )
        if len(pending) > MAX_PENDING_CANDIDATES:
            pending[:] = pending[-MAX_PENDING_CANDIDATES:]
        cache_data["pending_candidates"] = pending
        save_flywheel_cache(cache_data, cache_path)
        return {"action": "staged_candidate", "hits": 1, "target_dna_id": resolved_target["id"]}

    cand = pending[matched_idx]
    if query.strip() not in cand["queries"]:
        cand["queries"].append(query.strip())
    cand["hits"] = int(cand.get("hits", 1)) + 1
    cand["last_seen"] = _utc_now_iso()
    if request_id:
        cand.setdefault("request_ids", []).append(request_id)

    if cand["hits"] < RECURRENCE_MIN_HITS:
        save_flywheel_cache(cache_data, cache_path)
        return {"action": "staged_candidate", "hits": cand["hits"]}

    source_text = (
        f"{focus_context[:900]}\n\n{strategic_response[:900]}"
        if focus_context
        else strategic_response[:1800]
    )
    synthesized = synthesize_rdna_card(
        source_text=source_text,
        target_dna=resolved_target,
        seed_queries=cand["queries"],
        llm_fn=llm_fn,
    )
    if synthesized is None:
        save_flywheel_cache(cache_data, cache_path)
        return {"action": "deferred_llm_offline", "hits": cand["hits"]}

    card = _materialize_card(
        cache_data=cache_data,
        synthesized=synthesized,
        target_dna=resolved_target,
        provenance="round_table_recurrence",
        extra_meta={"recurrence_hits": cand["hits"], "request_id": request_id},
    )
    cache_data["active_cards"].append(card)
    pending.pop(matched_idx)
    cache_data["pending_candidates"] = pending
    save_flywheel_cache(cache_data, cache_path)
    chroma_ids = upsert_rdna_card_to_chroma(card, client=client)
    logging.info(
        f"[LOOP-003] Promoted recurring Round Table cluster -> {card['id']} "
        f"(target={resolved_target['id']}, vectors={len(chroma_ids)})"
    )
    return {"action": "promoted", "card": card, "chroma_ids": chroma_ids}


def promote_upvote_to_rdna(
    query: str,
    response: str,
    request_id: str = "",
    target_dna: dict[str, Any] | None = None,
    llm_fn: Callable[[str], Any] | None = None,
    client=None,
    cache_path: str = FLYWHEEL_CACHE_PATH,
) -> dict[str, Any]:
    """Emitter 2a ([FEAT-633]): Human Thumbs-Up bypasses 2x wait, synthesizes via LLM & persists."""
    if not query or not response or len(query.strip()) < 5:
        return {"promoted": False, "action": "rejected", "reason": "empty_payload"}

    resolved_target = target_dna or extract_target_dna_from_text(response) or {
        "collection": "wisdom_dna",
        "id": f"UPVOTE-{request_id[-6:] if request_id else int(time.time())}",
        "title": query.strip()[:80],
    }

    cache_data = load_flywheel_cache(cache_path)
    status, merged_card = _check_rdna_novelty_and_merge(
        query, resolved_target, cache_data, client=client, cache_path=cache_path
    )
    if status == "merged" and merged_card:
        return {"promoted": True, "action": "merged_variant", "id": merged_card["id"], "card": merged_card}

    synthesized = synthesize_rdna_card(
        source_text=f"Query: {query}\nVerified Answer: {response[:1500]}",
        target_dna=resolved_target,
        seed_queries=[query.strip()],
        llm_fn=llm_fn,
    )
    if synthesized is None:
        return {"promoted": False, "action": "deferred_llm_offline"}

    card = _materialize_card(
        cache_data=cache_data,
        synthesized=synthesized,
        target_dna=resolved_target,
        provenance="human_upvote",
        extra_meta={"request_id": request_id},
    )
    cache_data["active_cards"].append(card)
    save_flywheel_cache(cache_data, cache_path)
    chroma_ids = upsert_rdna_card_to_chroma(card, client=client)
    logging.info(f"[LOOP-003] [FEAT-633] Upvote promoted & persisted {card['id']}")
    return {"promoted": True, "action": "promoted", "id": card["id"], "card": card, "chroma_ids": chroma_ids}


def purge_rdna_entry(
    query: str,
    request_id: str = "",
    client=None,
    cache_path: str = FLYWHEEL_CACHE_PATH,
) -> dict[str, Any]:
    """Emitter 2b ([FEAT-634]): Downvote purges matching flywheel card from ChromaDB + disk cache.
    NEVER deletes hand-curated rdna_questions.json entries.
    """
    if not query or len(query.strip()) < 5:
        return {"purged": False, "reason": "empty_query"}

    purged_rdna_ids: set[str] = set()
    deleted_chroma_ids: list[str] = []

    try:
        c = _get_chroma_client(client)
        col = c.get_collection("rdna")
        res = col.query(query_texts=[query[:300]], n_results=3)
        dists = (res.get("distances") or [[]])[0]
        ids = (res.get("ids") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        for dist, doc_id, meta in zip(dists, ids, metas):
            if float(dist) > 0.45:
                continue
            m = meta or {}
            src = str(m.get("source") or "")
            is_flywheel = src == FLYWHEEL_SOURCE_TAG or str(doc_id).startswith("rdna_upvote_")
            if not is_flywheel:
                continue
            rdna_id = str(m.get("rdna_id") or "")
            if rdna_id:
                purged_rdna_ids.add(rdna_id)
            deleted_chroma_ids.append(str(doc_id))
        if purged_rdna_ids:
            # Also delete sibling variant vectors belonging to the same flywheel card
            for rid in list(purged_rdna_ids):
                try:
                    col.delete(where={"rdna_id": rid})
                except Exception:
                    pass
        if deleted_chroma_ids:
            try:
                col.delete(ids=deleted_chroma_ids)
            except Exception:
                pass
    except Exception as e:
        logging.warning(f"[LOOP-003] [FEAT-634] Chroma purge warning: {e}")

    cache_data = load_flywheel_cache(cache_path)
    before_active = len(cache_data.get("active_cards", []))
    before_pending = len(cache_data.get("pending_candidates", []))

    kept_active = []
    for card in cache_data.get("active_cards", []):
        cid = card.get("id", "")
        matches_id = cid in purged_rdna_ids
        matches_text = _queries_match_cluster(query, card.get("question", ""), max_dist=0.30) or any(
            _queries_match_cluster(query, v, max_dist=0.30)
            for v in (card.get("question_variants") or [])
        )
        if matches_id or matches_text:
            purged_rdna_ids.add(cid)
        else:
            kept_active.append(card)

    kept_pending = [
        cand
        for cand in cache_data.get("pending_candidates", [])
        if not any(_queries_match_cluster(query, pq, max_dist=0.30) for pq in (cand.get("queries") or []))
    ]

    cache_changed = (len(kept_active) != before_active) or (len(kept_pending) != before_pending)
    if cache_changed:
        cache_data["active_cards"] = kept_active
        cache_data["pending_candidates"] = kept_pending
        save_flywheel_cache(cache_data, cache_path)

    purged = bool(deleted_chroma_ids or cache_changed)
    return {
        "purged": purged,
        "purged_rdna_ids": sorted(rid for rid in purged_rdna_ids if rid),
        "deleted_chroma_ids": deleted_chroma_ids,
        "removed_active": before_active - len(kept_active),
        "removed_pending": before_pending - len(kept_pending),
    }


def _load_graph_relations(graph_path: str = GRAPH_RELATIONS_PATH) -> list[dict[str, Any]]:
    if not graph_path or not os.path.exists(graph_path):
        return []
    try:
        with open(graph_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            return data.get("edges") or data.get("links") or []
    except Exception as e:
        logging.warning(f"[LOOP-003] Failed to read graph relations {graph_path}: {e}")
    return []


def count_gem_edges(
    gem: dict[str, Any],
    graph_data: list[dict[str, Any]] | None = None,
    graph_path: str = GRAPH_RELATIONS_PATH,
) -> int:
    """Count graph edges linked to this gem in graph_relations.json."""
    edges = graph_data if graph_data is not None else _load_graph_relations(graph_path)
    if not edges:
        return 0
    gem_id = str(gem.get("id") or gem.get("gem_id") or "").strip().lower()
    label = f"{gem.get('date', 'UNKNOWN')}: {gem.get('summary', '')[:60]}".strip().lower()
    count = 0
    for r in edges:
        if not isinstance(r, dict):
            continue
        src = str(r.get("source") or "").lower()
        tgt = str(r.get("target") or "").lower()
        if (label and (label in src or label in tgt)) or (gem_id and (gem_id == src or gem_id == tgt)):
            count += 1
    return count


def promote_graduated_gem_to_rdna(
    gem: dict[str, Any],
    saturation_reason: str | None = None,
    graph_data: list[dict[str, Any]] | None = None,
    llm_fn: Callable[[str], Any] | None = None,
    client=None,
    cache_path: str = FLYWHEEL_CACHE_PATH,
    graph_path: str = GRAPH_RELATIONS_PATH,
    allow_backfill: bool = False,
) -> dict[str, Any]:
    """Emitter 3: Promote mastery_convergence (>=3 edges) graduated gem via pure-LLM RDNA synthesis."""
    if not allow_backfill and saturation_reason != "mastery_convergence":
        return {"action": "rejected", "reason": f"saturation_reason={saturation_reason}"}

    edge_count = count_gem_edges(gem, graph_data=graph_data, graph_path=graph_path)
    if edge_count < MIN_GEM_EDGES:
        return {"action": "rejected", "reason": "insufficient_edges", "edge_count": edge_count}

    gem_id = str(gem.get("id") or gem.get("gem_id") or "").strip()
    if not gem_id:
        return {"action": "rejected", "reason": "missing_gem_id"}

    cache_data = load_flywheel_cache(cache_path)
    for existing in cache_data.get("active_cards", []):
        if (existing.get("target_dna") or {}).get("id") == gem_id:
            return {"action": "skipped_existing", "id": existing.get("id"), "gem_id": gem_id}

    summary = str(gem.get("summary") or "").strip()
    evidence = str(gem.get("evidence") or "").strip()
    tags = gem.get("tags") or []
    target_dna = {
        "collection": "long_term_wisdom",
        "id": gem_id,
        "title": summary[:120] if summary else gem_id,
    }
    source_text = (
        f"Date: {gem.get('date', 'UNKNOWN')}\n"
        f"Summary: {summary}\n"
        f"Evidence: {evidence[:1200]}\n"
        f"Tags: {', '.join(str(t) for t in tags)}"
    )

    synthesized = synthesize_rdna_card(
        source_text=source_text,
        target_dna=target_dna,
        llm_fn=llm_fn,
    )
    if synthesized is None:
        return {"action": "deferred_llm_offline", "gem_id": gem_id}

    status, merged_card = _check_rdna_novelty_and_merge(
        synthesized["question"], target_dna, cache_data, client=client, cache_path=cache_path
    )
    if status == "merged":
        return {"action": "merged_variant", "card": merged_card, "gem_id": gem_id}
    if status == "duplicate":
        return {"action": "skipped_covered", "gem_id": gem_id}

    card = _materialize_card(
        cache_data=cache_data,
        synthesized=synthesized,
        target_dna=target_dna,
        provenance="gem_backfill" if allow_backfill else "gem_mastery_graduation",
        extra_meta={"edge_count": edge_count, "rank": gem.get("rank", 0), "date": gem.get("date", "")},
    )
    cache_data["active_cards"].append(card)
    save_flywheel_cache(cache_data, cache_path)
    chroma_ids = upsert_rdna_card_to_chroma(card, client=client)
    logging.info(
        f"[LOOP-003] Promoted gem {gem_id} (edges={edge_count}) -> {card['id']} ({len(chroma_ids)} vectors)"
    )
    return {"action": "promoted", "card": card, "gem_id": gem_id, "chroma_ids": chroma_ids}


def seed_top_gems(
    limit: int = 10,
    data_dir: str = ARCHIVE_DATA_DIR,
    graph_path: str = GRAPH_RELATIONS_PATH,
    cache_path: str = FLYWHEEL_CACHE_PATH,
    llm_fn: Callable[[str], Any] | None = None,
    client=None,
) -> dict[str, Any]:
    """One-time/CLI backfill for the top-N existing >=3-edge saturated gems."""
    graph_data = _load_graph_relations(graph_path)
    candidates: list[tuple[tuple[int, int, int], dict[str, Any]]] = []

    for path in sorted(glob.glob(os.path.join(data_dir, "20*.json"))):
        if "::" in os.path.basename(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                items = json.load(f)
        except Exception:
            continue
        if not isinstance(items, list):
            continue
        for g in items:
            if not isinstance(g, dict):
                continue
            is_sat = bool(
                g.get("is_saturated")
                or str(g.get("status", "")).upper() == "SATURATED"
                or int(g.get("refinement_level", 0) or 0) >= 3
            )
            if not is_sat:
                continue
            ec = count_gem_edges(g, graph_data=graph_data)
            if ec < MIN_GEM_EDGES:
                continue
            rank = int(g.get("rank", 0) or 0)
            ref_lvl = int(g.get("refinement_level", 0) or 0)
            candidates.append(((ec, rank, ref_lvl), g))

    candidates.sort(key=lambda x: x[0], reverse=True)
    promoted = []
    skipped = []
    deferred = []

    for (_score_tuple, gem) in candidates:
        if len(promoted) >= limit:
            break
        res = promote_graduated_gem_to_rdna(
            gem=gem,
            saturation_reason="mastery_convergence",
            graph_data=graph_data,
            llm_fn=llm_fn,
            client=client,
            cache_path=cache_path,
            allow_backfill=True,
        )
        action = res.get("action")
        if action == "promoted":
            promoted.append(res["card"]["id"])
        elif action == "deferred_llm_offline":
            deferred.append(gem.get("id"))
        else:
            skipped.append({"gem_id": gem.get("id"), "action": action})

    return {
        "eligible_pool": len(candidates),
        "promoted_count": len(promoted),
        "promoted_ids": promoted,
        "skipped_count": len(skipped),
        "deferred_count": len(deferred),
    }


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    parser = argparse.ArgumentParser(description="LOOP-003 Self-Learning RDNA Flywheel CLI")
    parser.add_argument("--seed-top", type=int, default=0, help="Seed top N saturated >=3-edge gems")
    parser.add_argument("--stats", action="store_true", help="Print flywheel cache statistics")
    parser.add_argument("--cache-path", default=FLYWHEEL_CACHE_PATH, help="Override flywheel cache path")
    args = parser.parse_args()

    if args.seed_top > 0:
        report = seed_top_gems(limit=args.seed_top, cache_path=args.cache_path)
        print(json.dumps(report, indent=2))
        return 0

    if args.stats or args.seed_top == 0:
        data = load_flywheel_cache(args.cache_path)
        print(
            json.dumps(
                {
                    "cache_path": args.cache_path,
                    "active_cards": len(data.get("active_cards", [])),
                    "pending_candidates": len(data.get("pending_candidates", [])),
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
