# Copyright 2025-2026 Jason Allred
# SPDX-License-Identifier: Apache-2.0
"""[FEAT-409 / BKM-092] Hermetic tests for WYWO nightly dialogue vignette synthesis and temporal framing."""

import io
import json
from unittest.mock import patch

from infra.nightly_forge import build_wywo_nightly_dialogue
from logic.cognitive_hub import filter_wywo_synthesis_gems


class _FakeResponse:
    def __init__(self, payload: dict, status: int = 200):
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_build_wywo_nightly_dialogue_uses_llm_vignette(tmp_path):
    """LLM path produces an in-character Pinky & Brain vignette plus telemetry footer."""
    gems_file = tmp_path / "latest_synthesis_gems.json"
    gems_file.write_text(
        json.dumps(
            {
                "year": "2024",
                "gems": [
                    {
                        "date": "2024-06-13",
                        "summary": "Kayak Platform Transition & Native PECI+MCTP Execution",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    vignette = (
        "PINKY: Narf! While Jason was out, we dusted off his 2024 Kayak+Montana transition notes!\n"
        "THE BRAIN: Indeed, Pinky — archiving 29 native PECI+MCTP cases from 2024 sharpens our baseline."
    )

    def _fake_urlopen(req, timeout=30):
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/models"):
            return _FakeResponse({"data": [{"id": "MiniCPM5-15B-A2.5B"}]})
        return _FakeResponse({"choices": [{"message": {"content": vignette}}]})

    with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
        payload = build_wywo_nightly_dialogue(
            {"status": "PASS", "turns_synthesized": 0, "items_refined": 5},
            gems_path=str(gems_file),
        )

    assert payload["type"] == "WYWO_MORNING_BRIEFING"
    assert "PINKY:" in payload["content"]
    assert "THE BRAIN:" in payload["content"]
    assert "2024" in payload["content"]
    assert "Items Refined: 5" in payload["content"]
    assert len(payload["topics_reviewed"]) == 1


def test_build_wywo_nightly_dialogue_fallback_when_llm_offline(tmp_path):
    """Offline LLM degrades cleanly to factual topic list + footer (still passes G2 watchdog contract)."""
    with patch("urllib.request.urlopen", side_effect=OSError("connection refused")):
        payload = build_wywo_nightly_dialogue(
            {
                "status": "PASS",
                "turns_synthesized": 0,
                "items_refined": 3,
                "refined_topics": [
                    {
                        "file": "2024.json",
                        "date": "2024-05-15",
                        "summary": "CWF & DMR Manageability Enablement",
                    }
                ],
            },
            gems_path=str(tmp_path / "missing.json"),
        )

    assert payload["type"] == "WYWO_MORNING_BRIEFING"
    assert "2024-05-15" in payload["content"]
    assert "CWF & DMR Manageability Enablement" in payload["content"]
    assert "Items Refined: 3" in payload["content"]


def test_filter_wywo_synthesis_gems_preserves_date():
    """filter_wywo_synthesis_gems retains date for BKM-092 temporal framing without altering formatted tag."""
    gems = [
        {
            "rank": 5,
            "date": "2024-06-13",
            "summary": "[STRATEGIC_ANCHOR] Kayak Platform Transition",
        }
    ]
    out = filter_wywo_synthesis_gems(gems)
    assert len(out) == 1
    assert out[0]["date"] == "2024-06-13"
    assert out[0]["formatted"] == "[FOCAL] [STRATEGIC_ANCHOR] Kayak Platform Transition"
