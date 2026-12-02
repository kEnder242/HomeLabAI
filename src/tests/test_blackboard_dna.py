# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from logic.cognitive_hub import CognitiveHub
from memory.blackboard_ledger import BlackboardLedgerV2, ContextScope


def test_blackboard_ledger():
    ledger = BlackboardLedgerV2()

    # Test record_bullet
    ledger.record_bullet(1, "Alice", "First bullet")
    ledger.record_bullet(1, "Bob", "Second bullet")

    # Test record_consensus
    ledger.record_consensus(1, "Consensus line 1")
    ledger.record_consensus(1, "Consensus line 2")

    # Test get_summary for specific turn
    summary = ledger.get_summary(1)
    assert "Distillation Bullets:" in summary
    assert "- [ALICE]: First bullet" in summary
    assert "- [BOB]: Second bullet" in summary
    assert "Consensus:" in summary
    assert "Consensus line 1" in summary
    assert "Consensus line 2" in summary

    # Test get_summary without turn filter
    ledger.record_bullet(2, "Charlie", "Third bullet")
    ledger.record_consensus(2, "Consensus line 3")
    summary_all = ledger.get_summary()
    assert "Distillation Bullets:" in summary_all
    assert "- [ALICE]: First bullet" in summary_all
    assert "- [BOB]: Second bullet" in summary_all
    assert "- [CHARLIE]: Third bullet" in summary_all
    assert "Consensus:" in summary_all
    assert "Consensus line 1" in summary_all
    assert "Consensus line 2" in summary_all
    assert "Consensus line 3" in summary_all

    # Test to_dict
    d = ledger.to_dict()
    assert d["count_bullets"] == 3
    assert d["count_consensus"] == 3


def test_context_scope():
    assert ContextScope.TURN.value == "TURN"
    assert ContextScope.LONG.value == "LONG"


def test_cognitive_hub_context_scoping():
    async def _test():
        hub = CognitiveHub(
            residents={},
            broadcast_callback=AsyncMock(),
            sensory_manager=None,
            get_vram_status=None,
            trigger_morning_briefing=None,
        )
        hub.residents = {"triage": MagicMock(), "pinky": MagicMock()}
        hub.round_table_memory = ["User: Hello", "Pinky: Hi"]
        hub.blackboard_ledger.record_bullet(1, "pinky", "User greeted us")
        hub.blackboard_ledger.record_consensus(1, "Acknowledge greeting")

        # Mock resident call_tool to capture the transformed query
        captured_queries = []

        async def mock_call_tool(tool_name, arguments):
            captured_queries.append(arguments.get("query", ""))
            return "response chunk"

        hub.residents["triage"].call_tool = mock_call_tool
        hub.residents["pinky"].call_tool = mock_call_tool

        # 1. Triage query (should be TURN isolated: no previous debate, no blackboard)
        async for _ in hub._process_node_stream(
            node_id="triage",
            query="Classify intent",
            context="",
            source_name="TriageRelay",
            scope=ContextScope.TURN,
        ):
            pass
        assert len(captured_queries) == 1
        assert "[PREVIOUS_DEBATE]" not in captured_queries[0]
        assert "[BLACKBOARD_LEDGER]" not in captured_queries[0]

        # 2. Pinky query (should be LONG enriched: contains blackboard ledger)
        async for _ in hub._process_node_stream(
            node_id="pinky",
            query="Evaluate response",
            context="",
            source_name="PinkyNode",
            scope=ContextScope.LONG,
        ):
            pass
        assert len(captured_queries) == 2
        assert "[BLACKBOARD_LEDGER]" in captured_queries[1]
        assert "User greeted us" in captured_queries[1]
    asyncio.run(_test())


def test_monotonic_turn_beyond_50_cap(tmp_path):
    import json
    output_file = str(tmp_path / "round_table_deltas.json")
    ledger = BlackboardLedgerV2()

    deltas = {
        "triage": 1.0,
        "pinky_stance": 2.0,
        "brain_arch": 3.0,
        "oracle": 4.0,
        "pinky_judgment": 5.0,
    }
    for i in range(1, 55):
        res = ledger.append_round_table_delta(
            turn=1,
            topic="TEST",
            scope="LONG",
            deltas=deltas,
            bullets=["test bullet"],
            consensus="ok",
            output_path=output_file,
        )
        assert res["turn"] == i

    with open(output_file) as f:
        records = json.load(f)
    assert len(records) == 50
    assert records[0]["turn"] == 5
    assert records[-1]["turn"] == 54


def test_blackboard_session_limits_and_15m_ttl_decay():
    """[FEAT-539 / SPR-112 / SPR-116.10] Verify canonical session limits, 15m TTL expiry, monotonic turn IDs, and repeated-turn safety cap."""
    import time

    ledger = BlackboardLedgerV2()
    # Canonical config from lab_accountability_thresholds.json:session
    assert ledger.max_turns == 10
    assert ledger.idle_timeout_seconds == 900.0

    # Monotonic turn IDs never reset when round_table_memory decays
    ids = [ledger.next_turn_id() for _ in range(12)]
    assert ids == list(range(1, 13))

    # 1. Rolling 15-minute (900s) TTL expiry on get_summary()
    t0 = time.time()
    ledger.record_bullet(1, "pinky", "Stale dream bullet from yesterday")
    ledger.record_consensus(1, "Stale consensus from yesterday")
    ledger.bullets[-1]["ts"] = t0 - 905.0
    ledger.consensus_1liners[-1]["ts"] = t0 - 905.0

    ledger.record_bullet(2, "brain", "Fresh active conversation bullet")
    ledger.record_consensus(2, "Fresh consensus")

    summary = ledger.get_summary(now_ts=t0)
    assert "Stale dream bullet" not in summary
    assert "Stale consensus" not in summary
    assert "Fresh active conversation bullet" in summary
    assert "Fresh consensus" in summary
    assert len(ledger.archived_bullets) >= 1
    assert len(ledger.archived_consensus) >= 1

    # 2. Turn-count pruning keeps at most max_turns (10)
    ledger2 = BlackboardLedgerV2(max_turns=10, idle_timeout_seconds=900.0)
    for t in range(1, 16):
        ledger2.record_bullet(t, "pinky", f"Turn {t} bullet")
        ledger2.record_consensus(t, f"Turn {t} consensus")
    assert len({b["turn"] for b in ledger2.bullets}) == 10
    assert min(b["turn"] for b in ledger2.bullets) == 6

    # 3. Safety belt caps repeated turn=1 callers so memory can never grow unboundedly
    ledger3 = BlackboardLedgerV2(max_turns=5, idle_timeout_seconds=900.0)
    for i in range(50):
        ledger3.record_bullet(1, "brain", f"Repeated turn bullet {i}")
        ledger3.record_consensus(1, f"Repeated consensus {i}")
    assert len(ledger3.bullets) <= 20
    assert len(ledger3.consensus_1liners) <= 10
