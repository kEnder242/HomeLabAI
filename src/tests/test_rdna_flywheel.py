# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
Unit Test Suite for [LOOP-003 / SPR-117.6]:
Self-Learning RDNA Flywheel Core & Two-Tier ChromaDB Sync.
"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from logic.rdna_flywheel import (
    FLYWHEEL_SOURCE_TAG,
    build_chroma_records,
    count_gem_edges,
    load_flywheel_cache,
    promote_graduated_gem_to_rdna,
    promote_upvote_to_rdna,
    purge_rdna_entry,
    record_round_table_candidate,
    seed_top_gems,
    synthesize_rdna_card,
)


class MockRdnaCollection:
    def __init__(self, initial=None):
        self.store = {}  # id -> {"document": str, "metadata": dict}
        for item in initial or []:
            self.store[item["id"]] = {
                "document": item["document"],
                "metadata": dict(item["metadata"]),
            }

    def upsert(self, ids, documents, metadatas):
        for i, d, m in zip(ids, documents, metadatas):
            self.store[i] = {"document": d, "metadata": dict(m)}

    add = upsert

    def delete(self, ids=None, where=None):
        if ids:
            for i in ids:
                self.store.pop(i, None)
        if where:
            to_del = []
            for k, v in self.store.items():
                if all(v["metadata"].get(wk) == wv for wk, wv in where.items()):
                    to_del.append(k)
            for k in to_del:
                self.store.pop(k, None)

    def query(self, query_texts, n_results=1):
        q = query_texts[0].lower()
        q_tokens = set(w for w in q.split() if len(w) > 2)
        scored = []
        for doc_id, rec in self.store.items():
            txt = (rec["metadata"].get("question_text", "") + " " + rec["document"]).lower()
            t_tokens = set(w for w in txt.split() if len(w) > 2)
            if not q_tokens or not t_tokens:
                dist = 0.99
            else:
                inter = len(q_tokens & t_tokens)
                union = len(q_tokens | t_tokens)
                dist = round(1.0 - (inter / union), 4) if union else 0.99
                # Exact question match -> very tight distance
                if rec["metadata"].get("question_text", "").lower().strip() == q.strip():
                    dist = 0.05
            scored.append((dist, doc_id, rec["metadata"]))
        scored.sort(key=lambda x: x[0])
        top = scored[:n_results]
        return {
            "ids": [[x[1] for x in top]],
            "distances": [[x[0] for x in top]],
            "metadatas": [[x[2] for x in top]],
        }


class MockChromaClient:
    def __init__(self, initial=None):
        self.col = MockRdnaCollection(initial=initial)

    def get_collection(self, name):
        assert name == "rdna"
        return self.col

    def get_or_create_collection(self, name):
        assert name == "rdna"
        return self.col


def _valid_llm_json(question="How does the nightly swap flush recover memory safely?"):
    return json.dumps(
        {
            "question": question,
            "question_variants": [
                "Why did the headroom proxy swap flush fail under systemd?",
                "How do you inject user D-Bus env for swap residency flush?",
                "How is headroom swap memory reclaimed during nightly maintenance?",
            ],
            "intent_category": "lab_operations",
            "tags": ["swap-flush", "dbus", "nightly-forge"],
        }
    )


def test_bkm015_pure_llm_fail_closed_zero_templates(tmp_path):
    """LLM offline or invalid JSON MUST fail closed and write zero cards (BKM-015)."""
    target = {"collection": "feature_dna", "id": "FEAT-665", "title": "Swap Residency Flush"}
    assert synthesize_rdna_card("Swap flush details", target, llm_fn=lambda _: None) is None
    assert synthesize_rdna_card("Swap flush details", target, llm_fn=lambda _: "not json") is None
    assert (
        synthesize_rdna_card(
            "Swap flush details",
            target,
            llm_fn=lambda _: json.dumps({"question": "Short?", "question_variants": []}),
        )
        is None
    )

    cache_path = str(tmp_path / "fw.json")
    client = MockChromaClient()
    res = promote_upvote_to_rdna(
        query="How does swap residency flush work?",
        response="Uses FEAT-665 with user D-Bus env injection.",
        target_dna=target,
        llm_fn=lambda _: None,
        client=client,
        cache_path=cache_path,
    )
    assert res["promoted"] is False
    assert res["action"] == "deferred_llm_offline"
    assert load_flywheel_cache(cache_path)["active_cards"] == []
    assert len(client.col.store) == 0


