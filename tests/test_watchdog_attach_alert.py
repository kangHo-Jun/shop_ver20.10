import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta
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

            log = Path(directory) / "app.json"
            now = datetime(2026, 12, 2, 6, 5)
            for server, edge, connected, query, extra_failure, expected_mails in (
                ("1", "2", False, None, False, 0),
                ("3", "2", False, None, False, 0),
                ("3", "4", False, None, False, 0),
                ("3", "4", False, "estimate", False, 0),
                ("3", "4", False, "ledger", False, 0),
                ("3", "4", False, None, False, 1),
                ("3", "4", True, None, False, 1),
                ("3", "4", False, None, False, 1),
                ("3", "4", False, None, True, 2),
            ):
                if query:
                    rows = 0 if query == "estimate" else 10
                    message = (f"[Download] {rows} actionable rows found "
                               f"(http://door.yl.co.kr/oms/{query}_list.jsp) filters={{'start_date': '2026-12-01'}}")
                    with log.open("a", encoding="utf-8") as stream:
                        print(json.dumps({"timestamp": now.isoformat(), "message": message,
                                          "func": "_download_from_page_impl"}), file=stream)
                now += timedelta(minutes=2)
                state = {
                    "now_ts": now,
                    "app_log_path": str(log),
                    "health": watchdog.load_json(extensions) or {},
                    "browser_attach_ok": connected,
                    "server_listener_pid": server,
                    "edge_listener_pid": edge,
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
                now += timedelta(minutes=3)


if __name__ == "__main__":
    unittest.main()
