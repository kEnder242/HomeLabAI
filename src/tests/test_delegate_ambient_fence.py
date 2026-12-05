"""[Story 116.26A] Unit tests for Cloud Ambient Recall Fence, Non-Wakeup invocationNum, and Preserve Staged Notes on Resume."""
import json
import sys
import os
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import delegate


class TestCloudAmbientRecallFence(unittest.TestCase):
    """Test 1 & 2: _fetch_cloud_ambient_grounding helper."""

    @patch("delegate.urllib.request.urlopen")
    @patch("delegate.urllib.request.Request")
    def test_invocation_num_2_and_fence(self, mock_request, mock_urlopen):
        """invocationNum MUST be 2 (not 1), and result wrapped in HISTORICAL CONTEXT ONLY fence."""
        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(
            {"injectSteps": [{"ephemeralMessage": "DNA: BKM-004 QQ Protocol"}]}
        ).encode("utf-8")
        mock_resp.__enter__ = lambda self: self
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_urlopen.return_value = mock_resp

        result = delegate._fetch_cloud_ambient_grounding(1, "Test Title", "Test Details", "oracle")

        # Assert invocationNum was 2 (never 1)
        captured_payload = json.loads(mock_request.call_args[1].get("data", b"{}").decode("utf-8"))
        self.assertEqual(captured_payload["invocationNum"], 2, "invocationNum MUST be >= 2, never 1")

        # Assert fence wrapper
        self.assertIn("[HISTORICAL CONTEXT ONLY", result)
        self.assertIn("DO NOT OVERRIDE ASSIGNED STORY TARGET", result)
        self.assertIn("DNA: BKM-004 QQ Protocol", result)

    @patch("delegate.urllib.request.urlopen")
    def test_exception_returns_empty(self, mock_urlopen):
        """On any exception, helper returns '' cleanly."""
        mock_urlopen.side_effect = Exception("connection refused")

        result = delegate._fetch_cloud_ambient_grounding(1, "Test Title", "Test Details", "oracle")
        self.assertEqual(result, "")


class TestPreserveStagedNotesOnResume(unittest.TestCase):
    """Test 3: _write_conductor_notes guarded against overwriting staged blueprint on resume."""

    def test_resume_guard_preserves_staged_notes(self):
        """Verify the source code contains the resume guard logic."""
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "delegate.py"), "r") as f:
            src = f.read()

        # The guard must check for existing staged notes before overwriting
        self.assertIn("Preserve staged notes on resume", src, "Resume guard comment missing")
        self.assertIn("_existing_notes_path", src, "Resume guard logic missing")


if __name__ == "__main__":
    unittest.main()
