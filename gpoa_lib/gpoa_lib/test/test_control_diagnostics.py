#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2026 BaseALT Ltd.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

"""Exercise control diagnostics through the public API and a disposable tool."""

from pathlib import Path
from types import SimpleNamespace
import errno
import os
import re
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from gpoa_lib import ApplierRunner


BRANCH = 'Software/BaseALT/Policies/Control'
POPEN = subprocess.Popen
TOOL = '''
import os, sys, time
def ready():
    os.write(int(sys.argv[3]), b'1')
    os.close(int(sys.argv[3]))
if sys.argv[1] == 'missing':
    print('control: No such facility: missing', file=sys.stderr)
    raise SystemExit(1)
if sys.argv[1] == 'query-failure' and sys.argv[2] == 'list':
    raise SystemExit(9)
if sys.argv[1] == 'query-timeout' or (sys.argv[1] == 'set-timeout' and sys.argv[2] != 'list'):
    print('Timed-out fixture diagnostic', file=sys.stderr, flush=True)
    ready()
    time.sleep(30)
if sys.argv[1] == 'descendant-timeout' and sys.argv[2] != 'list':
    child = os.fork()
    if child == 0:
        time.sleep(30)
        os._exit(0)
    print('child=' + str(child), file=sys.stderr, flush=True)
    ready()
    time.sleep(30)
if sys.argv[2] == 'list':
    print('disabled enabled')
elif sys.argv[1] == 'denied':
    print('Permission denied by fixture', file=sys.stderr)
    raise SystemExit(13)
elif sys.argv[1] == 'silent-failure':
    raise SystemExit(7)
elif sys.argv[1] == 'large-error':
    os.write(2, b'fixture-error:' + b'x' * 100000)
    raise SystemExit(2)
'''


