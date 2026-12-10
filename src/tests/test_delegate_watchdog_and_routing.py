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


class TestSprint118Phase2HarnessHygiene(unittest.TestCase):
    """[SPR-118 Phase 2 / B.3, B.4, B.5] Watchdog abort exit guard, parallel-safe oracle_request epoch gate, & session-keyed --resume."""

    def test_b3_watchdog_abort_blocks_oracle_false_positive_and_exists_in_delegate(self):
        orig_wd = delegate._WATCHDOG_ABORT_TRIGGERED
        orig_or = delegate._ORACLE_ESCALATION_TRIGGERED
        try:
            delegate._WATCHDOG_ABORT_TRIGGERED = True
            delegate._ORACLE_ESCALATION_TRIGGERED = True
            self.assertFalse(
                delegate._is_oracle_escalation_abort({"name": "MessageAbortedError", "data": {"message": "Aborted"}}),
                "Watchdog abort must NEVER be misclassified as clean ask_oracle handback",
            )
        finally:
            delegate._WATCHDOG_ABORT_TRIGGERED = orig_wd
            delegate._ORACLE_ESCALATION_TRIGGERED = orig_or

        src = inspect.getsource(delegate.delegate)
        wd_idx = src.index("if _WATCHDOG_ABORT_TRIGGERED:")
        pr_idx = src.index("if post_result is not None:")
        self.assertLess(
            wd_idx,
            pr_idx,
            "Watchdog abort check MUST precede `if post_result is not None:` so partial abort HTTP 200 responses cannot run verification or exit 0",
        )

    def test_b4_oracle_file_fallback_epoch_and_agent_isolation(self):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tf:
            json.dump({"question": "Old ask"}, tf)
            req_path = tf.name
        try:
            mtime = os.path.getmtime(req_path)
            # 1. Stale file (mtime < dispatch_start_time) MUST be ignored (keeps file readable on disk!)
            self.assertFalse(
                delegate._should_trigger_oracle_file_fallback(req_path, mtime + 5.0, "atlas"),
                "Stale pre-dispatch oracle_request.json must not trigger kill",
            )
            # 2. Fresh file (mtime >= dispatch_start_time) triggers ONLY for atlas
            self.assertTrue(
                delegate._should_trigger_oracle_file_fallback(req_path, mtime - 1.0, "atlas"),
                "Fresh oracle_request.json must trigger for L2 atlas",
            )
            # 3. Parallel Cloud / Oracle workers MUST NEVER be cross-killed by Atlas's oracle_request.json
            self.assertFalse(
                delegate._should_trigger_oracle_file_fallback(req_path, mtime - 1.0, "oracle"),
                "Parallel --mode oracle worker must never be killed by Atlas oracle_request.json",
            )
            self.assertFalse(
                delegate._should_trigger_oracle_file_fallback(req_path, mtime - 1.0, "sisyphus"),
                "Parallel --mode cloud worker must never be killed by Atlas oracle_request.json",
            )
            # 4. _is_oracle_escalation_abort with dispatch_start_time also ignores pre-dispatch stale files
            orig_or = delegate._ORACLE_ESCALATION_TRIGGERED
            orig_wd = delegate._WATCHDOG_ABORT_TRIGGERED
            try:
                delegate._ORACLE_ESCALATION_TRIGGERED = False
                delegate._WATCHDOG_ABORT_TRIGGERED = False
                self.assertFalse(
                    delegate._is_oracle_escalation_abort(
                        {"name": "MessageAbortedError", "data": {"message": "Aborted"}},
                        oracle_file=req_path,
                        dispatch_start_time=mtime + 5.0,
                    )
                )
                self.assertTrue(
                    delegate._is_oracle_escalation_abort(
                        {"name": "MessageAbortedError", "data": {"message": "Aborted"}},
                        oracle_file=req_path,
                        dispatch_start_time=mtime - 1.0,
                    )
                )
            finally:
                delegate._ORACLE_ESCALATION_TRIGGERED = orig_or
                delegate._WATCHDOG_ABORT_TRIGGERED = orig_wd
        finally:
            os.unlink(req_path)

    def test_b5_session_keyed_paused_session_and_cli_override_precedence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            s1 = {"session_id": "ses_story_118_1", "story_num": "118.1", "title": "Watchdog", "verification": "pytest wd.py", "mode": "local"}
            s2 = {"session_id": "ses_story_118_2", "story_num": "118.2", "title": "Refine", "verification": "pytest mat.py", "mode": "cloud"}
            delegate._save_paused_session(s1, cache_dir=tmpdir)
            delegate._save_paused_session(s2, cache_dir=tmpdir)

            # Resuming s1 explicitly loads s1 (NOT overwritten by s2!)
            loaded_s1 = delegate._load_paused_session_for_resume("ses_story_118_1", cache_dir=tmpdir)
            self.assertEqual(loaded_s1["story_num"], "118.1")
            self.assertEqual(loaded_s1["verification"], "pytest wd.py")

            # Resuming an unknown session ID returns {} instead of leaking stale s2 metadata!
            loaded_other = delegate._load_paused_session_for_resume("ses_unrelated_cloud", cache_dir=tmpdir)
            self.assertEqual(loaded_other, {})

            # Shorthand --feedback (resume_sid=None) loads latest (s2)
            loaded_latest = delegate._load_paused_session_for_resume(None, cache_dir=tmpdir)
            self.assertEqual(loaded_latest["session_id"], "ses_story_118_2")

            # Explicit CLI overrides win over paused_data; omitted CLI values fall back to paused_data
            merged = delegate._merge_resume_params(
                s1,
                {"story_num": "118.2", "title": None, "verification": "pytest new.py", "details": ""},
            )
            self.assertEqual(merged["story_num"], "118.2")
            self.assertEqual(merged["verification"], "pytest new.py")
            self.assertEqual(merged["title"], "Watchdog")


if __name__ == "__main__":
    unittest.main()
