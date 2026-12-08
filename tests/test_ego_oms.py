import subprocess
import unittest
from unittest.mock import patch

import ego_oms
import watchdog_check


class EgoTests(unittest.TestCase):
    def test_timeout_is_reported_to_watchdog(self):
        with patch.object(ego_oms, "read_page", side_effect=subprocess.TimeoutExpired("ego-browser", 40)):
            state = ego_oms.watchdog_probe()
        self.assertFalse(state["attach_ok"])
        self.assertEqual(state["error_type"], "ego_probe_failed")

    def test_login_redirect_never_replaces_downloaded_html(self):
        browser = ego_oms.EgoBrowser()
        doc = dict(url="http://door.yl.co.kr/oms/login.jsp", login=True, approval=False, html="login")
        with patch.object(ego_oms, "read_page", return_value=doc), self.assertRaises(ConnectionError):
            browser.get(ego_oms.MAIN)
        self.assertFalse(hasattr(browser, "page_source"))

    def test_repeated_failure_uses_scheduled_ego_start(self):
        state = dict(in_recovery_window=True, browser_backend="ego", server_listener_pid=12,
                     browser_attach_ok=False, browser_consecutive_attach_failures=2)
        with patch.object(watchdog_check, "AUTO_RECOVER", True), patch.object(
                watchdog_check, "recovery_cooldown_active", return_value=False):
            decision = watchdog_check.decide_recovery_action(state, ["Ego Lite probe failed: timeout"], False, "")
        self.assertEqual(decision["reason"], "ensure_ego_started")