def test_round_table_quality_gates_reject_low_signal(tmp_path):
    """Low critic score, slop, dirty wire_truth, casual vibe, or missing target_dna reject."""
    cache_path = str(tmp_path / "fw.json")
    client = MockChromaClient()
    base = dict(
        query="How does FEAT-665 swap flush work across systemd units?",
        strategic_response="FEAT-665 injects XDG_RUNTIME_DIR before restarting headroom-proxy.",
        focus_context="[FEAT-665] Swap Residency Flush",
        critic_score=4,
        slop_found=False,
        wire_truth={"format_bleed_detected": False, "wire_delta_mismatch": False},
        vibe="TECHNICAL",
        llm_fn=lambda _: _valid_llm_json(),
        client=client,
        cache_path=cache_path,
    )

    assert record_round_table_candidate(**{**base, "critic_score": 3})["reason"] == "low_critic_quality"
    assert record_round_table_candidate(**{**base, "critic_score": 0.75})["reason"] == "low_critic_quality"
    assert record_round_table_candidate(**{**base, "slop_found": True})["reason"] == "low_critic_quality"
    assert (
        record_round_table_candidate(
            **{**base, "wire_truth": {"format_bleed_detected": True, "wire_delta_mismatch": False}}
        )["reason"]
        == "wire_truth_dirty"
    )
    assert record_round_table_candidate(**{**base, "vibe": "CASUAL"})["reason"] == "casual_vibe"
    assert (
        record_round_table_candidate(
            **{**base, "strategic_response": "No anchor mentioned here", "focus_context": ""}
        )["reason"]
        == "missing_target_dna"
    )
    assert load_flywheel_cache(cache_path)["pending_candidates"] == []


def test_round_table_two_hit_recurrence_promotes_and_upserts(tmp_path):
    """1st novel hit stages; 2nd matching hit synthesizes via LLM, promotes, and upserts."""
    cache_path = str(tmp_path / "fw.json")
    client = MockChromaClient()
    llm_calls = []

    def fake_llm(prompt):
        llm_calls.append(prompt)
        return _valid_llm_json()

    r1 = record_round_table_candidate(
        query="How does nightly swap flush recover headroom memory?",
        strategic_response="FEAT-665 injects D-Bus session env and verifies MainPID change.",
        focus_context="[FEAT-665] Swap Residency Flush",
        critic_score=4,
        wire_truth={"format_bleed_detected": False, "wire_delta_mismatch": False},
        vibe="TECHNICAL",
        request_id="REQ-1",
        llm_fn=fake_llm,
        client=client,
        cache_path=cache_path,
    )
    assert r1["action"] == "staged_candidate"
    assert r1["hits"] == 1
    assert len(llm_calls) == 0

    r2 = record_round_table_candidate(
        query="How does nightly swap flush recover headroom memory safely?",
        strategic_response="FEAT-665 verifies MainPID change after headroom-proxy restart.",
        focus_context="[FEAT-665] Swap Residency Flush",
        critic_score=5,
        wire_truth={"format_bleed_detected": False, "wire_delta_mismatch": False},
        vibe="TECHNICAL",
        request_id="REQ-2",
        llm_fn=fake_llm,
        client=client,
        cache_path=cache_path,
    )
    assert r2["action"] == "promoted"
    assert len(llm_calls) == 1
    card = r2["card"]
    assert card["id"] == "RDNA-FW-001"
    assert card["target_dna"]["id"] == "FEAT-665"
    assert card["target_dna"]["collection"] == "feature_dna"

    persisted = load_flywheel_cache(cache_path)
    assert len(persisted["active_cards"]) == 1
    assert len(persisted["pending_candidates"]) == 0
    assert "RDNA-FW-001_primary" in client.col.store
    meta = client.col.store["RDNA-FW-001_primary"]["metadata"]
    assert meta["source"] == FLYWHEEL_SOURCE_TAG
    assert meta["target_dna_id"] == "FEAT-665"
    assert meta["type"] == "RDNA"