class ControlDiagnosticsTests(unittest.TestCase):
    def test_managed_query_failure_excludes_backend_text_from_results_and_logs(self):
        from gpoa_lib import StorageAdapter
        from gpoa_lib.frontend.control_applier import control_applier
        from gpoa_lib.frontend.appliers.control import ControlCommandError
        storage = StorageAdapter(data={BRANCH: {'fixture': 'enabled'}})
        storage.managed_lifecycle = SimpleNamespace(unavailable_controls=set(), restorations={})
        error = ControlCommandError('private-backend-value', facility='fixture', action='list', returncode=9)
        with patch('gpoa_lib.frontend.appliers.control.control._run_control', side_effect=error), \
                self.assertLogs(level='ERROR') as logs:
            result = control_applier(storage).apply()
        self.assertGreater(result.failed_count, 0)
        self.assertIn('exit code 9', result.items[0].detail)
        self.assertNotIn('private-backend-value', str(result.to_dict()) + '\n'.join(logs.output))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.tool = self.directory / 'control.py'
        header = Path(__file__).read_text().split('"""', 1)[0]
        self.tool.write_text(header + TOOL)
        self.children = []
        self.addCleanup(self.cleanup_children)
        external = patch('gpoa_lib.frontend.appliers.control.subprocess.Popen',
                         side_effect=self.start_tool)
        external.start()
        self.addCleanup(external.stop)

    def start_tool(self, args, **kwargs):
        self.assertEqual(args[0], '/usr/sbin/control')
        if len(args) == 2:
            args = [*args, 'status']
        if args[1] == 'unavailable':
            raise FileNotFoundError(errno.ENOENT, 'No such file or directory', args[0])
        if args[1] == 'exec-denied' and args[2] != 'list':
            raise PermissionError(errno.EACCES, 'Permission denied', args[0])
        hangs = args[1] == 'query-timeout' or (
            args[1] in ('set-timeout', 'descendant-timeout') and args[2] != 'list')
        if hangs:
            read_fd, write_fd = os.pipe()
            try:
                try:
                    child = POPEN([sys.executable, '-B', str(self.tool), *args[1:], str(write_fd)],
                                  pass_fds=(write_fd,), **kwargs)
                    self.children.append(child)
                finally:
                    os.close(write_fd)
                self.assertTrue(select.select([read_fd], [], [], 5)[0],
                                'The timeout fixture did not become ready')
                self.assertEqual(os.read(read_fd, 1), b'1')
            finally:
                os.close(read_fd)
            return child
        child = POPEN([sys.executable, '-B', str(self.tool), *args[1:]], **kwargs)
        self.children.append(child)
        if args[1] in ('set-timeout', 'descendant-timeout') and args[2] == 'list':
            # The short timeout targets the setter, not Python startup for the
            # successful list query which precedes it.
            child.wait(timeout=5)
        return child

    def cleanup_children(self):
        for child in self.children:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=3)

    def run_control(self, settings, **kwargs):
        return ApplierRunner(data={BRANCH: settings}, **kwargs).run('control')

    def test_invalid_named_state_has_an_actionable_reason(self):
        result = self.run_control({'fixture': 'invalid-state'})
        self.assertEqual(result.data.failed_count, 1)
        item = result.data.items[0]
        self.assertEqual((item.key, item.action, item.result), ('fixture', 'set', 'failed'))
        self.assertIn('invalid-state', item.detail)
        self.assertIn('disabled', item.detail)
        self.assertIn('enabled', item.detail)

    def test_invalid_numeric_state_does_not_apply_another_state(self):
        for value in (-1, 2, 50):
            with self.subTest(value=value):
                result = self.run_control({'fixture': str(value)})
                self.assertEqual(result.data.failed_count, 1)
                item = result.data.items[0]
                self.assertIn(str(value), item.detail)
                self.assertIn('disabled', item.detail)
                self.assertIn('enabled', item.detail)

    def test_command_failure_retains_exit_code_and_stderr(self):
        result = self.run_control({'denied': '1'})
        self.assertEqual(result.data.failed_count, 1)
        detail = result.data.items[0].detail
        self.assertIn('denied', detail)
        self.assertIn('exit code 13', detail)
        self.assertIn('Permission denied by fixture', detail)

    def test_missing_facility_is_a_failed_application_with_its_reason(self):
        result = self.run_control({'missing': '1'})
        self.assertFalse(result)
        self.assertIn('No such facility: missing', result.error)
        self.assertEqual(result.data.status, 'failed')
        self.assertEqual(result.data.failed_count, 1)
        item = result.data.items[0]
        self.assertEqual(item.key, 'missing')
        self.assertIn('No such facility: missing', item.detail)
        self.assertIn('exit code 1', item.detail)

    def test_original_query_failure_reports_facility_operation_and_code_without_backend_text(self):
        from gpoa_lib.frontend.original_state import read_control, ControlObservationError

        facilities = self.directory / 'facilities'
        facilities.mkdir()
        for name in ('query-failure', 'denied', 'exec-denied'):
            (facilities / name).touch()
        with patch('gpoa_lib.frontend.appliers.control.CONTROL_FACILITIES_DIR', facilities):
            for name, operation, reason in (
                    ('query-failure', 'list', 'exit code 9'),
                    ('denied', 'status', 'exit code 13'),
                    ('exec-denied', 'status', 'PermissionError')):
                with self.subTest(facility=name), self.assertRaises(ControlObservationError) as failure:
                    read_control(name)
                detail = failure.exception.diagnostic
                self.assertIn(name, detail)
                self.assertIn(operation, detail)
                self.assertIn(reason, detail)
                self.assertNotIn('Permission denied', detail)
                self.assertNotIn('fixture', detail)

    def test_only_absent_registration_is_a_deferred_query_not_a_nonexecutable_facility(self):
        from gpoa_lib.frontend.original_state import read_control, ControlObservationError
        from gpoa_lib.frontend.appliers.control import ControlUnavailableError

        facilities = self.directory / 'facilities'
        facilities.mkdir()
        with patch('gpoa_lib.frontend.appliers.control.CONTROL_FACILITIES_DIR', facilities):
            with self.assertRaises(ControlUnavailableError) as failure:
                read_control('missing')
            self.assertEqual(failure.exception.facility, 'missing')
            self.assertEqual(failure.exception.action, 'list')
            (facilities / 'missing').touch(mode=0o600)
            with self.assertRaises(ControlObservationError) as failure:
                read_control('missing')
            self.assertIn('missing list', failure.exception.diagnostic)
            self.assertIn('exit code 1', failure.exception.diagnostic)

    def test_dangling_registration_is_a_query_error_not_a_pending_facility(self):
        from gpoa_lib.frontend.original_state import read_control, ControlObservationError
        facilities = self.directory / 'facilities'
        facilities.mkdir()
        (facilities / 'missing').symlink_to(facilities / 'withdrawn-target')
        with patch('gpoa_lib.frontend.appliers.control.CONTROL_FACILITIES_DIR', facilities):
            with self.assertRaises(ControlObservationError):
                read_control('missing')

    def test_unreadable_registration_does_not_authorize_a_missing_facility_skip(self):
        from gpoa_lib.frontend.original_state import read_control, ControlObservationError

        with patch('gpoa_lib.frontend.appliers.control.Path.lstat',
                   side_effect=PermissionError('private registration failure')):
            with self.assertRaises(ControlObservationError) as failure:
                read_control('missing')
        self.assertIn('missing list', failure.exception.diagnostic)
        self.assertNotIn('private registration failure', failure.exception.diagnostic)

    def test_original_timeout_and_invalid_state_diagnostics_exclude_values_and_stderr(self):
        from gpoa_lib.frontend.original_state import read_control, ControlObservationError
        from gpoa_lib.frontend.appliers.control import ControlCommandError

        command = 'gpoa_lib.frontend.appliers.control.control._run_control'
        error = ControlCommandError('private timeout diagnostic', facility='example', action='list',
                                    returncode=-9, timeout=3)
        with patch(command, side_effect=error), self.assertRaises(ControlObservationError) as failure:
            read_control('example')
        self.assertIn('example list: timed out after 3 seconds', failure.exception.diagnostic)
        self.assertNotIn('private', failure.exception.diagnostic)
        with patch(command, side_effect=[(b'enabled disabled\n', ''), (b'private-current-state\n', '')]):
            with self.assertRaises(ControlObservationError) as failure:
                read_control('example')
        self.assertIn('example status', failure.exception.diagnostic)
        self.assertNotIn('private-current-state', failure.exception.diagnostic)

    def test_success_and_partial_application_keep_every_item(self):
        success = self.run_control({'fixture': '1'})
        self.assertTrue(success, success.error)
        self.assertEqual(success.data.status, 'applied')
        self.assertEqual((success.data.applied_count, success.data.failed_count), (1, 0))
        mixed = self.run_control({'missing': '1', 'fixture': 'enabled'})
        self.assertFalse(mixed)
        self.assertIn('No such facility: missing', mixed.error)
        self.assertEqual(mixed.data.status, 'partial')
        self.assertEqual((mixed.data.applied_count, mixed.data.failed_count), (1, 1))
        self.assertEqual({item.key for item in mixed.data.items}, {'missing', 'fixture'})

    def test_failed_queries_and_silent_setters_keep_their_exit_codes(self):
        for name, code in (('query-failure', 9), ('silent-failure', 7)):
            with self.subTest(name=name):
                result = self.run_control({name: '1'})
                self.assertEqual(result.data.status, 'failed')
                self.assertIn('exit code ' + str(code), result.data.items[0].detail)

    def test_missing_tool_and_execution_denial_reach_the_consumer(self):
        for name, reason in (('unavailable', 'No such file or directory'), ('exec-denied', 'Permission denied')):
            with self.subTest(name=name):
                result = self.run_control({name: '1'})
                self.assertEqual(result.data.failed_count, 1)
                self.assertIn(reason, result.data.items[0].detail)

    def test_large_stderr_is_bounded_without_a_pipe_deadlock(self):
        started = time.monotonic()
        result = self.run_control({'large-error': '1'})
        detail = result.data.items[0].detail
        self.assertIn('fixture-error:', detail)
        self.assertIn('exit code 2', detail)
        self.assertIn('[truncated]', detail)
        self.assertLess(len(detail), 4300)
        self.assertLess(time.monotonic() - started, 3)

    def test_query_and_set_timeouts_keep_a_reason_and_reap_the_tool(self):
        for name in ('query-timeout', 'set-timeout'):
            with self.subTest(name=name), patch(
                    'gpoa_lib.frontend.appliers.control.CONTROL_TIMEOUT', 0.1):
                started = time.monotonic()
                result = self.run_control({name: '1'})
                self.assertEqual(result.data.failed_count, 1)
                detail = result.data.items[0].detail
                self.assertIn('timed out', detail)
                self.assertIn('Timed-out fixture diagnostic', detail)
                self.assertLess(time.monotonic() - started, 2)
                self.assertTrue(all(child.poll() is not None for child in self.children))

    def test_disabled_applier_explains_why_no_control_was_applied(self):
        result = ApplierRunner(data={
            BRANCH: {'fixture': '1'},
            'Software/BaseALT/Policies/GPUpdate': {'ControlApplier': 0},
        }).run('control')
        self.assertFalse(result)
        self.assertIn('disabled', result.error)
        self.assertEqual(result.data.status, 'skipped')
        self.assertIn('ControlApplier', result.data.error)
        self.assertIn('disabled', result.data.error)
        self.assertEqual(self.children, [])

    def test_invalid_source_returns_a_structured_failure_instead_of_raising(self):
        result = ApplierRunner(data=1).run('control')
        self.assertFalse(result)
        self.assertTrue(result.error)
        self.assertEqual(result.data.status, 'failed')
        self.assertEqual(result.data.error, result.error)
        self.assertEqual(self.children, [])

    def test_timeout_stops_the_control_facility_descendant_too(self):
        sentinel = POPEN([sys.executable, '-B', '-c', 'import time; time.sleep(30)'],
                         start_new_session=True)
        self.children.append(sentinel)
        with patch('gpoa_lib.frontend.appliers.control.CONTROL_TIMEOUT', 0.5):
            result = self.run_control({'descendant-timeout': '1'})
        self.assertFalse(result)
        self.assertIsNone(sentinel.poll(), 'An unrelated process was stopped')
        self.assertIn('timed out', result.error)
        match = re.search(r'child=(\d+)', result.error)
        self.assertIsNotNone(match, result.error)
        child = int(match[1])

        def alive():
            try:
                state = Path('/proc', str(child), 'stat').read_text().rsplit(') ', 1)[1].split()[0]
                return state not in ('Z', 'X')
            except (FileNotFoundError, ProcessLookupError):
                return False

        try:
            deadline = time.monotonic() + 0.5
            while alive() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertFalse(alive(), 'A control facility still runs after its command timed out')
        finally:
            if alive():
                os.kill(child, signal.SIGKILL)
