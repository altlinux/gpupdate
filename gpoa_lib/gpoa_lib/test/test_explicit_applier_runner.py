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
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from gpoa_lib import ApplierRunner, ApplierResult, ItemStatus, Result
from gpoa_lib.frontend.ntp_applier import ntp_applier


PARAMETERS = 'Software/Policies/Microsoft/W32time/Parameters'
CLIENT = 'Software/Policies/Microsoft/W32time/TimeProviders/NtpClient'


class ExplicitApplierRunnerTests(unittest.TestCase):
    def setUp(self):
        self.data = {PARAMETERS: {'Type': 'NTP'}, CLIENT: {'Enabled': 1},
                     'Software/BaseALT/Policies/GPUpdate': {'NTPApplier': 0}}
        self.tools = patch('gpoa_lib.frontend.ntp_applier.shutil.which', return_value='/fixture/tool')
        self.tools.start()
        self.addCleanup(self.tools.stop)

    def runner(self, **kwargs):
        kwargs.setdefault('data', self.data)
        kwargs.setdefault('activation', 'explicit')
        return ApplierRunner(**kwargs)

    def test_explicit_runner_uses_real_ntp_without_policy_activation_flags(self):
        original = copy.deepcopy(self.data)
        with patch.object(ntp_applier, '_start_chrony_client') as start:
            result = self.runner().run('ntp')
        self.assertTrue(result, result.error)
        self.assertEqual(result.data.status, 'applied')
        start.assert_called_once_with()
        self.assertEqual(self.data, original)
        self.assertEqual(ApplierRunner(data=self.data).activation, 'policy')

    def test_check_is_routing_only_and_unsupported_components_fail_early(self):
        runner = self.runner()
        with patch('gpoa_lib.applier_runner.read_policy_data', side_effect=AssertionError('read')):
            checked = runner.check('ntp', keys=[PARAMETERS + '/Type', CLIENT + '/Enabled'])
            self.assertTrue(checked, checked.error)
            self.assertEqual(checked.data['activation'], 'explicit')
            self.assertFalse(runner.run('firewall'))
            self.assertFalse(runner.run('gsettings'))
            self.assertFalse(runner.run('unknown'))
            self.assertFalse(self.runner(uid=1234).run('ntp'))

    def test_empty_or_incomplete_selection_never_constructs_applier(self):
        with patch('gpoa_lib.applier_runner.read_policy_data', return_value=self.data), \
                patch('gpoa_lib.applier_runner.StorageAdapter.from_dict',
                      side_effect=AssertionError('constructor preparation')) as storage:
            for keys in ([], [PARAMETERS + '/Type'], ['Software/Foreign/flag']):
                with self.subTest(keys=keys):
                    self.assertFalse(self.runner().run('ntp', keys=keys))
        storage.assert_not_called()
        self.assertFalse(self.runner().run('ntp', prefix='Software/Custom'))

    def test_both_activation_modes_require_confirmed_structured_application(self):
        obj = Mock()
        for activation in ('policy', 'explicit'):
            runner = self.runner(activation=activation)
            for status in ('applied', 'partial', 'failed', 'skipped', 'not_implemented'):
                expected = ApplierResult('ntp', status)
                obj.apply.return_value = expected
                with self.subTest(activation=activation, status=status), patch.object(
                        runner, 'create', return_value=Result.ok_result(obj)):
                    result = runner.run('ntp')
                    self.assertEqual(bool(result), status == 'applied')
                    self.assertIs(result.data, expected)
                    if status != 'applied':
                        self.assertTrue(result.error)
            for value in (None, False, True, 'ok'):
                obj.apply.return_value = value
                with self.subTest(activation=activation, value=value), patch.object(
                        runner, 'create', return_value=Result.ok_result(obj)):
                    result = runner.run('ntp')
                    self.assertFalse(result)
                    self.assertEqual(result.data.status, 'failed')
                    self.assertIn('ApplierResult', result.error)
            obj.apply.return_value = ApplierResult.applied('ntp', [ItemStatus('x', 'set', 'skipped')])
            with patch.object(runner, 'create', return_value=Result.ok_result(obj)):
                self.assertFalse(runner.run('ntp'))

    def test_constructor_and_command_failures_return_structured_failure(self):
        runner = self.runner()
        with patch('gpoa_lib.frontend.ntp_applier.shutil.which', return_value=None):
            result = runner.run('ntp')
        self.assertFalse(result)
        self.assertEqual(result.data.status, 'failed')
        with patch.object(ntp_applier, '_start_chrony_client', side_effect=OSError('fixture')):
            result = runner.run('ntp')
        self.assertFalse(result)
        self.assertEqual(result.data.failed_count, 1)

    def test_native_database_reads_never_fall_back_to_policy_or_empty_data(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            ini = directory / 'db.d'
            ini.mkdir()
            (ini / 'policy').write_text('[' + PARAMETERS + "]\nType='NTP'\n[" + CLIENT + ']\nEnabled=0\n')
            subprocess.run(['dconf', 'compile', str(directory / 'local'), str(ini)],
                           check=True, capture_output=True)
            with patch('gpoa_lib.applier_runner.DCONF_DB_DIR', directory):
                runner = ApplierRunner(db_name='local', activation='explicit')
                with patch.object(ntp_applier, '_stop_chrony_client') as stop:
                    self.assertTrue(runner.run('ntp'))
                stop.assert_called_once_with()
                self.assertFalse(ApplierRunner(db_name='missing', activation='explicit').run('ntp'))
                self.assertFalse(ApplierRunner(data={}, db_name='local', activation='explicit').run('ntp'))
                (directory / 'local').write_bytes(b'broken')
                self.assertFalse(runner.run('ntp'))

    def test_invalid_activation_and_keyboard_interrupt_do_not_run(self):
        with self.assertRaises(ValueError):
            self.runner(activation='force')
        runner = self.runner()
        with patch.object(runner, 'create', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                runner.run('ntp')
        with patch.object(runner, 'run', side_effect=AssertionError('must use strict run')):
            with self.assertRaises(ValueError):
                runner.run_auto([PARAMETERS + '/Type', CLIENT + '/Enabled'])
