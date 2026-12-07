"""[SPR-117.2 / SPR-117.8 / BKM-015 / VIBE-020] Collection-agnostic RAG flow & zero-RAG guard tests."""
import asyncio
from types import SimpleNamespace

import logic.cognitive_hub as ch
from logic.cognitive_hub import CognitiveHub, should_apply_strong_rag_soft_floor


def test_static_collection_allowlist_retired():
    """[SPR-117.8 / BKM-015] Static 8-collection allowlist is retired."""
    assert not hasattr(ch, "STRONG_RAG_ARCHIVE_COLLECTIONS")


def test_soft_floor_engages_for_any_strong_collection_hit():
    result = should_apply_strong_rag_soft_floor(
        "lab_internal", [], {"best_collection": "long_term_wisdom", "min_distance": 0.424}
    )
    assert result == ["long_term_wisdom"]

    # Collection-agnostic: works for newly introduced collections without code edits
    result_custom = should_apply_strong_rag_soft_floor(
        "lab_internal", [], {"best_collection": "sprint_retrospectives", "min_distance": 0.35}
    )
    assert result_custom == ["sprint_retrospectives"]


def test_soft_floor_skips_weak_hit():
    result = should_apply_strong_rag_soft_floor(
        "lab_internal", [], {"best_collection": "long_term_wisdom", "min_distance": 0.65}
    )
    assert result == []


def test_soft_floor_never_overrides_zero_rag_domains():
    for d in ("social", "feedback", "unclear"):
        result = should_apply_strong_rag_soft_floor(
            d, [], {"best_collection": "long_term_wisdom", "min_distance": 0.20}
        )
        assert result == []


class _FakeArchive:
    def __init__(self):
        self.called = False
        self.last_params = None

    async def call_tool(self, tool_name, params):
        self.called = True
        self.last_params = params
        return SimpleNamespace(content=[SimpleNamespace(text="")])


def _make_stub_hub(archive):
    hub = object.__new__(CognitiveHub)
    hub.residents = {"archive": archive}
    hub._rag_cache = {}

    async def _resolve_hyde_vector(turn, t_parsed, request_id="default"):
        return "hyde_vec", "RAW"

    async def _broadcast(payload):
        pass

    hub.resolve_hyde_vector = _resolve_hyde_vector
    hub.broadcast = _broadcast
    return hub


def test_fetch_rag_context_lab_internal_forwards_strong_hint():
    archive = _FakeArchive()
    hub = _make_stub_hub(archive)
    t_parsed = {"domain": "lab_internal", "target_domains": [], "vibe": "OPERATIONAL", "search_required": False}
    pre = {"best_collection": "long_term_wisdom", "min_distance": 0.424}
    asyncio.run(hub._fetch_rag_context("turn text", t_parsed, request_id="r", pre_triage=pre))
    assert archive.called is True
    assert archive.last_params["target_domains"] == ["long_term_wisdom"]


def test_fetch_rag_context_lab_internal_reaches_archive_without_zero_rag_trap():
    """[SPR-117.8] lab_internal flows cleanly to Archive RAG + Brain Gatekeeper even on weak pre-triage."""
    archive = _FakeArchive()
    hub = _make_stub_hub(archive)
    t_parsed = {"domain": "lab_internal", "target_domains": [], "vibe": "OPERATIONAL", "search_required": False}
    pre = {"best_collection": "long_term_wisdom", "min_distance": 0.65}
    asyncio.run(hub._fetch_rag_context("turn text", t_parsed, request_id="r", pre_triage=pre))
    assert archive.called is True
    assert "target_domains" not in archive.last_params


def test_fetch_rag_context_strict_zero_rag_on_social_feedback_unclear():
    """[FEAT-474 / FEAT-487 / SPR-117.8] social, feedback, unclear remain strictly zero-RAG."""
    for d in ("social", "feedback", "unclear"):
        archive = _FakeArchive()
        hub = _make_stub_hub(archive)
        t_parsed = {"domain": d, "target_domains": [], "vibe": "CASUAL", "search_required": False}
        pre = {"best_collection": "long_term_wisdom", "min_distance": 0.15}
        res = asyncio.run(hub._fetch_rag_context("turn text", t_parsed, request_id="r", pre_triage=pre))
        assert res == ""
        assert archive.called is False, f"Zero-RAG domain '{d}' must never call archive"


def test_fetch_rag_context_hybrid_multi_domain_unions_collections():
    """[FEAT-692] Hybrid edge turn with multiple domains composes unioned archive collections."""
    archive = _FakeArchive()
    hub = _make_stub_hub(archive)
    t_parsed = {
        "domain": "work_history",
        "domains": ["work_history", "lab_internal"],
        "vibe": "HISTORICAL",
        "vibes": ["HISTORICAL", "OPERATIONAL"],
        "target_domains": [],
        "search_required": False,
    }
    asyncio.run(hub._fetch_rag_context("compare live 2080 Ti thermal cap vs 2022 Aurora PECI", t_parsed, request_id="r-hyb"))
    assert archive.called is True
    assert "career_ledger" in archive.last_params["target_domains"]
    assert "behavioral_dna" in archive.last_params["target_domains"]
    assert "lab_infrastructure" in archive.last_params["target_domains"]
