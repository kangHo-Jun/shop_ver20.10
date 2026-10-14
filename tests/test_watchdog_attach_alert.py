import contextlib
import io
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import watchdog_check as watchdog


class AttachAlertTests(unittest.TestCase):
    def test_next_check_confirmation_and_reset(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.ExitStack() as stack:
            extensions = Path(directory) / "extensions.json"
            stack.enter_context(patch.object(watchdog, "WATCHDOG_HEALTH_EXTENSIONS_FILE", extensions))
            for name in ("refresh_upload_snapshot", "validate_pid_evidence", "append_log"):
                stack.enter_context(patch.object(watchdog, name))
            stack.enter_context(patch.object(watchdog, "is_recovery_window", return_value=True))
            stack.enter_context(patch.object(watchdog, "collect_runtime_state", return_value={"edge_listener_pid": "2"}))
            stack.enter_context(patch.object(watchdog, "probe_edge_devtools_state", return_value={}))
            stack.enter_context(patch.object(watchdog, "check_login_status", return_value={}))
            stack.enter_context(patch.object(watchdog, "check_approval_status_via_attach", return_value={}))
            stack.enter_context(patch.object(watchdog, "recent_recovery_grace_state", return_value={"active": False, "minutes_since": None, "reason": None}))
            stack.enter_context(patch.object(watchdog, "decide_recovery_action", return_value={"action": "alert_only", "reason": "test"}))
            stack.enter_context(patch.object(watchdog, "should_send_alert", return_value=True))
            web = stack.enter_context(patch.object(watchdog, "send_alert", return_value=(True, "ok")))
            mail = stack.enter_context(patch.object(watchdog, "send_email_alert", return_value=(True, "ok")))
            saved = stack.enter_context(patch.object(watchdog, "save_alert_state"))
            stack.enter_context(patch("sys.argv", ["watchdog_check.py"]))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

            for connected, extra_failure, expected_mails in (
                (False, False, 0),
                (True, False, 0),
                (False, False, 0),
                (False, False, 1),
                (True, False, 1),
                (False, True, 2),
            ):
                state = {
                    "now_ts": datetime(2026, 10, 14, 15, 10),
                    "health": watchdog.load_json(extensions) or {},
                    "browser_attach_ok": connected,
                    "server_listener_pid": "1",
                    "edge_listener_pid": "2",
                }
                failures = [] if connected else ["edge Selenium attach failed on port 9333: timeout"]
                if extra_failure:
                    failures.append("health_status stale")
                with patch.object(watchdog, "merge_runtime_and_browser_state", return_value=state), \
                        patch.object(watchdog, "collect_failures_from_merged_state", return_value=failures):
                    watchdog.main()
                self.assertEqual(mail.call_count, expected_mails)
                self.assertEqual(web.call_count, expected_mails)
                self.assertEqual(saved.call_count, expected_mails)


if __name__ == "__main__":
    unittest.main()
