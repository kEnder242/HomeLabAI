# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""Story 116.9: Minimal Ignition Priming Polish (Option A) & Fix Blank Judge Timeout Logs.

Verifies:
- MLXAsyncJudge.ping_node() formats asyncio.TimeoutError with non-empty message
  ('TimeoutError:') instead of blank 'offline ()'.
- IgnitionManager._start_lab_impl() calls wake_m5_air() non-blockingly alongside
  _bg_prime_kender() and preserves sock_connect=1.0 timeout.
"""
import asyncio
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, AsyncMock, patch

import pytest

# --- Path setup (replicates src/tests/conftest.py without --noconftest) ---
_SRC_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # .../HomeLabAI/src
if _SRC_ROOT not in sys.path:
    sys.path.insert(0, _SRC_ROOT)

try:
    from nodes.mlx_judge_node import MLXAsyncJudge
except (ImportError, ModuleNotFoundError) as e:
    pytest.skip(f"nodes.mlx_judge_node not available: {e}", allow_module_level=True)

try:
    from v5.ignition.manager import IgnitionManager, LabStatus
except (ImportError, ModuleNotFoundError) as e:
    IgnitionManager = None
    LabStatus = None

LAB_ROOT = Path(__file__).resolve().parents[2]  # .../HomeLabAI
MANAGER_SOURCE = LAB_ROOT / "src" / "v5" / "ignition" / "manager.py"
MLX_SOURCE = LAB_ROOT / "src" / "nodes" / "mlx_judge_node.py"


# ======================================================================
# Test 1: ping_node() timeout formatting (MLXAsyncJudge)
# ======================================================================
@pytest.mark.asyncio
async def test_ping_node_timeout_format_is_non_empty(caplog, monkeypatch):
    """asyncio.TimeoutError must never log blank 'offline ()' — always includes type name."""
    import aiohttp

    # Single offline M5 candidate
    offline_candidates = [
        {
            "name": "M5_AIR",
            "url": "http://192.168.1.46:8000",
            "model": "TokenAI-zer--Ternary-Bonsai-2-27B-MLX-oQ2-mtp",
            "node_id": "NODE_3_M5_AIR_MLX",
        }
    ]
    judge = MLXAsyncJudge(candidates=offline_candidates)

    # Mock aiohttp.ClientSession: session.get raises asyncio.TimeoutError directly
    fake_session = MagicMock()
    fake_session.__aenter__ = AsyncMock(return_value=fake_session)
    fake_session.__aexit__ = AsyncMock(return_value=None)
    fake_session.get = MagicMock(side_effect=asyncio.TimeoutError())

    monkeypatch.setattr(aiohttp, "ClientSession", lambda *args, **kwargs: fake_session)

    # Also silence the WOL nudge inside ping_node (fire-and-forget UDP)
    with patch("infra.engine_client.wake_m5_air"):
        with caplog.at_level("WARNING", logger="MLX_JUDGE"):
            result = await judge.ping_node()

    # All seats offline → falls back to stub
    assert result["status"] == "OFFLINE_STUB"

    messages = [rec.getMessage() for rec in caplog.records]
    joined = "\n".join(messages)

    # OLD behavior: bare asyncio.TimeoutError() logged as 'offline ()' (blank parens)
    # NEW behavior: type name + message present
    assert "offline ()" not in joined, f"Blank offline parens detected in: {joined}"
    assert "TimeoutError:" in joined, f"Expected 'TimeoutError:' in log: {joined}"
    assert "Probing next seat..." in joined, f"Expected probing message: {joined}"


# ======================================================================
# Test 2: Source code patterns present in manager.py (Story 116.9)
# ======================================================================
def test_manager_story_1169_source_patterns():
    """Verify Story 116.9 ignition polish code changes are present in manager.py."""
    source = MANAGER_SOURCE.read_text(encoding="utf-8")

    # Backup Kender warmup preserved
    assert "async def _bg_prime_kender()" in source
    assert "asyncio.create_task(_bg_prime_kender())" in source

    # Fast socket connect timeout replaces blocking timeout=30
    assert "aiohttp.ClientTimeout(sock_connect=1.0, total=30)" in source

    # Clarified offline/unreachable wording (no misleading 'Routing local fallback')
    assert (
        "Backup KENDER offline/unreachable (status {r.status}); skipping optional Ollama warmup."
        in source
    )
    assert (
        "Backup KENDER offline/unreachable ({type(e).__name__}: {e or 'timeout'}); skipping optional Ollama warmup."
        in source
    )
    assert "Routing local fallback to http://127.0.0.1:8088/v1" not in source

    # wake_m5_air nudge fire-and-forget right next to create_task
    assert "wake_m5_air()" in source
    assert "from infra.engine_client import wake_m5_air" in source


# ======================================================================
# Test 3: Behavioral - _start_lab_impl calls wake_m5_air alongside _bg_prime_kender
# ======================================================================
@pytest.mark.asyncio
async def test_start_lab_impl_calls_wake_m5_air():
    """Ignition nudges M5 Air (wake_m5_air) non-blockingly alongside Kender warmup."""
    if IgnitionManager is None or LabStatus is None:
        pytest.skip("IgnitionManager/LabStatus not available")

    status = LabStatus()
    manager = IgnitionManager(status=status)
    manager.status.state = "IDLE"  # not WAKING, not OPERATIONAL, not in cooldown

    with (
        patch.object(manager, "_acquire_vram_lock", return_value=True),
        patch.object(manager, "_kill_stale_vllm"),
        patch.object(manager, "_release_vram_lock"),
        patch.object(manager, "update_status_file"),
        patch("builtins.range", return_value=range(1)),
        patch("asyncio.sleep", new=AsyncMock(return_value=None)),
        patch("asyncio.create_task") as mock_create_task,
        patch("infra.engine_client.wake_m5_air") as mock_wake,
        patch("subprocess.Popen") as mock_popen,
        patch("urllib.request.urlopen", side_effect=Exception("no silicon")),
        patch("infra.pager_relay.trigger_pager") as mock_pager,
    ):
        result = await manager._start_lab_impl(reason="TEST_STORY_1169")

    # Fire-and-forget WOL nudge called exactly once
    mock_wake.assert_called_once()

    # _bg_prime_kender() coroutine scheduled via asyncio.create_task
    assert mock_create_task.call_count == 1, "Expected exactly one create_task call"
    coro_arg = mock_create_task.call_args[0][0]
    assert asyncio.iscoroutine(coro_arg), "Expected coroutine passed to create_task"
    # Clean up unawaited coroutine to avoid RuntimeWarning
    coro_arg.close()

    # Ignition fails quickly due to mocked unreachable silicon (expected)
    assert result is False
