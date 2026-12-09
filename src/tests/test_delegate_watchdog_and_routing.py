"""[Sprint 117 Phase 6 — Stories 117.26 / 117.27 / 117.29]
Hermetic unit tests for:
1. Real-progress child-session watchdog (_inspect_child_sessions, _compute_session_activity_metric)
2. Orphaned child + parent session tree abort (_abort_session_tree)
3. Deterministic dispatch mode resolution (resolve_dispatch_mode — --mode oracle + --cloud-only fix)
4. Clean ask_oracle abort-race suppression (_is_oracle_escalation_abort)
5. Removal of zombie --retries CLI option and dead max_retries parameter
"""
import inspect
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import delegate


def _mock_http_json(payload):
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode("utf-8")
    resp.__enter__ = lambda self: self
    resp.__exit__ = MagicMock(return_value=False)
    return resp


class TestChildSessionWatchdog(unittest.TestCase):
    """Story 117.26: Child session presence must NOT blindly reset the dead-air watchdog."""

    def test_compute_session_activity_metric_counts_text_reasoning_and_tools(self):
        msgs_initial = [
            {
                "parts": [
                    {"type": "reasoning", "text": "thinking..."},
                    {"type": "tool", "tool": "clara_dna_jit_research", "state": {"status": "running"}},
                ]
            }
        ]
        msgs_progressed = [
            {
                "parts": [
                    {"type": "reasoning", "text": "thinking... more tokens"},
                    {
                        "type": "tool",
                        "tool": "clara_dna_jit_research",
                        "state": {"status": "completed", "output": "ok"},
                    },
                ]
            }
        ]
        m1 = delegate._compute_session_activity_metric(msgs_initial)
        m2 = delegate._compute_session_activity_metric(msgs_progressed)
        self.assertEqual(m1, (1, 2, len("thinking..."), 0))
        self.assertGreater(m2[2], m1[2])
        self.assertGreater(m2[3], m1[3])

    @patch("delegate.urllib.request.urlopen")
    def test_stalled_child_does_not_reset_watchdog_after_initial_discovery(self, mock_urlopen):
        parent_id = "ses_parent_117"
        child_id = "ses_child_m5"
        sessions_payload = [
            {"id": parent_id, "title": "Parent"},
            {
                "id": child_id,
                "parentID": parent_id,
                "agent": "Sisyphus-Junior",
                "model": {"providerID": "my-m5-mlx"},
                "title": "[quick] apply patch",
            },
        ]
        stalled_child_msgs = [
            {"parts": [{"type": "reasoning", "text": "stuck forever"}]}
        ]

        def side_effect(req, timeout=1.5):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/session"):
                return _mock_http_json(sessions_payload)
            if url.endswith(f"/session/{child_id}/message"):
                return _mock_http_json(stalled_child_msgs)
            raise AssertionError(f"Unexpected URL: {url}")

        mock_urlopen.side_effect = side_effect
        metrics = {}

        # Tick 1: child newly discovered -> progressed=True and logs transition once
        prog1, cstate1, cids1, log1 = delegate._inspect_child_sessions(4096, parent_id, metrics, "")
        self.assertTrue(prog1)
        self.assertEqual(cids1, [child_id])
        self.assertIsNotNone(log1)
        self.assertIn("Sisyphus-Junior (my-m5-mlx)", cstate1)

        # Tick 2 & Tick 3: child completely unchanged -> progressed=False and NO duplicate log spam!
        prog2, cstate2, cids2, log2 = delegate._inspect_child_sessions(4096, parent_id, metrics, cstate1)
        self.assertFalse(prog2, "Hung child session MUST NOT reset dead-air watchdog!")
        self.assertEqual(cids2, [child_id])
        self.assertIsNone(log2, "Unchanged child state must not spam duplicate transition logs")
        self.assertEqual(cstate2, cstate1)

        # Tick 4: child actually emits new tokens -> progressed=True
        stalled_child_msgs[0]["parts"].append({"type": "text", "text": "patch applied"})
        prog4, _, _, log4 = delegate._inspect_child_sessions(4096, parent_id, metrics, cstate2)
        self.assertTrue(prog4, "Advancing child session MUST reset watchdog!")
        self.assertIsNone(log4)

    @patch("delegate.urllib.request.urlopen")
    def test_failed_child_message_probe_does_not_fake_progress(self, mock_urlopen):
        parent_id = "ses_parent_err"
        child_id = "ses_child_dead"
        sessions_payload = [{"id": child_id, "parentID": parent_id, "agent": "Sisyphus-Junior", "title": "hung"}]

        def side_effect(req, timeout=1.5):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/session"):
                return _mock_http_json(sessions_payload)
            raise TimeoutError("child endpoint hung")

        mock_urlopen.side_effect = side_effect
        metrics = {}
        prog, _, cids, _ = delegate._inspect_child_sessions(4096, parent_id, metrics, "")
        self.assertFalse(prog)
        self.assertEqual(cids, [child_id])

    @patch("delegate.urllib.request.urlopen")
    def test_abort_session_tree_aborts_children_before_parent(self, mock_urlopen):
        called_urls = []

        def side_effect(req, timeout=5.0):
            called_urls.append(req.full_url)
            return _mock_http_json({"ok": True})

        mock_urlopen.side_effect = side_effect
        aborted = delegate._abort_session_tree(4096, "ses_parent", ["ses_child_1", "ses_child_2"])
        self.assertEqual(aborted, ["ses_child_1", "ses_child_2", "ses_parent"])
        self.assertEqual(
            called_urls,
            [
                "http://127.0.0.1:4096/session/ses_child_1/abort",
                "http://127.0.0.1:4096/session/ses_child_2/abort",
                "http://127.0.0.1:4096/session/ses_parent/abort",
            ],
        )


