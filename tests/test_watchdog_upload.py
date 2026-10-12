import contextlib
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import watchdog_check as w


class UploadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.current = datetime(2026, 10, 13, 6, 8, 30)
        self.health = self.root / 'health.json'
        self.state = self.root / 'state.json'
        for name, value in [('HEALTH_STATUS_FILE', self.health), ('STATE_FILE', self.state),
                            ('LOGS_DIR', self.root), ('WATCHDOG_RECOVERY_STATE_FILE', self.root / 'recovery.json'),
                            ('WATCHDOG_HEALTH_EXTENSIONS_FILE', self.root / 'extensions.json'),
                            ('WATCHDOG_STATE_FILE', self.root / 'alert.json')]:
            p = patch.object(w, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(w, 'now', side_effect=lambda: self.current)
        p.start()
        self.addCleanup(p.stop)
        self.write_health('upload_started', datetime(2026, 10, 13, 6, 7, 53))
        self.write_state(7, 5)

    def write_health(self, status, stamp=None, **extra):
        self.health.write_text(json.dumps(dict(status=status, timestamp=(stamp or self.current).isoformat(),
                                              ready_count=12, **extra)), encoding='utf-8')

    def write_state(self, ledger, estimate, completed=None):
        state = {t: {str(i): {'status': 'READY', 'timestamps': {'READY': '2026-10-13T06:05:00'}}
                     for i in range(n)} for t, n in [('ledger', ledger), ('estimate', estimate)]}
        if completed:
            state['estimate']['done'] = {'status': 'COMPLETED', 'timestamps': {'COMPLETED': completed.isoformat()}}
        self.state.write_text(json.dumps(state), encoding='utf-8')

    def runtime(self):
        return dict(now_ts=self.current, today='20261013', health=w.load_json(self.health) or {},
                    pid_file='9228', pid_alive=True, server_listener_pid='9228', edge_listener_pid='87020',
                    lock_file='', app_log_exists=True, app_log_age_min=0.1, app_log_name='app.json',
                    app_log_path=str(self.root / 'app.json'), in_recovery_window=True, browser_attach_ok=True)

    def run_main(self, during_probe=None, before_alert=None):
        self.sent = []
        def probe(*args, **kwargs):
            if during_probe:
                during_probe()
            return {'attach_ok': True}
        def should_send(signature):
            if before_alert:
                before_alert()
            return True
        with contextlib.ExitStack() as stack:
            for name, kwargs in {
                'collect_runtime_state': {'side_effect': self.runtime},
                'probe_edge_devtools_state': {'return_value': {'devtools_ok': True}},
                'check_login_status': {'return_value': {}},
                'check_approval_status_via_attach': {'side_effect': probe},
                'is_recovery_window': {'return_value': True},
                'is_pid_alive': {'return_value': True},
                'should_send_alert': {'side_effect': should_send},
                'send_alert': {'side_effect': lambda msg: (self.sent.append(msg) or True, 'mock')},
                'send_email_alert': {'return_value': (True, 'mock')},
                'attempt_recovery': {'side_effect': AssertionError('No recovery allowed in offline tests')},
            }.items():
                stack.enter_context(patch.object(w, name, **kwargs))
            stack.enter_context(patch('subprocess.run', side_effect=AssertionError('No real process')))
            stack.enter_context(patch('urllib.request.urlopen', side_effect=AssertionError('No real network')))
            stack.enter_context(patch('sys.argv', ['watchdog_check.py']))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            return w.main()

    def test_today_completion_during_probe_does_not_alert(self):
        def complete():
            self.write_state(0, 0)
            self.write_health('sleeping', datetime(2026, 10, 13, 6, 8, 27))
        self.assertEqual(self.run_main(during_probe=complete), 0)
        self.assertEqual(self.sent, [])

    def test_normal_upload_grace(self):
        self.assertEqual(self.run_main(), 0)
        self.assertEqual(self.sent, [])

    def test_true_stall_reports_live_ready_not_initial_count(self):
        self.current = datetime(2026, 10, 13, 6, 20)
        self.write_state(7, 0)
        self.assertEqual(self.run_main(), 2)
        self.assertTrue(any('remaining_ready=7' in msg for msg in self.sent))

    def test_zero_remaining_is_not_replaced_with_initial_count(self):
        self.write_state(0, 0)
        self.write_health('upload_error', remaining_ready_count=0)
        self.assertEqual(self.run_main(), 2)
        self.assertTrue(any('upload_error' in msg and 'remaining_ready=0' in msg for msg in self.sent))

    def test_recent_document_completion_is_progress(self):
        self.current = datetime(2026, 10, 13, 6, 20)
        self.write_state(7, 0, self.current - timedelta(minutes=1))
        self.assertEqual(self.run_main(), 0)

    def test_hard_deadline_even_with_recent_progress(self):
        self.current = datetime(2026, 10, 13, 6, 40)
        self.write_state(7, 0, self.current - timedelta(minutes=1))
        self.assertEqual(self.run_main(), 2)
        self.assertTrue(any('upload not completed' in msg for msg in self.sent))

    def test_completion_immediately_before_notification(self):
        self.current = datetime(2026, 10, 13, 6, 20)
        def complete():
            self.write_state(0, 0)
            self.write_health('cycle_completed', remaining_ready_count=0)
        self.assertEqual(self.run_main(before_alert=complete), 0)
        self.assertEqual(self.sent, [])

    def test_missing_and_corrupt_state_are_visible_not_zero(self):
        for path in [self.health, self.state]:
            for content in [None, '{', '[]']:
                with self.subTest(path=path.name, content=content):
                    self.write_health('upload_started')
                    self.write_state(7, 0)
                    if content is None:
                        path.unlink()
                    else:
                        path.write_text(content)
                    self.assertEqual(self.run_main(), 2)
                    self.assertTrue(any('missing or invalid' in msg for msg in self.sent))

    def test_future_timestamp_cannot_grant_unlimited_grace(self):
        self.write_health('upload_started', self.current + timedelta(hours=1))
        self.assertEqual(self.run_main(), 2)
        self.assertTrue(any('clock' in msg for msg in self.sent))

    def test_explicit_timezone_same_instant(self):
        self.write_health('upload_started')
        health = json.loads(self.health.read_text())
        health['timestamp'] = '2026-10-12T21:07:53Z'
        self.health.write_text(json.dumps(health))
        # Simulate KST host; conversion seam is deterministic on all test hosts.
        with patch.object(w, 'parse_iso', wraps=w.parse_iso):
            self.assertEqual(w.parse_iso('2026-10-13T06:07:53+09:00'),
                             w.parse_iso('2026-10-12T21:07:53Z'))

    def test_transient_partial_json_write_recovers_without_alert(self):
        original = Path.read_text
        calls = 0
        def read(path, *args, **kwargs):
            nonlocal calls
            if path == self.state:
                calls += 1
                if calls == 1:
                    return '{'
            return original(path, *args, **kwargs)
        with patch.object(Path, 'read_text', read):
            self.assertEqual(self.run_main(), 0)
        self.assertEqual(self.sent, [])

    def test_concurrent_completion_pair_is_retried(self):
        original = Path.read_text
        calls = 0
        def read(path, *args, **kwargs):
            nonlocal calls
            if path == self.state:
                calls += 1
                if calls == 2:
                    self.write_state(0, 0)
                    self.write_health('sleeping')
            return original(path, *args, **kwargs)
        with patch.object(Path, 'read_text', read):
            self.assertEqual(self.run_main(), 0)
        self.assertEqual(self.sent, [])

    def test_extensions_do_not_overwrite_server_completion(self):
        snapshot = self.runtime()
        self.write_health('cycle_completed', remaining_ready_count=0)
        original = self.health.read_bytes()
        w.persist_health_extensions(snapshot)
        self.assertEqual(self.health.read_bytes(), original)
        self.assertTrue(w.WATCHDOG_HEALTH_EXTENSIONS_FILE.exists())

    def test_progress_clock_skew_is_visible(self):
        self.write_state(7, 0, self.current + timedelta(hours=1))
        self.assertEqual(self.run_main(), 2)
        self.assertTrue(any('clock' in msg for msg in self.sent))

    def test_small_clock_skew_gets_bounded_grace(self):
        self.write_health('upload_started', self.current + timedelta(seconds=30))
        self.assertEqual(self.run_main(), 0)
        self.current += timedelta(minutes=11)
        self.assertEqual(self.run_main(), 2)

    def test_explicit_error_not_hidden_by_recent_progress(self):
        self.write_health('upload_error')
        self.write_state(7, 0, self.current)
        self.assertEqual(self.run_main(), 2)
        self.assertTrue(any('upload_error' in msg for msg in self.sent))

    def test_error_survives_corrupt_document_state(self):
        self.write_health('upload_error')
        self.state.write_text('{')
        self.assertEqual(self.run_main(), 2)
        self.assertTrue(any('upload_error' in msg and 'remaining_ready=unknown' in msg for msg in self.sent))

    def test_completed_health_with_stale_ready_still_alerts(self):
        self.current = datetime(2026, 10, 13, 6, 20)
        self.write_health('cycle_completed')
        self.assertEqual(self.run_main(), 2)
        self.assertTrue(any('READY files stale' in msg for msg in self.sent))

    def test_continuously_changing_state_is_unknown_not_empty(self):
        original = Path.read_text
        calls = 0
        def read(path, *args, **kwargs):
            nonlocal calls
            value = original(path, *args, **kwargs)
            if path == self.state:
                calls += 1
                return value + (' ' * calls)
            return value
        with patch.object(Path, 'read_text', read):
            self.assertEqual(self.run_main(), 2)
        self.assertTrue(any('remaining_ready=unknown' in msg for msg in self.sent))


if __name__ == '__main__':
    unittest.main()