def test_semantic_dedupe_merges_variant_instead_of_colliding(tmp_path):
    """Near-duplicate query (<0.25 dist) for same target_dna merges variant instead of sibling."""
    cache_path = str(tmp_path / "fw.json")
    client = MockChromaClient()

    up = promote_upvote_to_rdna(
        query="How does nightly swap flush recover memory safely?",
        response="Uses FEAT-665 with D-Bus session injection.",
        request_id="REQ-UP1",
        llm_fn=lambda _: _valid_llm_json("How does nightly swap flush recover memory safely?"),
        client=client,
        cache_path=cache_path,
    )
    assert up["promoted"] is True
    assert len(load_flywheel_cache(cache_path)["active_cards"]) == 1

    # Nearly identical query targeting FEAT-665 -> merges as variant rather than creating RDNA-FW-002
    r_dup = record_round_table_candidate(
        query="How does nightly swap flush recover memory safely?",
        strategic_response="FEAT-665 restarts headroom-proxy with user D-Bus.",
        critic_score=5,
        vibe="TECHNICAL",
        llm_fn=lambda _: _valid_llm_json(),
        client=client,
        cache_path=cache_path,
    )
    assert r_dup["action"] == "merged_variant"
    assert len(load_flywheel_cache(cache_path)["active_cards"]) == 1


def test_upvote_persists_and_downvote_purges_only_flywheel(tmp_path):
    """Upvote persists to cache+Chroma; downvote purges flywheel but NEVER touches curated RDNA."""
    cache_path = str(tmp_path / "fw.json")
    curated_doc = {
        "id": "RDNA-002_primary",
        "document": "Question: What is your philosophy on agentic AI workflows?",
        "metadata": {
            "rdna_id": "RDNA-002",
            "question_text": "What is your philosophy on agentic AI workflows?",
            "target_dna_id": "PHL-002",
            "source": "rdna_questions.json",
            "type": "RDNA",
        },
    }
    client = MockChromaClient(initial=[curated_doc])

    # 1. Downvote on curated query must NOT delete curated RDNA-002
    purge_curated = purge_rdna_entry(
        query="What is your philosophy on agentic AI workflows?",
        client=client,
        cache_path=cache_path,
    )
    assert purge_curated["purged"] is False
    assert "RDNA-002_primary" in client.col.store

    # 2. Upvote creates flywheel card; downvote purges it from BOTH Chroma & disk cache
    up = promote_upvote_to_rdna(
        query="How does nightly swap flush recover memory safely?",
        response="FEAT-665 D-Bus injection recovers headroom swap.",
        request_id="REQ-77",
        llm_fn=lambda _: _valid_llm_json("How does nightly swap flush recover memory safely?"),
        client=client,
        cache_path=cache_path,
    )
    assert up["promoted"] is True
    assert "RDNA-FW-001_primary" in client.col.store

    purge_fw = purge_rdna_entry(
        query="How does nightly swap flush recover memory safely?",
        client=client,
        cache_path=cache_path,
    )
    assert purge_fw["purged"] is True
    assert "RDNA-FW-001_primary" not in client.col.store
    assert load_flywheel_cache(cache_path)["active_cards"] == []
    assert "RDNA-002_primary" in client.col.store