class TestDispatchModeAndOracleGuard(unittest.TestCase):
    """Story 117.27: Mode routing precedence, ask_oracle abort race guard, and zombie --retries removal."""

    def test_mode_oracle_with_cloud_only_stays_oracle(self):
        # Regression test for Story 117.19-oracle where --mode oracle --cloud-only downgraded to cloud/sisyphus
        mode, local_only, cloud_only = delegate.resolve_dispatch_mode(
            "oracle", force_oracle=False, force_cloud=True, force_local=False
        )
        self.assertEqual((mode, local_only, cloud_only), ("oracle", False, True))

    def test_force_oracle_flag_resolves_oracle(self):
        mode, local_only, cloud_only = delegate.resolve_dispatch_mode(
            "local", force_oracle=True, force_cloud=False, force_local=False
        )
        self.assertEqual((mode, local_only, cloud_only), ("oracle", False, True))

    def test_conflicting_local_and_cloud_or_oracle_raises(self):
        with self.assertRaises(ValueError):
            delegate.resolve_dispatch_mode("local", force_cloud=True, force_local=True)
        with self.assertRaises(ValueError):
            delegate.resolve_dispatch_mode("oracle", force_local=True)
        with self.assertRaises(ValueError):
            delegate.resolve_dispatch_mode("cloud", force_local=True)

    def test_ask_oracle_abort_race_detected_via_flag_or_fresh_file(self):
        orig_flag = delegate._ORACLE_ESCALATION_TRIGGERED
        try:
            delegate._ORACLE_ESCALATION_TRIGGERED = True
            self.assertTrue(
                delegate._is_oracle_escalation_abort({"name": "MessageAbortedError", "data": {"message": "Aborted"}})
            )

            delegate._ORACLE_ESCALATION_TRIGGERED = False
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
                json.dump({"question": "Clarify schema"}, tf)
                tmp_path = tf.name
            try:
                self.assertTrue(
                    delegate._is_oracle_escalation_abort(
                        {"name": "MessageAbortedError", "data": {"message": "Aborted"}},
                        oracle_file=tmp_path,
                    )
                )
                # Real provider errors (not Aborted) must NOT be swallowed as oracle escalations
                self.assertFalse(
                    delegate._is_oracle_escalation_abort(
                        {"name": "ProviderError", "data": {"message": "HTTP 502 Bad Gateway"}},
                        oracle_file=tmp_path,
                    )
                )
            finally:
                os.unlink(tmp_path)
        finally:
            delegate._ORACLE_ESCALATION_TRIGGERED = orig_flag

    def test_zombie_retries_removed_from_signature_and_cli(self):
        sig = inspect.signature(delegate.delegate)
        self.assertNotIn("max_retries", sig.parameters, "Zombie max_retries parameter must be removed")
        self.assertIn("feedback_round", sig.parameters)

        res = subprocess.run(
            [
                sys.executable,
                os.path.join(os.path.dirname(os.path.abspath(__file__)), "delegate.py"),
                "--show-ledger",
                "--retries",
                "3",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(res.returncode, 0, "--retries CLI flag must be rejected")
        self.assertIn("unrecognized arguments: --retries", res.stderr)


if __name__ == "__main__":
    unittest.main()
