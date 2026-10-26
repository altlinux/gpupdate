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

import copy
import subprocess
import unittest
from unittest.mock import Mock, patch

from gpoa_lib import ApplierRunner, ExecutionContext, StorageAdapter
from gpoa_lib.frontend.ntp_applier import ntp_applier, prepare_explicit_data


PARAMETERS = 'Software/Policies/Microsoft/W32time/Parameters'
CLIENT = 'Software/Policies/Microsoft/W32time/TimeProviders/NtpClient'
SERVER = 'Software/Policies/Microsoft/W32time/TimeProviders/NtpServer'


class ChronyCommands:
    """An OS-boundary model: control writes config but does not restart chronyd."""

    def __init__(self, sources=()):
        self.configured_sources = set(sources)
        self.sources = {source: True for source in sources}
        self.configured_role = 'client'
        self.running_role = 'client'
        self.running = True
        self.calls = []
        self.failures = {}

    def execute(self, command):
        self.calls.append(command)
        if tuple(command) in self.failures:
            return self.failures[tuple(command)]
        if command[0] == '/usr/bin/systemctl':
            if len(command) != 3 or command[2] != 'chronyd':
                raise AssertionError('Unexpected service command: ' + str(command))
            operation = command[1]
            if operation == 'stop':
                self.running = False
            elif ((operation == 'start' and not self.running) or
                  (operation == 'try-restart' and self.running)):
                self.running = True
                self.running_role = self.configured_role
                self.sources = {source: True for source in self.configured_sources}
            elif operation not in ('start', 'try-restart'):
                raise AssertionError('Unexpected service operation: ' + operation)
        elif command[0] == '/usr/sbin/control':
            if command[1] != 'chrony' or command[2] not in ('client', 'server'):
                raise AssertionError('Unexpected control operation: ' + str(command))
            self.configured_role = command[2]
        elif command[0] == '/usr/bin/chronyc':
            if not self.running:
                return 1, '506 Cannot talk to daemon\n'
            if command[1] == 'offline':
                self.sources = dict.fromkeys(self.sources, False)
            elif command[1:3] == ['add', 'server']:
                if command[3] in self.sources:
                    return 1, '511 Source already present\n'
                self.sources[command[3]] = True
            elif command[1] == 'online':
                self.sources[command[2]] = True
            else:
                raise AssertionError('Unexpected chronyc operation: ' + str(command))
        else:
            raise AssertionError('Unexpected executable: ' + str(command))
        return 0, '200 OK\n'

    def popen(self, command, **kwargs):
        commands = self

        class Process:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def wait(self, timeout):
                return commands.execute(command)[0]

        return Process()

    def run(self, command, **kwargs):
        code, output = self.execute(command)
        return subprocess.CompletedProcess(command, code, stdout=output, stderr='')