def test_gem_graduation_gates_and_seed_top_gems(tmp_path):
    """Rejects diminishing_returns_l0 and <3 edges; promotes mastery_convergence with >=3 edges."""
    cache_path = str(tmp_path / "fw.json")
    client = MockChromaClient()

    gem = {
        "id": "GEM-99aa",
        "date": "2018-06-15",
        "summary": "Harness-less VR power transient characterization via PECI",
        "evidence": "Measured worst-case transients without physical probe harness.",
        "tags": ["peci", "vr-power", "telemetry"],
        "rank": 5,
        "refinement_level": 3,
        "is_saturated": True,
    }
    label = f"{gem['date']}: {gem['summary'][:60]}"
    graph_2 = [{"source": label, "target": f"anchor_{i}"} for i in range(2)]
    graph_3 = [{"source": label, "target": f"anchor_{i}"} for i in range(3)]

    assert count_gem_edges(gem, graph_data=graph_3) == 3

    # Reject non-mastery saturation reason
    r_l0 = promote_graduated_gem_to_rdna(
        gem,
        saturation_reason="diminishing_returns_l0",
        graph_data=graph_3,
        llm_fn=lambda _: _valid_llm_json("How did you characterize VR power transients without a harness?"),
        client=client,
        cache_path=cache_path,
    )
    assert r_l0["action"] == "rejected"

    # Reject < 3 edges
    r_thin = promote_graduated_gem_to_rdna(
        gem,
        saturation_reason="mastery_convergence",
        graph_data=graph_2,
        llm_fn=lambda _: _valid_llm_json("How did you characterize VR power transients without a harness?"),
        client=client,
        cache_path=cache_path,
    )
    assert r_thin["action"] == "rejected"
    assert r_thin["reason"] == "insufficient_edges"

    # Promote mastery_convergence with >= 3 edges
    r_ok = promote_graduated_gem_to_rdna(
        gem,
        saturation_reason="mastery_convergence",
        graph_data=graph_3,
        llm_fn=lambda _: _valid_llm_json("How did you characterize VR power transients without a harness?"),
        client=client,
        cache_path=cache_path,
    )
    assert r_ok["action"] == "promoted"
    assert r_ok["card"]["target_dna"]["id"] == "GEM-99aa"

    # Re-running skips already promoted gem
    r_again = promote_graduated_gem_to_rdna(
        gem,
        saturation_reason="mastery_convergence",
        graph_data=graph_3,
        llm_fn=lambda _: _valid_llm_json("How did you characterize VR power transients without a harness?"),
        client=client,
        cache_path=cache_path,
    )
    assert r_again["action"] == "skipped_existing"

    # Also test seed_top_gems against synthetic annual JSON + graph file
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    gem2 = {**gem, "id": "GEM-88bb", "summary": "PCIe 3.0 LTSSM fallback proving JTAG on Haswell"}
    label2 = f"{gem2['date']}: {gem2['summary'][:60]}"
    (data_dir / "2018.json").write_text(json.dumps([gem, gem2]))
    graph_file = data_dir / "graph_relations.json"
    graph_file.write_text(
        json.dumps(graph_3 + [{"source": label2, "target": f"p_{i}"} for i in range(4)])
    )
    seed_res = seed_top_gems(
        limit=5,
        data_dir=str(data_dir),
        graph_path=str(graph_file),
        cache_path=cache_path,
        llm_fn=lambda _: _valid_llm_json("How did you prove JTAG programming on Haswell without pattern generators?"),
        client=client,
    )
    assert seed_res["promoted_count"] == 1
    assert seed_res["promoted_ids"] == ["RDNA-FW-002"]


def test_sync_chroma_dna_parse_rdna_supports_both_tiers(tmp_path):
    """sync_chroma_dna.parse_rdna parses both curated list and flywheel dict with distinct sources."""
    sync_path = Path("/home/jallred/Dev_Lab/Portfolio_Dev/sync_chroma_dna.py")
    spec = importlib.util.spec_from_file_location("sync_chroma_dna", sync_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    curated_file = tmp_path / "rdna_questions.json"
    curated_file.write_text(
        json.dumps(
            [
                {
                    "id": "RDNA-002",
                    "question": "What is your philosophy on agentic workflows?",
                    "intent_category": "interview_philosophy",
                    "question_variants": ["How do you delegate to agents?"],
                    "target_dna": {"collection": "philosophy_dna", "id": "PHL-002", "title": "Hippocampus"},
                    "confidence_floor": 0.75,
                    "metadata": {"tags": ["agents"]},
                }
            ]
        )
    )
    flywheel_file = tmp_path / "rdna_flywheel_cache.json"
    flywheel_file.write_text(
        json.dumps(
            {
                "version": 1,
                "active_cards": [
                    {
                        "id": "RDNA-FW-001",
                        "question": "How does swap flush work?",
                        "intent_category": "lab_operations",
                        "question_variants": ["Why did headroom swap stay high?"],
                        "target_dna": {"collection": "feature_dna", "id": "FEAT-665", "title": "Swap Flush"},
                        "confidence_floor": 0.75,
                        "metadata": {"tags": ["swap"]},
                    }
                ],
                "pending_candidates": [],
            }
        )
    )

    curated_items = mod.parse_rdna(str(curated_file), source_label="rdna_questions.json")
    fw_items = mod.parse_rdna(str(flywheel_file), source_label="rdna_flywheel_cache.json")

    assert len(curated_items) == 2
    assert all(x["metadata"]["source"] == "rdna_questions.json" for x in curated_items)
    assert len(fw_items) == 2
    assert all(x["metadata"]["source"] == "rdna_flywheel_cache.json" for x in fw_items)
    assert fw_items[0]["id"] == "RDNA-FW-001_primary"
