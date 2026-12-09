#!/usr/bin/env python3
# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""Unit tests verifying FoyerRouter same-origin /attendant/ route aliases (FEAT-463 / Story 117.19)."""

import os
import sys

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from aiohttp import web  # noqa: E402
from v5.foyer.router import FoyerRouter  # noqa: E402


def test_foyer_router_exposes_same_origin_attendant_ws_and_telemetry_routes():
    router = object.__new__(FoyerRouter)
    router.app = web.Application()
    router.setup_routes()

    routes = {
        (r.method, r.resource.canonical)
        for r in router.app.router.routes()
        if r.resource is not None
    }

    required_get = [
        "/attendant/",
        "/attendant/ws",
        "/attendant/hub",
        "/attendant/status",
        "/attendant/version",
        "/attendant/health",
        "/attendant/logs",
        "/attendant/sys_metrics",
        "/attendant/telemetry_kpi",
        "/attendant/benchmarks_kpi",
    ]
    for path in required_get:
        assert ("GET", path) in routes, f"Missing GET route {path}"

    required_post = [
        "/attendant/wake",
        "/attendant/sleep",
        "/attendant/lock",
        "/attendant/shutdown",
        "/attendant/reload_residents",
        "/attendant/feedback",
    ]
    for path in required_post:
        assert ("POST", path) in routes, f"Missing POST route {path}"