class ExplicitNtpCommandTests(unittest.TestCase):
    def run_ntp(self, commands, data, activation='explicit'):
        with patch('gpoa_lib.frontend.ntp_applier.shutil.which', side_effect=lambda p: p), \
                patch('gpoa_lib.frontend.ntp_applier.subprocess.Popen', side_effect=commands.popen), \
                patch('gpoa_lib.frontend.ntp_applier.subprocess.run', side_effect=commands.run):
            return ApplierRunner(data=data, activation=activation).run('ntp')

    def test_existing_source_can_be_applied_twice_without_offlining_sources(self):
        commands = ChronyCommands(('192.0.2.42', '192.0.2.99'))
        data = {PARAMETERS: {'Type': 'NTP', 'NtpServer': '192.0.2.42,0x9'},
                SERVER: {'Enabled': 1}}
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                result = self.run_ntp(commands, data)
                self.assertTrue(result, result.error)
                self.assertEqual(commands.sources, {'192.0.2.42': True, '192.0.2.99': True})

    def test_role_change_reaches_running_daemon_when_control_only_writes_config(self):
        for enabled, role in ((1, 'server'), (0, 'client')):
            with self.subTest(role=role):
                commands = ChronyCommands(('192.0.2.42',))
                commands.configured_role = 'client' if enabled else 'server'
                commands.running_role = commands.configured_role
                data = {PARAMETERS: {'Type': 'NTP'}, SERVER: {'Enabled': enabled}}
                if enabled:
                    data[PARAMETERS]['NtpServer'] = '192.0.2.42,0x9'
                result = self.run_ntp(commands, data)
                self.assertTrue(result, result.error)
                self.assertEqual(commands.configured_role, role)
                self.assertEqual(commands.running_role, role)

    def test_new_source_is_present_after_role_restart_and_repeated_application(self):
        commands = ChronyCommands(('192.0.2.99',))
        data = {PARAMETERS: {'Type': 'NTP', 'NtpServer': '192.0.2.42,0x9'},
                SERVER: {'Enabled': 1}}
        for attempt in (1, 2):
            with self.subTest(attempt=attempt):
                result = self.run_ntp(commands, data)
                self.assertTrue(result, result.error)
                self.assertEqual(commands.running_role, 'server')
                self.assertEqual(commands.sources, {'192.0.2.42': True, '192.0.2.99': True})

    def test_other_source_errors_do_not_claim_success_or_offline_existing_sources(self):
        for code, output in ((1, '501 Not authorised\n'), (1, '506 Cannot talk to daemon\n'),
                             (2, '511 Source already present\n'), (1, '')):
            with self.subTest(code=code, output=output):
                commands = ChronyCommands(('192.0.2.99',))
                commands.failures[('/usr/bin/chronyc', 'add', 'server', '192.0.2.42')] = code, output
                data = {PARAMETERS: {'Type': 'NTP', 'NtpServer': '192.0.2.42,0x9'},
                        SERVER: {'Enabled': 1}}
                result = self.run_ntp(commands, data)
                self.assertFalse(result)
                self.assertEqual(result.data.failed_count, 1)
                self.assertEqual(commands.sources, {'192.0.2.99': True})

    def test_role_restart_failure_is_reported_before_adding_a_source(self):
        for enabled in (0, 1):
            with self.subTest(enabled=enabled):
                commands = ChronyCommands(('192.0.2.99',))
                commands.failures[('/usr/bin/systemctl', 'try-restart', 'chronyd')] = 3, ''
                data = {PARAMETERS: {'Type': 'NTP'}, SERVER: {'Enabled': enabled}}
                if enabled:
                    data[PARAMETERS]['NtpServer'] = '192.0.2.42,0x9'
                result = self.run_ntp(commands, data)
                self.assertFalse(result)
                self.assertIn('exit 3', result.error)
                self.assertEqual(commands.sources, {'192.0.2.99': True})
                self.assertFalse(any(call[0] == '/usr/bin/chronyc' for call in commands.calls))

    def test_disabling_server_role_does_not_start_a_stopped_daemon(self):
        commands = ChronyCommands()
        commands.running = False
        commands.configured_role = 'server'
        data = {PARAMETERS: {'Type': 'NTP'}, SERVER: {'Enabled': 0}}
        result = self.run_ntp(commands, data)
        self.assertTrue(result, result.error)
        self.assertEqual(commands.configured_role, 'client')
        self.assertFalse(commands.running)

    def test_client_start_stop_does_not_change_role_or_reconfigure_sources(self):
        for enabled in (0, 1):
            with self.subTest(enabled=enabled):
                commands = ChronyCommands(('192.0.2.99',))
                commands.running = not enabled
                data = {PARAMETERS: {'Type': 'NTP'}, CLIENT: {'Enabled': enabled}}
                result = self.run_ntp(commands, data)
                self.assertTrue(result, result.error)
                self.assertEqual(commands.running, bool(enabled))
                self.assertEqual(commands.calls,
                                 [['/usr/bin/systemctl', 'start' if enabled else 'stop', 'chronyd']])

    def test_policy_server_command_order_and_exit_handling_are_unchanged(self):
        commands = ChronyCommands(('192.0.2.42', '192.0.2.99'))
        data = {PARAMETERS: {'Type': 'NTP', 'NtpServer': '192.0.2.42,0x9'},
                SERVER: {'Enabled': 1},
                'Software/BaseALT/Policies/GPUpdate': {'NTPApplier': 1}}
        result = self.run_ntp(commands, data, activation='policy')
        self.assertTrue(result)
        self.assertEqual(result.data.status, 'applied')
        self.assertEqual(commands.calls, [
            ['/usr/bin/systemctl', 'start', 'chronyd'],
            ['/usr/bin/chronyc', 'offline'],
            ['/usr/bin/chronyc', 'add', 'server', '192.0.2.42'],
            ['/usr/bin/chronyc', 'online', '192.0.2.42'],
            ['/usr/sbin/control', 'chrony', 'server'],
        ])


