"""[SPR-117.2 / VIBE-020] Strong-RAG soft floor tests for mis-triaged lab_internal turns."""
import asyncio
from types import SimpleNamespace

from logic.cognitive_hub import CognitiveHub, should_apply_strong_rag_soft_floor


def test_soft_floor_engages_for_strong_hit():
    result = should_apply_strong_rag_soft_floor(
        "lab_internal", [], {"best_collection": "long_term_wisdom", "min_distance": 0.424}
    )
    assert result == ["long_term_wisdom"]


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

    async def call_tool(self, tool_name, params):
        self.called = True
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


def test_fetch_rag_context_soft_floor_triggers_retrieval():
    archive = _FakeArchive()
    hub = _make_stub_hub(archive)
    t_parsed = {"domain": "lab_internal", "target_domains": [], "vibe": "casual", "search_required": False}
    pre = {"best_collection": "long_term_wisdom", "min_distance": 0.424}
    result = asyncio.run(hub._fetch_rag_context("turn text", t_parsed, request_id="r", pre_triage=pre))
    assert archive.called is True


def test_fetch_rag_context_no_trigger_skips_retrieval():
    archive = _FakeArchive()
    hub = _make_stub_hub(archive)
    t_parsed = {"domain": "lab_internal", "target_domains": [], "vibe": "casual", "search_required": False}
    pre = {"best_collection": "long_term_wisdom", "min_distance": 0.65}
    result = asyncio.run(hub._fetch_rag_context("turn text", t_parsed, request_id="r", pre_triage=pre))
    assert result == ""
    assert archive.called is False
