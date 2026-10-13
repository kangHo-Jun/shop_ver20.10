import contextlib
import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import watchdog_check as w


class PidTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.current = datetime(2026, 10, 13, 10, 18, 56)
        for name, value in [('LOGS_DIR', self.root), ('PID_FILE', self.root / 'server.pid'),
                            ('HEALTH_STATUS_FILE', self.root / 'health.json'),
                            ('PID_PROBE_STATE_FILE', self.root / 'pid_probe.json')]:
            p = patch.object(w, name, value, create=True)
            p.start()
            self.addCleanup(p.stop)
        self.started = datetime(2026, 10, 13, 6, 2, 49)
        p = patch.object(w, 'now', return_value=self.current)
        p.start()
        self.addCleanup(p.stop)
        w.PID_FILE.write_text('9228')

    def alive(self, **extra):
        return dict(state='alive', pid=9228, name='python', started_at=self.started.isoformat(), **extra)

    def process(self, payload, code=0):
        return subprocess.CompletedProcess([], code, json.dumps(payload), '')

    def evidence(self, probe, prior=None, listener='9228', health=None):
        self.health = health or dict(pid=9228, running=True, timestamp=(self.current - timedelta(seconds=40)).isoformat())
        w.HEALTH_STATUS_FILE.write_text(json.dumps(self.health))
        if prior:
            w.PID_PROBE_STATE_FILE.write_text(json.dumps(prior))
        state = dict(pid_file='9228', pid_probe=probe, pid_alive=probe['state'] == 'alive',
                     health=self.health, now_ts=self.current, server_listener_pid=listener,
                     app_log_age_min=0.678, pid_file_mtime=self.started + timedelta(seconds=31))
        with patch.object(w, 'listener_pid', return_value=listener), \
             patch.object(w, 'file_age_minutes', return_value=0.678):
            w.validate_pid_evidence(state)
        return state

    def test_confirmed_alive_has_identity(self):
        with patch.object(w, 'run_command', return_value=self.process(self.alive())), \
             patch.object(w, 'native_pid_probe') as native:
            result = w.probe_pid('9228')
        self.assertEqual(result['state'], 'alive')
        self.assertEqual(result['started_at'], self.started.isoformat())
        native.assert_not_called()

    def test_timeout_is_not_absent_and_native_confirms_alive(self):
        failure = subprocess.CompletedProcess([], 1, '', '')
        failure.error_type = 'timeout'
        with patch.object(w, 'run_command', return_value=failure), \
             patch.object(w, 'native_pid_probe', return_value=self.alive()):
            result = w.probe_pid('9228')
        self.assertEqual(result['state'], 'alive')
        self.assertEqual(result['query_error_type'], 'timeout')

    def test_execution_error_and_generic_exit_are_unknown(self):
        for kind in ['execution_error', None]:
            failure = subprocess.CompletedProcess([], 1, '', 'must not be logged')
            if kind:
                failure.error_type = kind
            with patch.object(w, 'run_command', return_value=failure), \
                 patch.object(w, 'native_pid_probe', return_value={'state': 'unknown', 'error_type': 'access_denied'}):
                result = w.probe_pid('9228')
            self.assertEqual(result['state'], 'unknown')
            self.assertNotIn('must not be logged', json.dumps(result))

    def test_two_independent_absent_observations_are_absent(self):
        with patch.object(w, 'run_command', return_value=self.process({'state': 'absent'}, 3)), \
             patch.object(w, 'native_pid_probe', return_value={'state': 'absent'}):
            self.assertEqual(w.probe_pid('9228')['state'], 'absent')

    def test_absent_vs_native_alive_is_conflict(self):
        with patch.object(w, 'run_command', return_value=self.process({'state': 'absent'}, 3)), \
             patch.object(w, 'native_pid_probe', return_value=self.alive()):
            self.assertEqual(w.probe_pid('9228')['state'], 'conflict')

    def test_invalid_pid_does_not_execute_commands(self):
        with patch.object(w, 'run_command') as command:
            self.assertEqual(w.probe_pid('9228; secret')['state'], 'unknown')
        command.assert_not_called()

    def test_today_timeout_with_matching_heartbeat_gets_one_uncertain_cycle(self):
        state = self.evidence({'state': 'unknown', 'error_type': 'timeout'})
        self.assertIsNone(state['pid_failure'])
        self.assertEqual(state['pid_evidence'], 'uncertain_with_fresh_heartbeat')
        self.assertIsNone(state['pid_alive'])

    def test_persistent_uncertainty_alerts_on_second_cycle(self):
        self.evidence({'state': 'unknown', 'error_type': 'timeout'})
        state = self.evidence({'state': 'unknown', 'error_type': 'timeout'})
        self.assertIn('uncertain', state['pid_failure'])

    def test_unknown_without_matching_listener_alerts(self):
        state = self.evidence({'state': 'unknown'}, listener='1111')
        self.assertIn('uncertain', state['pid_failure'])

    def test_unknown_with_stale_heartbeat_alerts(self):
        state = self.evidence({'state': 'unknown'}, health=dict(pid=9228, running=True,
                              timestamp=(self.current - timedelta(minutes=3)).isoformat()))
        self.assertIn('uncertain', state['pid_failure'])

    def test_absence_with_matching_listener_is_conflict_not_success(self):
        state = self.evidence({'state': 'absent'})
        self.assertIn('conflict', state['pid_failure'])

    def test_real_absence_alerts(self):
        state = self.evidence({'state': 'absent'}, listener=None)
        self.assertIn('stale', state['pid_failure'])

    def test_reused_pid_started_after_pid_file_alerts(self):
        reused = self.alive()
        reused['started_at'] = self.current.isoformat()
        state = self.evidence(reused)
        self.assertIn('identity', state['pid_failure'])

    def test_wrong_process_name_alerts(self):
        probe = self.alive()
        probe['name'] = 'other'
        self.assertIn('identity', self.evidence(probe)['pid_failure'])

    def test_conflict_does_not_get_uncertain_grace(self):
        self.assertIn('conflict', self.evidence({'state': 'conflict'})['pid_failure'])

    def test_future_heartbeat_does_not_validate_unknown(self):
        state = self.evidence({'state': 'unknown'}, health=dict(pid=9228, running=True,
                              timestamp=(self.current + timedelta(minutes=3)).isoformat()))
        self.assertIn('uncertain', state['pid_failure'])

    def test_run_command_records_safe_error_type(self):
        for error, expected in [(subprocess.TimeoutExpired('sensitive command', 10), 'timeout'),
                                (OSError('sensitive path'), 'execution_error')]:
            with patch('subprocess.run', side_effect=error):
                result = w.run_command(['test'])
            self.assertEqual(result.error_type, expected)

    def test_confirmed_alive_with_other_listener_alerts(self):
        self.assertIn('identity', self.evidence(self.alive(), listener='1111')['pid_failure'])

    def test_confirmed_alive_with_other_health_pid_alerts(self):
        self.assertIn('identity', self.evidence(self.alive(), health=dict(pid=1111, running=True,
                      timestamp=self.current.isoformat()))['pid_failure'])

    def test_identity_change_with_same_pid_file_alerts(self):
        prior = dict(pid='9228', started_at=(self.started - timedelta(minutes=1)).isoformat(),
                     pid_file_mtime=(self.started + timedelta(seconds=31)).isoformat())
        self.assertIn('identity', self.evidence(self.alive(), prior=prior)['pid_failure'])

    def test_persistence_failure_cannot_repeat_uncertain_grace(self):
        with patch.object(w.os, 'replace', side_effect=OSError('secret path')):
            state = self.evidence({'state': 'unknown'})
        self.assertIn('persistence failed', state['pid_failure'])

    def test_native_alive_failure_diagnostic_is_redacted(self):
        state = self.evidence(dict(self.alive(), source='native_fallback', query_error_type='timeout'))
        self.assertIsNone(state['pid_failure'])
        record = json.loads(w.PID_PROBE_STATE_FILE.read_text())
        self.assertEqual(record['query_error_type'], 'timeout')
        self.assertIn('checked_at', record)
        self.assertNotIn('stderr', record)

    def test_negative_query_rechecked_before_delivery_and_recovers_without_alert(self):
        import test_watchdog_upload as uploads
        fixture = uploads.UploadTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        runtime = fixture.runtime
        def snapshot():
            value = runtime()
            value.update(pid_probe={'state': 'conflict', 'source': 'native_fallback'},
                         pid_file_mtime=self.started + timedelta(seconds=31))
            return value
        fixture.runtime = snapshot
        self.write_fixture_health(fixture)
        with patch.object(w, 'probe_pid', return_value=self.alive()) as retry, \
             patch.object(w, 'listener_pid', return_value='9228'):
            self.assertEqual(fixture.run_main(), 0)
        retry.assert_called_once_with('9228')
        self.assertEqual(fixture.sent, [])

    def write_fixture_health(self, fixture):
        payload = json.loads(fixture.health.read_text())
        payload.update(pid=9228, running=True)
        fixture.health.write_text(json.dumps(payload))

    def test_real_absence_remains_alertable_at_main_boundary(self):
        import test_watchdog_upload as uploads
        fixture = uploads.UploadTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        runtime = fixture.runtime
        def snapshot():
            value = runtime()
            value.update(pid_probe={'state': 'absent'}, server_listener_pid=None,
                         pid_alive=False, pid_file_mtime=self.started + timedelta(seconds=31))
            return value
        fixture.runtime = snapshot
        self.write_fixture_health(fixture)
        with patch.object(w, 'probe_pid', return_value={'state': 'absent'}), \
             patch.object(w, 'listener_pid', return_value=None), patch.object(w, 'AUTO_RECOVER', False):
            self.assertEqual(fixture.run_main(), 2)
        self.assertTrue(any('run_server.pid stale' in msg for msg in fixture.sent))

    def test_persistent_uncertainty_is_alerted_without_recovery_at_main_boundary(self):
        import test_watchdog_upload as uploads
        fixture = uploads.UploadTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        runtime = fixture.runtime
        def snapshot():
            value = runtime()
            value.update(pid_probe={'state': 'unknown', 'error_type': 'access_denied'},
                         pid_alive=None, pid_file_mtime=self.started + timedelta(seconds=31))
            return value
        fixture.runtime = snapshot
        self.write_fixture_health(fixture)
        w.PID_PROBE_STATE_FILE.write_text(json.dumps(dict(pid='9228', unknown_count=1)))
        with patch.object(w, 'probe_pid', return_value={'state': 'unknown'}), \
             patch.object(w, 'listener_pid', return_value='9228'), patch.object(w, 'file_age_minutes', return_value=0.1):
            self.assertEqual(fixture.run_main(), 2)
        self.assertTrue(any('probe uncertain' in msg for msg in fixture.sent))


if __name__ == '__main__':
    unittest.main()
