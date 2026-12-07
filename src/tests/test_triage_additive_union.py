# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""
[STORY 117.3] Configurable Multi-Node Triage Additive Union Chicken Bit.

Covers Anchor 3:
- triage_additive_union config loading + JSON validity
- _load_triage_union_config defaults
- merge_triage_candidates (authority, target_domains union, scalar combiner, stamps)
- SpeculativeTriageRelay union chicken bit OFF -> legacy race unchanged
- SpeculativeTriageRelay union enabled -> additive merge
- relay grace timing bound (5.0s cold remote + 20ms fast local < 0.5s)
- graceful handling of one failing / None candidate
- both failing -> (None, None)
"""
import asyncio
import json
import os
import sys

import pytest

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

INFRA_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "config", "infrastructure.json")

import logic.speculative_triage as spec_mod
from logic.speculative_triage import (
    SpeculativeTriageRelay,
    _load_triage_union_config,
    merge_triage_candidates,
)


# --------------------------------------------------------------------------- #
# Mocks
# --------------------------------------------------------------------------- #
async def mock_broadcast(payload):
    pass


async def mock_none(query, context, schema, request_id):
    return None


async def mock_exception(query, context, schema, request_id):
    raise RuntimeError("engine failure")


def _make_triage(vibe, importance=0.5, intrigue=0.5, casual=0.5,
                 target_domains=None):
    t = {
        "vibe": vibe,
        "addressed_to": "BRAIN",
        "importance": importance,
        "intrigue": intrigue,
        "casual": casual,
        "situation": f"{vibe} situation",
    }
    if target_domains is not None:
        t["target_domains"] = target_domains
    return t


# --------------------------------------------------------------------------- #
# Config / JSON validity (Anchor 3)
# --------------------------------------------------------------------------- #
def test_infrastructure_json_is_valid_and_contains_union_block():
    with open(INFRA_PATH) as f:
        data = json.load(f)
    block = data["triage_additive_union"]
    assert block["enabled"] is True
    assert block["grace_window_ms"] == 2000
    assert block["tri_triage"] is True
    # preferred_triage_engine stays immediately before the new block
    keys = list(data.keys())
    i = keys.index("triage_additive_union")
    assert keys[i - 1] == "preferred_triage_engine"


def test_load_triage_union_config_defaults():
    cfg = _load_triage_union_config()
    assert cfg == {"enabled": True, "grace_window_ms": 2000, "tri_triage": True}


# --------------------------------------------------------------------------- #
# merge_triage_candidates (Anchor 3)
# --------------------------------------------------------------------------- #
def test_merge_uses_highest_authority_as_base():
    deep = _make_triage("TECHNICAL", importance=0.4, intrigue=0.2, casual=0.8)
    vllm = _make_triage("CASUAL", importance=0.9, intrigue=0.9, casual=0.1,
                        target_domains=["alpha", "beta"])
    merged, winner = merge_triage_candidates([("deep_thought", deep), ("vllm", vllm)])
    assert winner == "deep_thought"
    assert merged["vibe"] == "TECHNICAL"
    assert merged["target_domains"] == ["alpha", "beta"]
    assert merged["importance"] == 0.9  # max
    assert merged["intrigue"] == 0.9    # max
    assert merged["casual"] == 0.1      # min
    assert merged["triage_union_applied"] is True
    assert merged["triage_union_voters"] == ["deep_thought", "vllm"]


def test_merge_target_domains_order_preserved_dedup_stripped():
    a = _make_triage("X", target_domains=["  alpha ", "beta", "", "alpha"])
    b = _make_triage("Y", target_domains=["beta ", "gamma", "  ", "gamma"])
    merged, _ = merge_triage_candidates([("other", a), ("deep_thought", b)])
    # deep_thought authority 2 wins as base -> Y
    assert merged["vibe"] == "Y"
    assert merged["target_domains"] == ["alpha", "beta", "gamma"]
    assert merged["triage_union_voters"] == ["other", "deep_thought"]


def test_merge_single_candidate_no_stamp():
    single = _make_triage("TECHNICAL", target_domains=["a"])
    merged, winner = merge_triage_candidates([("deep_thought", single)])
    assert winner == "deep_thought"
    assert merged["triage_union_applied"] is False
    assert merged["triage_union_voters"] == ["deep_thought"]


def test_merge_empty_candidates():
    merged, winner = merge_triage_candidates([])
    assert merged == {}
    assert winner == ""


def test_merge_missing_target_domains():
    a = _make_triage("X")
    b = _make_triage("Y")
    merged, _ = merge_triage_candidates([("deep_thought", a), ("vllm", b)])
    assert merged["target_domains"] == []


# --------------------------------------------------------------------------- #
# SpeculativeTriageRelay union chicken bit (Anchor 3)
# --------------------------------------------------------------------------- #
async def _setup_union_relay(
    monkeypatch,
    deep_result=None,
    deep_sleep=0.0,
    deep_exc=False,
    vllm_result=None,
    vllm_sleep=0.0,
    vllm_exc=False,
    preferred="M5_AIR",
    triage_union_enabled=True,
    triage_union_grace_ms=200,
):
    # Monkeypatch remote target resolution to a non-LOCAL seat
    monkeypatch.setattr(spec_mod, "resolve_active_deep_thought_target",
                        lambda timeout=0.6: {"name": "M5_AIR", "host": "127.0.0.1", "port": 1})
    # Suppress RDNA HyDE bypass probe (requires ChromaDB/fastembed)
    monkeypatch.setattr(SpeculativeTriageRelay, "_maybe_rdna_hyde_bypass", lambda self, q: None)

    async def deep_fn(query, context, schema, request_id):
        if deep_exc:
            raise RuntimeError("deep fail")
        await asyncio.sleep(deep_sleep)
        return deep_result

    async def vllm_fn(query, context, schema, request_id):
        if vllm_exc:
            raise RuntimeError("vllm fail")
        await asyncio.sleep(vllm_sleep)
        return vllm_result

    relay = SpeculativeTriageRelay(
        mock_broadcast, deep_fn, vllm_fn, t_warmed=0.2,
        preferred_engine=preferred,
        triage_union_enabled=triage_union_enabled,
        triage_union_grace_ms=triage_union_grace_ms,
    )
    return relay


def test_relay_union_disabled_default_path(monkeypatch):
    """Chicken bit OFF -> legacy W_lead + FIRST_COMPLETED race runs unchanged."""
    async def _test():
        relay = await _setup_union_relay(
            monkeypatch,
            deep_result=_make_triage("TECHNICAL", importance=0.9),
            deep_sleep=0.01,   # fast, inside lead window (0.4s)
            vllm_result=_make_triage("CASUAL", importance=0.3),
            vllm_sleep=1.0,    # slow, would lose race
            triage_union_enabled=False,
        )
        result, winner = await relay.relay("test", {}, {}, "req1")
        assert winner == "deep_thought"
        assert result["situation"] == "TECHNICAL situation"
        # Union stamps should NOT appear (legacy path uses _finalize_payload directly)
        assert "triage_union_applied" not in result
        assert "triage_union_voters" not in result
    asyncio.run(_test())


def test_relay_union_enabled_merge_both_arrive(monkeypatch):
    """Union enabled -> both fast arrivals additively merged."""
    async def _test():
        relay = await _setup_union_relay(
            monkeypatch,
            deep_result=_make_triage("TECHNICAL", importance=0.4, intrigue=0.2, casual=0.8,
                                    target_domains=["alpha"]),
            deep_sleep=0.02,
            vllm_result=_make_triage("CASUAL", importance=0.9, intrigue=0.9, casual=0.1,
                                    target_domains=["beta", "gamma"]),
            vllm_sleep=0.02,
            triage_union_enabled=True,
            triage_union_grace_ms=200,
        )
        result, winner = await relay.relay("test", {}, {}, "req2")
        # deep_thought authority 2 > vllm 1, so deep wins as base
        assert winner == "deep_thought"
        assert result["triage_union_applied"] is True
        assert result["triage_union_voters"] == ["deep_thought", "vllm"]
        assert result["target_domains"] == ["alpha", "beta", "gamma"]
        assert result["importance"] == 0.9   # max
        assert result["intrigue"] == 0.9     # max
        assert result["casual"] == 0.1       # min
    asyncio.run(_test())


def test_relay_union_grace_timing_bound(monkeypatch):
    """5.0s cold remote + 20ms fast local -> returns in < 0.5s (grace bound)."""
    async def _test():
        relay = await _setup_union_relay(
            monkeypatch,
            deep_result=_make_triage("TECHNICAL", importance=0.8),
            deep_sleep=5.0,    # cold remote
            vllm_result=_make_triage("CASUAL", importance=0.6),
            vllm_sleep=0.02,   # fast local
            triage_union_enabled=True,
            triage_union_grace_ms=100,  # 100ms grace -> total ~120ms << 0.5s
        )
        # asyncio.wait_for enforces < 0.5s bound
        result, winner = await asyncio.wait_for(
            relay.relay("test", {}, {}, "req3"),
            timeout=0.5
        )
        assert winner == "vllm"
        assert result["triage_union_applied"] is False  # only one valid arrival
    asyncio.run(_test())


def test_relay_union_one_fails_gracefully(monkeypatch):
    """One candidate raises -> other merged without crash."""
    async def _test():
        relay = await _setup_union_relay(
            monkeypatch,
            deep_result=_make_triage("TECHNICAL", importance=0.8),
            deep_exc=True,            # deep raises
            vllm_result=_make_triage("CASUAL", importance=0.6),
            vllm_sleep=0.02,
            triage_union_enabled=True,
            triage_union_grace_ms=200,
        )
        result, winner = await relay.relay("test", {}, {}, "req4")
        assert winner == "vllm"
        assert result["triage_union_applied"] is False
    asyncio.run(_test())


def test_relay_union_one_returns_none_gracefully(monkeypatch):
    """One candidate returns None -> other merged without crash."""
    async def _test():
        relay = await _setup_union_relay(
            monkeypatch,
            deep_result=None,         # deep returns None
            vllm_result=_make_triage("CASUAL", importance=0.6),
            vllm_sleep=0.02,
            triage_union_enabled=True,
            triage_union_grace_ms=200,
        )
        result, winner = await relay.relay("test", {}, {}, "req5")
        assert winner == "vllm"
        assert result["triage_union_applied"] is False
    asyncio.run(_test())


def test_relay_union_both_fail(monkeypatch):
    """Both candidates fail/return None -> returns (None, None)."""
    async def _test():
        relay = await _setup_union_relay(
            monkeypatch,
            deep_exc=True,
            vllm_exc=True,
            triage_union_enabled=True,
            triage_union_grace_ms=200,
        )
        result, winner = await relay.relay("test", {}, {}, "req6")
        assert result is None
        assert winner is None
    asyncio.run(_test())


# --------------------------------------------------------------------------- #
# [FEAT-692] Additive Multi-Axis vibes/domains & ASAP Tri-Triage
# --------------------------------------------------------------------------- #
def test_feat692_unanimous_voters_collapse_to_length_one():
    """Matching voters produce length-1 vibes/domains with zero pile-up overhead."""
    a = {**_make_triage("HISTORICAL"), "domain": "work_history", "target_domains": ["career_ledger"]}
    b = {**_make_triage("HISTORICAL"), "domain": "work_history", "target_domains": ["career_ledger"]}
    merged, winner = merge_triage_candidates([("vllm", a), ("deep_thought", b)])
    assert winner == "deep_thought"
    assert merged["vibes"] == ["HISTORICAL"]
    assert merged["domains"] == ["work_history"]
    assert merged["target_domains"] == ["career_ledger"]


def test_feat692_edge_primer_composes_hybrid_vibes_and_domains():
    """Hybrid primer (live telemetry + historical career) piles up both vibes and domains."""
    from logic.cognitive_hub import format_context_intent, should_inject_career_bedrock
    from logic.traversal_dispatcher import resolve_multi_axis_collections

    vllm = {**_make_triage("OPERATIONAL", importance=0.8), "domain": "lab_internal", "target_domains": ["lab_internal"]}
    air = {**_make_triage("HISTORICAL", importance=0.85), "domain": "work_history", "target_domains": ["career_ledger"]}
    merged, winner = merge_triage_candidates([("vllm", vllm), ("deep_thought", air)])

    assert winner == "deep_thought"
    assert merged["vibe"] == "HISTORICAL"
    assert merged["domain"] == "work_history"
    assert merged["vibes"] == ["HISTORICAL", "OPERATIONAL"]
    assert merged["domains"] == ["work_history", "lab_internal"]

    # Downstream consumers compose BOTH perspectives cleanly
    assert should_inject_career_bedrock(
        "OPERATIONAL", "lab_internal", vibes=merged["vibes"], domains=merged["domains"]
    ) is True
    intent = format_context_intent(
        merged["vibe"], merged["domain"], vibes=merged["vibes"], domains=merged["domains"]
    )
    assert "past work history" in intent
    assert "live physical hardware state" in intent
    assert "career journey" in intent
    assert "active homelab itself" in intent

    cols = resolve_multi_axis_collections(vibes=merged["vibes"], domains=merged["domains"])
    assert "career_ledger" in cols
    assert "behavioral_dna" in cols
    assert "lab_infrastructure" in cols


def test_feat692_low_signal_noise_suppressed_unless_unanimous():
    """social/unclear does not pollute substantive domains, but unanimous social stays zero-RAG."""
    # Split: substantive + low-signal -> low-signal filtered out
    sub = {**_make_triage("HISTORICAL"), "domain": "work_history"}
    low = {**_make_triage("CASUAL"), "domain": "social"}
    merged, _ = merge_triage_candidates([("deep_thought", low), ("vllm", sub)])
    assert merged["vibes"] == ["HISTORICAL"]
    assert merged["domains"] == ["work_history"]
    assert merged["vibe"] == "HISTORICAL"
    assert merged["domain"] == "work_history"

    # Unanimous social -> preserved strictly
    s1 = {**_make_triage("CASUAL"), "domain": "social"}
    s2 = {**_make_triage("CASUAL"), "domain": "social"}
    merged_soc, _ = merge_triage_candidates([("deep_thought", s1), ("vllm", s2)])
    assert merged_soc["vibes"] == ["CASUAL"]
    assert merged_soc["domains"] == ["social"]


def test_feat692_asap_tri_triage_three_voters_and_authority_order(monkeypatch):
    """ASAP tri-triage launches vllm + kender + deep_thought at t=0 with deep_thought > kender > vllm."""
    async def _test():
        monkeypatch.setattr(
            spec_mod,
            "resolve_active_deep_thought_target",
            lambda timeout=0.6: {"name": "M5_AIR", "host": "127.0.0.1", "port": 1},
        )
        monkeypatch.setattr(SpeculativeTriageRelay, "_maybe_rdna_hyde_bypass", lambda self, q: None)

        async def vllm_fn(q, c, s, r):
            await asyncio.sleep(0.01)
            return {**_make_triage("OPERATIONAL", importance=0.7), "domain": "lab_internal", "target_domains": ["lab_infrastructure"]}

        async def kender_fn(q, c, s, r):
            await asyncio.sleep(0.03)
            return {**_make_triage("TECHNICAL", importance=0.8), "domain": "lab_internal", "target_domains": ["behavioral_dna"]}

        async def air_fn(q, c, s, r):
            await asyncio.sleep(0.05)
            return {**_make_triage("HISTORICAL", importance=0.9), "domain": "work_history", "target_domains": ["career_ledger"]}

        relay = SpeculativeTriageRelay(
            mock_broadcast,
            deep_thought_fn=air_fn,
            vllm_fn=vllm_fn,
            extra_voters={"kender": kender_fn},
            triage_union_enabled=True,
            triage_union_grace_ms=250,
            tri_triage_enabled=True,
        )
        result, winner = await relay.relay("hybrid query", {}, {}, "req-tri-1")
        assert winner == "deep_thought"
        assert result["triage_union_applied"] is True
        assert set(result["triage_union_voters"]) == {"vllm", "kender", "deep_thought"}
        assert result["vibes"] == ["HISTORICAL", "TECHNICAL", "OPERATIONAL"]
        assert result["domains"] == ["work_history", "lab_internal"]
        assert result["target_domains"] == ["lab_infrastructure", "behavioral_dna", "career_ledger"]

        # When Air is cold (5s), Kender (rank 2) beats vllm (rank 1) within grace window without hanging!
        async def slow_air(q, c, s, r):
            await asyncio.sleep(5.0)
            return {**_make_triage("HISTORICAL"), "domain": "work_history"}

        relay_cold = SpeculativeTriageRelay(
            mock_broadcast,
            deep_thought_fn=slow_air,
            vllm_fn=vllm_fn,
            extra_voters={"kender": kender_fn},
            triage_union_enabled=True,
            triage_union_grace_ms=120,
            tri_triage_enabled=True,
        )
        res2, win2 = await asyncio.wait_for(
            relay_cold.relay("hybrid query", {}, {}, "req-tri-2"), timeout=0.6
        )
        assert win2 == "kender"
        assert set(res2["triage_union_voters"]) == {"vllm", "kender"}
        assert res2["vibes"] == ["TECHNICAL", "OPERATIONAL"]

    asyncio.run(_test())


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
