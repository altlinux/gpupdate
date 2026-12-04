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

"""Backend and frontend lifecycle events must not be repeated at DEBUG."""

import unittest
from unittest.mock import Mock, patch

import backend
from backend.samba_backend import samba_backend
from frontend.frontend_manager import frontend_manager
from gpoa_lib.applier_result import ApplierResult
from util import windows


def marker(code):
    return 'core[{}{:07d}]'.format(code[0], int(code[1:]))


class LogEventsTests(unittest.TestCase):
    def assert_single_event(self, captured, info, duplicate):
        messages = [record.getMessage() for record in captured.records]
        self.assertEqual(sum(marker(info) in text for text in messages), 1)
        self.assertFalse(any(marker(duplicate) in text for text in messages),
                         messages)

    def test_backend_initialization_logs_once_without_constructing_twice(self):
        for kind, nodomain, info, duplicate in (
                ('samba', False, 'I13', 'D9'),
                ('local', False, 'I14', 'D8'),
                ('samba', True, 'I14', 'D8')):
            with self.subTest(backend=kind, nodomain=nodomain):
                config, credentials, expected = Mock(), Mock(), object()
                config.get_backend.return_value = kind
                config.get_dc_list.return_value = ()
                config.get_dc.return_value = None
                config.get_dc_fallback.return_value = 'auto'
                credentials.get_domain.return_value = 'example.invalid'
                with patch.object(backend, 'GPConfig', return_value=config), \
                        patch.object(backend, 'get_policy_uid'), \
                        patch.object(backend, 'smbcreds', return_value=credentials), \
                        patch.object(backend, 'samba_backend', return_value=expected) as samba, \
                        patch.object(backend, 'nodomain_backend', return_value=expected) as local:
                    with self.assertLogs(level='DEBUG') as captured:
                        result = backend.backend_factory(None, 'HOST$', True, nodomain)
                self.assertIs(result, expected)
                selected, other = (samba, local) if kind == 'samba' and not nodomain else (local, samba)
                selected.assert_called_once()
                other.assert_not_called()
                self.assert_single_event(captured, info, duplicate)

    def refresh_backend(self, machine=True):
        instance = samba_backend.__new__(samba_backend)
        instance._is_machine = machine
        instance.strict_policy_retrieval = True
        instance.sid = 'S-1-5-21-1-2-3-1000'
        instance.sambacreds = Mock()
        instance.sambacreds.update_gpos.return_value = []
        return instance

    def test_gpo_refresh_logs_one_start_and_one_finish_for_each_target(self):
        for machine in (True, False):
            with self.subTest(machine=machine):
                instance = self.refresh_backend(machine)
                with self.assertLogs(level='DEBUG') as captured:
                    self.assertEqual(instance._get_gpts('fixture'), [])
                if machine:
                    instance.sambacreds.update_gpos.assert_called_once_with('fixture')
                else:
                    instance.sambacreds.update_gpos.assert_called_once_with(
                        'fixture', account_sid=instance.sid)
                self.assert_single_event(captured, 'I11', 'D45')
                self.assert_single_event(captured, 'I12', 'D46')

    def test_failed_gpo_refresh_does_not_log_successful_completion(self):
        instance = self.refresh_backend()
        instance.sambacreds.update_gpos.side_effect = RuntimeError('fixture failure')
        with self.assertLogs(level='DEBUG') as captured:
            with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
                instance._get_gpts('fixture')
        instance.sambacreds.update_gpos.assert_called_once_with('fixture')
        self.assert_single_event(captured, 'I11', 'D45')
        self.assertFalse(any(marker('I12') in record.getMessage()
                             for record in captured.records))

    def test_dc_connection_logs_one_attempt_and_preserves_outcome(self):
        for connected in (True, False):
            with self.subTest(connected=connected):
                credentials = windows.smbcreds.__new__(windows.smbcreds)
                credentials.is_machine = True
                credentials.get_dconf_dict = Mock(return_value={})
                credentials.selected_dc = 'dc.example.invalid'
                credentials.pdc_emulator_server = credentials.selected_dc
                credentials.lp, credentials.creds = object(), object()
                credentials.process_gpos = Mock()
                ads = Mock()
                ads.connect.return_value = connected
                ads.get_gpo_list.return_value = []
                with patch.object(windows.samba.gpo, 'ADS_STRUCT', return_value=ads) as factory:
                    with self.assertLogs(level='DEBUG') as captured:
                        if connected:
                            result = credentials._get_gpo_result('HOST$')
                            self.assertEqual(result.gpos, [])
                        else:
                            with self.assertRaisesRegex(OSError, 'Cannot connect'):
                                credentials._get_gpo_result('HOST$')
                factory.assert_called_once_with(credentials.selected_dc,
                                                credentials.lp, credentials.creds)
                ads.connect.assert_called_once_with()
                self.assert_single_event(captured, 'I15', 'D48')
                if connected:
                    ads.get_gpo_list.assert_called_once_with('HOST$')
                    credentials.process_gpos.assert_called_once_with([], 'HOST$', {})
                    self.assertTrue(any(marker('D47') in record.getMessage()
                                        for record in captured.records))
                else:
                    ads.get_gpo_list.assert_not_called()
                    credentials.process_gpos.assert_not_called()
                    self.assertTrue(any(marker('E17') in record.getMessage()
                                        for record in captured.records))

    def test_machine_phase_has_one_start_and_keeps_the_applier_result(self):
        manager = frontend_manager.__new__(frontend_manager)
        expected = ApplierResult.applied('fixture')
        applier = Mock()
        applier.apply.return_value = expected
        manager.machine_appliers = {'fixture': applier}
        manager.results = []
        with patch('frontend.frontend_manager.is_root', return_value=True):
            with self.assertLogs(level='DEBUG') as captured:
                manager.machine_apply()
        applier.apply.assert_called_once_with()
        self.assertEqual(manager.results, [expected])
        self.assert_single_event(captured, 'I10', 'D16')
        self.assertTrue(any(marker('I37') in record.getMessage()
                            for record in captured.records))
        self.assertTrue(any(marker('I38') in record.getMessage()
                            for record in captured.records))
