"""Operating-hours contract: daily 06:00 inclusive to 17:00 exclusive."""
import datetime
import contextlib
import io
import tempfile
import unittest
import subprocess
import runpy
from pathlib import Path
from unittest.mock import patch

import watchdog_check as watchdog


class Clock(datetime.datetime):
    current = datetime.datetime(2026, 9, 10, 17, 3)

    @classmethod
    def now(cls):
        return cls.current


class ScheduleTests(unittest.TestCase):
    def test_in_hours_server_failure_still_recovers(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(watchdog, "WATCHDOG_RECOVERY_STATE_FILE", Path(directory) / "recovery.json"), \
             patch.object(watchdog, "AUTO_RECOVER", True):
            state = {"in_recovery_window": True, "server_listener_pid": None, "browser_attach_ok": True}
            self.assertEqual(watchdog.decide_recovery_action(state, ["run_server.pid missing"], False, "")["action"], "restart_server_only")
            self.assertEqual(watchdog.decide_recovery_action(state, ["run_server.pid missing"], True, "login_required")["action"], "alert_only")

    def test_late_server_launch_exits_before_startup(self):
        output = io.StringIO()
        with patch("operating_schedule.datetime", Clock), contextlib.redirect_stdout(output):
            with self.assertRaises(SystemExit) as result:
                runpy.run_path("run_server.py", run_name="__main__")
        self.assertEqual(result.exception.code, 0)
        self.assertIn("server start skipped", output.getvalue())

    def test_failed_restart_crossing_close_does_not_launch_fallback(self):
        class ClosingClock(Clock):
            current = datetime.datetime(2026, 9, 11, 16, 59, 59)

        def recovery_process(*args, **kwargs):
            ClosingClock.current = datetime.datetime(2026, 9, 11, 17, 0, 1)
            return subprocess.CompletedProcess([], 1, "", "restart failed")

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(watchdog, "datetime", ClosingClock), \
             patch.object(watchdog, "LOGS_DIR", Path(directory)), \
             patch.object(watchdog, "WATCHDOG_RECOVERY_STATE_FILE", Path(directory) / "recovery.json"), \
             patch("subprocess.run", side_effect=recovery_process) as process:
            self.assertFalse(watchdog.attempt_recovery({"action": "full_restart_clean", "reason": "server_down"}))
            self.assertEqual(process.call_count, 1)

    def test_daily_boundaries_include_sunday(self):
        for day in (11, 12, 13):
            for hour, minute, expected in ((5, 59, False), (6, 0, True), (16, 59, True), (17, 0, False), (18, 0, False)):
                with self.subTest(day=day, hour=hour, minute=minute):
                    self.assertEqual(watchdog.is_recovery_window(datetime.datetime(2026, 9, day, hour, minute)), expected)

    def test_recovery_decision_cannot_restart_after_closing(self):
        state = {"in_recovery_window": False, "server_listener_pid": None}
        self.assertEqual(watchdog.decide_recovery_action(state, ["run_server.pid missing"], False, "")["action"], "noop")

    def test_queued_recovery_is_cancelled_at_closing(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(watchdog, "datetime", Clock), \
             patch.object(watchdog, "LOGS_DIR", Path(directory)), \
             patch.object(watchdog, "WATCHDOG_RECOVERY_STATE_FILE", Path(directory) / "recovery.json"), \
             patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, "", "")) as process:
            self.assertFalse(watchdog.attempt_recovery({"action": "restart_server_only", "reason": "server_down"}))
            process.assert_not_called()

    def test_scheduled_stop_is_not_probed_alerted_or_restarted(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(watchdog, "datetime", Clock), \
             patch.object(watchdog, "LOGS_DIR", Path(directory)), \
             patch.object(watchdog, "HEALTH_STATUS_FILE", Path(directory) / "health.json"), \
             patch.object(watchdog, "WATCHDOG_STATE_FILE", Path(directory) / "alert.json"), \
             patch.object(watchdog, "WATCHDOG_RECOVERY_STATE_FILE", Path(directory) / "recovery.json"), \
             patch("sys.argv", ["watchdog_check.py"]), \
             patch("subprocess.run", side_effect=AssertionError("Off-hours must not probe or restart")), \
             patch("urllib.request.urlopen", side_effect=AssertionError("Off-hours must not send alerts")), \
             contextlib.redirect_stdout(output):
            self.assertEqual(watchdog.main(), 0)
        self.assertIn("outside_operating_hours", output.getvalue())
