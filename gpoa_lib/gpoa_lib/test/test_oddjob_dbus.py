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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

import io
import json
import logging
import subprocess
import time
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.util import dbus


@unittest.skipIf(dbus.dbus is None, 'dbus-python unavailable')
class OddjobCallTests(unittest.TestCase):
    def test_each_method_receives_remaining_seconds(self):
        for root, user, force, method, signature, arguments in (
                (True, None, False, 'gpupdate_computer', None, []),
                (False, None, True, 'gpupdate_computer_force', None, []),
                (False, 'alice', False, 'gpupdate', None, []),
                (False, 'alice', True, 'gpupdate_force', None, []),
                (True, 'alice', False, 'gpupdatefor', 's', ['alice'])):
            with self.subTest(method=method), patch.object(dbus, 'is_root', return_value=root), \
                    patch.object(dbus.time, 'monotonic', return_value=15.0):
                bus = Mock()
                self.assertIs(dbus._call_oddjob(bus, user, force, 610.0), bus.call_blocking.return_value)
                service = 'ru.basealt.oddjob_gpupdate'
                bus.call_blocking.assert_called_once_with(
                    service, '/', service, method, signature, arguments, timeout=595.0)

    def test_redhat_service_is_used_only_if_basealt_does_not_exist(self):
        bus = Mock()
        bus.get_object.side_effect = [dbus.dbus.DBusException(
            name='org.freedesktop.DBus.Error.ServiceUnknown'), Mock()]
        with patch.object(dbus.time, 'monotonic', return_value=10.0):
            dbus._call_oddjob(bus, None, False, 610.0)
        self.assertEqual(bus.call_blocking.call_args.args[0], 'com.redhat.oddjob_gpupdate')
        self.assertEqual(bus.call_blocking.call_args.kwargs['timeout'], 600.0)

    def test_expired_discovery_budget_does_not_dispatch(self):
        bus = Mock()
        with patch.object(dbus.time, 'monotonic', return_value=10.0), \
                self.assertRaises(TimeoutError):
            dbus._call_oddjob(bus, None, False, 10.0)
        bus.call_blocking.assert_not_called()

    def test_worker_reports_no_reply_without_retrying(self):
        request = json.dumps([None, False, 100, 50])
        error = dbus.dbus.DBusException(name='org.freedesktop.DBus.Error.NoReply')
        with patch.object(dbus.sys, 'stdin', io.StringIO(request)), \
                patch.object(dbus.dbus, 'SystemBus'), \
                patch.object(dbus, 'is_oddjobd_gpupdate_accessible', return_value=True), \
                patch.object(dbus, '_call_oddjob', side_effect=error) as call, \
                patch.object(dbus.logging, 'getLogger'), patch.object(dbus.logging, 'error'):
            self.assertEqual(dbus._run_oddjob_worker(), 124)
        call.assert_called_once()

    def test_worker_error_is_coded_and_never_contaminates_reply_stdout(self):
        request = json.dumps([None, False, 100, logging.ERROR])
        with patch.object(dbus.sys, 'stdin', io.StringIO(request)), \
                patch.object(dbus.sys, 'stdout', io.StringIO()) as output, \
                patch.object(dbus.dbus, 'SystemBus'), \
                patch.object(dbus, 'is_oddjobd_gpupdate_accessible', return_value=True), \
                patch.object(dbus, '_call_oddjob', side_effect=RuntimeError('fixture failure')), \
                self.assertLogs(level='ERROR') as captured:
            self.assertEqual(dbus._run_oddjob_worker(), 1)
        self.assertEqual(output.getvalue(), '')
        self.assertEqual(len(captured.records), 1)
        self.assertIn('core[E0000084]', captured.records[0].getMessage())


class OddjobWatchdogTests(unittest.TestCase):
    def test_coded_server_output_is_forwarded_without_a_second_prefix(self):
        line = '2026-12-04 00:00:00.000|core[E0000083]| Policy processing failed'
        with patch('sys.stdout', new_callable=io.StringIO) as output:
            self.assertEqual(dbus.print_dbus_result([1, '', line]), 1)
        self.assertEqual(output.getvalue(), line + '\n')

    def test_outer_deadline_covers_blocked_worker_startup(self):
        started = time.monotonic()
        with patch.object(dbus, '_ODDJOB_WORKER', 'import time; time.sleep(30)'), \
                patch.object(dbus, '_DBUS_TIMEOUT_SECONDS', 0.2), \
                self.assertRaisesRegex(TimeoutError, 'policy application may continue'):
            dbus.dbus_runner().run()
        self.assertLess(time.monotonic() - started, 3.0)

    def test_success_returns_the_server_status_not_the_worker_exit(self):
        reply = subprocess.CompletedProcess([], 0, stdout='[5, "fixture"]')
        with patch.object(dbus.subprocess, 'run', return_value=reply) as run, \
                patch('sys.stdout', new_callable=io.StringIO) as output:
            self.assertEqual(dbus.dbus_runner('alice').run(), 5)
        self.assertEqual(output.getvalue(), 'fixture\n')
        run.assert_called_once()
        self.assertLessEqual(run.call_args.kwargs['timeout'], 600.0)
