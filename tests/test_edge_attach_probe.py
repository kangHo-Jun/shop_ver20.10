import unittest
import io
import json
import subprocess
import datetime
import tempfile
from pathlib import Path
from unittest.mock import patch

import edge_attach_probe
import watchdog_check


class _SwitchTo:
    def __init__(self, driver):
        self.driver = driver

    def window(self, handle):
        self.driver.active_handle = handle


class _Driver:
    pages = {
        "newtab": ("https://ntp.msn.com/edge/ntp", "새 탭", "<html>새 탭</html>"),
        "youngrim": ("http://door.yl.co.kr/oms/main.jsp", "영림임업주식회사", "<html>정상</html>"),
    }

    def __init__(self):
        self.active_handle = "newtab"
        self.window_handles = ["newtab", "youngrim"]
        self.switch_to = _SwitchTo(self)

    @property
    def current_url(self):
        return self.pages[self.active_handle][0]

    @property
    def title(self):
        return self.pages[self.active_handle][1]

    @property
    def page_source(self):
        return self.pages[self.active_handle][2]

    def set_page_load_timeout(self, timeout):
        pass

    def set_script_timeout(self, timeout):
        pass

    def execute_script(self, script):
        return "정상"

    def quit(self):
        pass


class _DriverWithUnreadableTarget(_Driver):
    def __init__(self):
        super().__init__()
        self.window_handles = ["youngrim", "newtab"]

    @property
    def current_url(self):
        if self.active_handle == "youngrim":
            raise RuntimeError("target read failed")
        return self.pages[self.active_handle][0]


class EdgeAttachProbeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(edge_attach_probe, "urlopen",
                                       side_effect=lambda *a, **kw: io.BytesIO(b'{"Browser":"Edg/158.0.4370.61"}')))

    def test_uses_matching_cached_driver_before_discovery(self):
        with patch.object(edge_attach_probe, "_find_local_msedgedriver", return_value="matched.exe") as find, \
             patch.object(edge_attach_probe.webdriver, "Edge", return_value=_Driver()) as create:
            self.assertTrue(edge_attach_probe.probe_details(9333, 10, True)["ok"])
        find.assert_called_once_with("158.0.4370")
        self.assertEqual(create.call_args.kwargs["service"].path, "matched.exe")

    def test_selects_oms_page_with_internal_target_present(self):
        driver = _Driver()
        targets = [
            {"id": "newtab", "type": "other", "url": "edge://newtab/"},
            {"id": "worker", "type": "worker", "url": "http://door.yl.co.kr/oms/worker.js"},
            {"id": "youngrim", "type": "page", "url": "http://door.yl.co.kr/oms/main.jsp"},
        ]
        with patch.object(edge_attach_probe, "urlopen", return_value=io.BytesIO(json.dumps(targets).encode())):
            self.assertTrue(edge_attach_probe.select_youngrim_tab(driver, 9333))
        self.assertEqual(driver.active_handle, "youngrim")

    def test_watchdog_logs_completed_and_interrupted_stages(self):
        def interrupt(command, timeout_sec):
            trace = Path(command[command.index("--timing-log") + 1])
            timer = edge_attach_probe.StageTimer(trace)
            timer.start("driver_start")
            timer.start("edge_connect")
            result = subprocess.CompletedProcess(command, 1, "", "deadline")
            result.error_type = "timeout"
            return result

        with patch.object(watchdog_check, "run_command", side_effect=interrupt), \
             patch.object(watchdog_check, "append_log") as log:
            result = watchdog_check.check_approval_status_via_attach()
        self.assertFalse(result["attach_ok"])
        lines = [call.args[0] for call in log.call_args_list]
        self.assertRegex(lines[0], r"driver_start status=finished seconds=\d+\.\d{3}")
        self.assertRegex(lines[1], r"edge_connect status=timeout seconds=\d+\.\d{3}")

    def test_mail_uses_latest_success_for_each_kind(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(watchdog_check, "LOGS_DIR", Path(directory)), \
             patch.object(watchdog_check, "run_command", return_value=subprocess.CompletedProcess([], 0, "", "")) as send:
            for day, kind in ((7, "ledger"), (8, "estimate")):
                record = dict(timestamp=f"2026-12-{day:02}T06:12:34", func="_download_from_page_impl",
                              message=f"[Download] 1 actionable rows found (http://door.yl.co.kr/oms/{kind}_list.jsp) filters={{}}")
                (Path(directory) / f"app_202612{day:02}.json").write_text(json.dumps(record), encoding="utf-8")
            watchdog_check.send_email_alert("timeout", ["timeout"], {
                "browser_consecutive_attach_failures": 2, "now_ts": datetime.datetime(2026, 12, 8, 7)})
            body = send.call_args.args[0][-1]
            self.assertIn("연속 실패 횟수: 2회", body)
            self.assertIn("원장 조회 완료: 2026-12-07 06:12:34", body)
            self.assertIn("견적 조회 완료: 2026-12-08 06:12:34", body)

    def test_finds_youngrim_tab_when_webdriver_initially_selects_new_tab(self):
        with patch("edge_attach_probe.webdriver.Edge", return_value=_Driver()):
            result = edge_attach_probe.probe_details(9333, 10, require_youngrim=True)

        self.assertTrue(result["ok"])
        self.assertEqual(result["current_url"], "http://door.yl.co.kr/oms/main.jsp")

    def test_does_not_hide_a_target_read_failure_as_missing_youngrim_tab(self):
        with patch("edge_attach_probe.webdriver.Edge", return_value=_DriverWithUnreadableTarget()):
            with self.assertRaisesRegex(RuntimeError, "target read failed"):
                edge_attach_probe.probe_details(9333, 10, require_youngrim=True)

    def test_watchdog_preserves_failed_probe_url_title_and_reason(self):
        payload = {
            "ok": False,
            "error_type": "youngrim_tab_not_found",
            "message": "attached but unexpected url=https://ntp.msn.com/edge/ntp title=새 탭",
            "current_url": "https://ntp.msn.com/edge/ntp",
            "title": "새 탭",
        }
        command_result = subprocess.CompletedProcess([], 1, json.dumps(payload, ensure_ascii=False), "")

        with patch("watchdog_check.run_command", return_value=command_result) as run_command:
            result = watchdog_check.check_approval_status_via_attach(require_youngrim=True)

        self.assertFalse(result["attach_ok"])
        self.assertEqual(result["probe_url"], "https://ntp.msn.com/edge/ntp")
        self.assertEqual(result["probe_title"], "새 탭")
        self.assertEqual(result["error"], payload["message"])
        self.assertEqual(result["error_type"], "youngrim_tab_not_found")
        self.assertEqual(run_command.call_count, 1)

    def test_watchdog_distinguishes_wrong_target_from_unreachable_port(self):
        state = {
            "now_ts": datetime.datetime(2026, 9, 14, 9, 43),
            "pid_file": "45372",
            "pid_alive": True,
            "server_listener_pid": "45372",
            "edge_listener_pid": "54512",
            "lock_file": None,
            "app_log_exists": True,
            "app_log_age_min": 0.3,
            "app_log_name": "app_20260914.json",
            "health": {"timestamp": "2026-09-14T09:42:50", "status": "sleeping"},
            "login_required": False,
            "approval_required_suspected": False,
            "browser_attach_ok": False,
            "browser_attach_error_type": "youngrim_tab_not_found",
            "browser_attach_error": "diagnostic wording can change independently",
        }
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(watchdog_check, "STATE_FILE", Path(directory) / "state.json"), \
             patch.object(watchdog_check, "WATCHDOG_RECOVERY_STATE_FILE", Path(directory) / "recovery.json"):
            failures = watchdog_check.collect_failures_from_merged_state(state)

        self.assertEqual(
            failures,
            ["edge attach probe found no usable Youngrim tab: diagnostic wording can change independently"],
        )


if __name__ == "__main__":
    unittest.main()