class ExplicitNtpTests(unittest.TestCase):
    def setUp(self):
        self.data = {PARAMETERS: {'Type': 'NTP'}, CLIENT: {'Enabled': 1}}
        self.tools = patch('gpoa_lib.frontend.ntp_applier.shutil.which', return_value='/fixture/tool')
        self.tools.start()
        self.addCleanup(self.tools.stop)

    def applier(self, data=None, activation='explicit'):
        return ntp_applier(StorageAdapter.from_dict(self.data if data is None else data),
                           execution_context=ExecutionContext(activation))

    def test_explicit_operation_ignores_gate_without_modifying_source(self):
        self.data['Software/BaseALT/Policies/GPUpdate'] = {
            'NTPApplier': 0, 'GlobalExperimental': 0}
        original = copy.deepcopy(self.data)
        applier = self.applier()
        with patch.object(applier, '_start_chrony_client') as start:
            result = applier.apply()
        self.assertEqual(result.status, 'applied')
        start.assert_called_once_with()
        self.assertEqual(self.data, original)

    def test_legacy_policy_default_does_not_execute_experimental_module(self):
        applier = self.applier(activation='policy')
        with patch.object(applier, 'run', side_effect=AssertionError('disabled')):
            self.assertEqual(applier.apply().status, 'skipped')

    def test_explicit_parameter_zero_still_means_stop_not_enable(self):
        self.data[CLIENT]['Enabled'] = 0
        applier = self.applier()
        with patch.object(applier, '_stop_chrony_client') as stop, \
                patch.object(applier, '_start_chrony_client', side_effect=AssertionError('start')):
            self.assertEqual(applier.apply().status, 'applied')
        stop.assert_called_once_with()

    def test_incomplete_ambiguous_and_ignored_assignments_are_rejected(self):
        cases = [{}, {PARAMETERS: {'Type': 'NTP'}}, {CLIENT: {'Enabled': 1}},
                 {PARAMETERS: {'Type': 'Other'}, CLIENT: {'Enabled': 1}},
                 {PARAMETERS: {'Type': 'NTP'}, CLIENT: {'Enabled': True}},
                 {PARAMETERS: {'Type': 'NTP'}, CLIENT: {'Enabled': 'yes'}},
                 {**self.data, SERVER: {'Enabled': 1}},
                 {PARAMETERS: {'Type': 'NTP', 'NtpServer': 'example,0x9'}, CLIENT: {'Enabled': 1}},
                 {**self.data, 'Software/Foreign': {'value': 1}},
                 {PARAMETERS: {'Type': 'NTP', 'extra': 1}, CLIENT: {'Enabled': 1}}]
        for data in cases:
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.applier(data)

    def test_single_server_operation_requires_consumable_address(self):
        data = {PARAMETERS: {'Type': 'NTP', 'NtpServer': 'time.example,0x9'},
                SERVER: {'Enabled': 1}}
        applier = self.applier(data)
        with patch.object(applier, '_start_chrony_client') as start, \
                patch.object(applier, '_chrony_as_server') as role:
            self.assertEqual(applier.apply().status, 'applied')
        self.assertEqual(start.call_args.args[0].data, 'time.example,0x9')
        role.assert_called_once_with()
        for value in ('time.example', '', 'first second,0x9', '-option,0x9', 'time\nexample,0x9'):
            data[PARAMETERS]['NtpServer'] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.applier(data)

    def test_keys_are_normalized_but_policy_parameters_are_not_synthesized(self):
        data = {PARAMETERS.lower(): {'type': 'NTP'}, CLIENT.lower(): {'enabled': '0'}}
        prepared = prepare_explicit_data(data)
        self.assertEqual(prepared, {PARAMETERS: {'Type': 'NTP'}, CLIENT: {'Enabled': '0'}})
        self.assertNotIn('Software/BaseALT/Policies/GPUpdate', prepared)

    def test_missing_dependency_is_detected_before_any_command(self):
        with patch('gpoa_lib.frontend.ntp_applier.shutil.which', return_value=None), \
                patch('gpoa_lib.frontend.ntp_applier.subprocess.Popen') as command:
            with self.assertRaises(FileNotFoundError):
                self.applier()
        command.assert_not_called()

    def test_explicit_command_failure_is_reported_not_silently_applied(self):
        applier = self.applier()
        process = Mock()
        process.__enter__ = Mock(return_value=process)
        process.__exit__ = Mock(return_value=False)
        process.wait.return_value = 3
        with patch('gpoa_lib.frontend.ntp_applier.subprocess.Popen', return_value=process):
            result = applier.apply()
        self.assertEqual(result.failed_count, 1)
        self.assertNotEqual(result.status, 'applied')
        self.assertIn('3', result.items[0].detail)

    def test_server_disable_checks_control_and_systemctl_but_not_chronyc(self):
        data = {PARAMETERS: {'Type': 'NTP'}, SERVER: {'Enabled': 0}}
        with patch('gpoa_lib.frontend.ntp_applier.shutil.which',
                   side_effect=lambda path: path if path in
                   ('/usr/sbin/control', '/usr/bin/systemctl') else None) as tool:
            applier = self.applier(data)
        self.assertEqual([call.args[0] for call in tool.call_args_list],
                         ['/usr/bin/systemctl', '/usr/sbin/control'])
        with patch.object(applier, '_chrony_as_client') as role:
            self.assertEqual(applier.apply().status, 'applied')
        role.assert_called_once_with()

    def test_legacy_command_exit_handling_is_not_changed_by_explicit_validation(self):
        self.data['Software/BaseALT/Policies/GPUpdate'] = {'NTPApplier': 1}
        applier = self.applier(activation='policy')
        process = Mock()
        process.__enter__ = Mock(return_value=process)
        process.__exit__ = Mock(return_value=False)
        process.wait.return_value = 3
        with patch('gpoa_lib.frontend.ntp_applier.subprocess.Popen', return_value=process):
            self.assertEqual(applier.apply().status, 'applied')
