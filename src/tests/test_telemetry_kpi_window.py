# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
import json
import os
import sys
import time
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).parent / "HomeLabAI" / "src"))

import v5.foyer.router as router_mod
from v5.foyer.router import FoyerRouter


class _R:
    """Dummy class for binding handler methods."""
    pass


@pytest.fixture
def telemetry_ledger(tmp_path, monkeypatch):
    now = time.time()
    samples = [
        {"timestamp": now - 10 * 24 * 3600, "kpi": "ten_days"},
        {"timestamp": now - 48 * 3600, "kpi": "forty_eight_hours"},
        {"timestamp": now - 20 * 3600, "kpi": "twenty_hours"},
        {"timestamp": now - 8 * 3600, "kpi": "eight_hours"},
        {"timestamp": now - 1800, "kpi": "half_hour"},
        {"timestamp": now - 10, "kpi": "recent"},
    ]
    ledger = tmp_path / "telemetry_ledger.jsonl"
    with open(ledger, "w") as f:
        f.write("not-json{" + chr(10))
        for s in samples:
            f.write(json.dumps(s) + "\n")
    monkeypatch.setattr(router_mod, "TELEMETRY_LEDGER_PATH", str(ledger))
    return samples


@pytest.fixture
def kpi_app():
    dummy_obj = _R()
    handler = FoyerRouter.handle_telemetry_kpi.__get__(dummy_obj, FoyerRouter)
    app = web.Application()
    app.router.add_get("/telemetry_kpi", handler)
    return app


@pytest.mark.asyncio
async def test_default_n_backward_compat(kpi_app, telemetry_ledger):
    async with TestClient(TestServer(kpi_app)) as client:
        resp = await client.get("/telemetry_kpi?n=2")
        assert resp.status == 200
        data = await resp.json()
    assert data["count"] == 2
    assert "hours" not in data
    assert [s["kpi"] for s in data["samples"]] == ["half_hour", "recent"]


@pytest.mark.asyncio
async def test_hours_window_1h(kpi_app, telemetry_ledger):
    async with TestClient(TestServer(kpi_app)) as client:
        resp = await client.get("/telemetry_kpi?hours=1")
        assert resp.status == 200
        data = await resp.json()
    assert data["hours"] == 1.0
    assert data["count"] == 2
    assert set(s["kpi"] for s in data["samples"]) == {"recent", "half_hour"}


@pytest.mark.asyncio
async def test_hours_window_24h(kpi_app, telemetry_ledger):
    async with TestClient(TestServer(kpi_app)) as client:
        resp = await client.get("/telemetry_kpi?hours=24")
        assert resp.status == 200
        data = await resp.json()
    assert data["hours"] == 24.0
    assert data["count"] == 4
    assert set(s["kpi"] for s in data["samples"]) == {
        "recent", "half_hour", "eight_hours", "twenty_hours",
    }


@pytest.mark.asyncio
async def test_hours_clamped_to_168(kpi_app, telemetry_ledger):
    async with TestClient(TestServer(kpi_app)) as client:
        resp = await client.get("/telemetry_kpi?hours=999")
        assert resp.status == 200
        data = await resp.json()
    assert data["hours"] == 168.0
    assert data["count"] == 5
    assert "ten_days" not in [s["kpi"] for s in data["samples"]]


@pytest.mark.asyncio
async def test_corrupt_lines_no_500(kpi_app, telemetry_ledger):
    samples = telemetry_ledger
    async with TestClient(TestServer(kpi_app)) as client:
        resp = await client.get("/telemetry_kpi")
        assert resp.status == 200
        data = await resp.json()
    assert data["count"] == len(samples)
    assert all(s.get("kpi") for s in data["samples"])
