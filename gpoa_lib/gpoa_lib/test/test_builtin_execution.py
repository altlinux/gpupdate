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

"""Explicit built-ins keep policy activation and unsupported scopes separate."""

import copy
import unittest
from unittest.mock import patch

from gpoa_lib import ExecutionContext, StorageAdapter
from gpoa_lib.builtin_execution import BuiltinPlugin, prepare_builtin_data
from gpoa_lib.handler_catalog import builtin_handlers


class BuiltinExecutionTests(unittest.TestCase):
    def test_machine_factories_accept_context_without_mutating_policy(self):
        for name in ('control', 'systemd', 'chromium', 'firefox',
                     'thunderbird', 'yandex_browser', 'kde', 'polkit'):
            entry = builtin_handlers()[name]
            data = {entry.branches[0]: {'Flag': '1'},
                    'Software/BaseALT/Policies/GPUpdate': {
                        'GlobalExperimental': '0'}}
            if name == 'polkit':
                data[entry.branches[0]]['Flag'] = 'Yes'
            before = copy.deepcopy(data)
            with self.subTest(name=name):
                obj = BuiltinPlugin(entry, data, None, None,
                                    ExecutionContext('explicit'))
                self.assertEqual(obj.execution_context.activation, 'explicit')
                enabled = [value for key, value in vars(obj.applier).items()
                           if key.endswith('__module_enabled')]
                self.assertEqual(enabled, [True])
                self.assertEqual(data, before)

    def test_explicit_control_bypasses_gate_without_changing_policy_mode(self):
        from gpoa_lib.frontend.control_applier import control_applier
        data = {'Software/BaseALT/Policies/Control': {'test': '1'},
                'Software/BaseALT/Policies/GPUpdate': {'ControlApplier': '0'}}
        storage = StorageAdapter.from_dict(data)
        self.assertEqual(control_applier(storage).apply().status, 'skipped')
        obj = BuiltinPlugin(builtin_handlers()['control'], data, None, None,
                            ExecutionContext('explicit'))
        with patch.object(obj.applier, 'run', return_value=[]) as run:
            self.assertEqual(obj.apply().status, 'applied')
        run.assert_called_once_with()

    def test_invalid_direct_values_and_missing_dependencies_fail_early(self):
        specs = builtin_handlers()
        for name, data in (
                ('control', {'Software/BaseALT/Policies/Control/Sub':
                             {'x': 1}}),
                ('control', {'Software/BaseALT/Policies/Control': {'x': True}}),
                ('systemd', {'Software/BaseALT/Policies/SystemdUnits':
                             {'x': 2}}),
                ('firewall', {specs['firewall'].branches[0]: {'x': 'rule'}})):
            with self.subTest(name=name), self.assertRaises(ValueError):
                prepare_builtin_data(specs[name], data)
        with self.assertRaises(NotImplementedError):
            prepare_builtin_data(specs['package'], {})

    def test_explicit_firewall_commands_do_not_hide_nonzero_exit(self):
        from gpoa_lib.frontend.appliers.firewall_rule import FirewallRule
        rule = FirewallRule('v2.30|Action=Allow|LPort=80')
        with patch('gpoa_lib.frontend.appliers.firewall_rule.'
                   'subprocess.Popen') as command:
            command.return_value.__enter__.return_value.wait.return_value = 2
            with self.assertRaises(RuntimeError):
                rule.apply(check=True)
            rule.apply()  # Preserve the old policy-mode command contract.

    def test_firewall_switch_survives_case_insensitive_source_selection(self):
        from gpoa_lib.storage.policy_source import select_handler_data
        entry = builtin_handlers()['firewall']
        data = {entry.branches[1].lower(): {'enablefirewall': '1'}}
        data = prepare_builtin_data(entry, select_handler_data(
            data, entry.branches))
        obj = BuiltinPlugin(entry, data, None, None,
                            ExecutionContext('explicit'))
        self.assertIsNotNone(obj.applier.firewall_enabled)
        self.assertEqual(obj.applier.firewall_enabled.data, '1')
