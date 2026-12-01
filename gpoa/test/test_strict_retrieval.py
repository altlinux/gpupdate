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

"""A partial GPO read is not trustworthy policy removal/restoration input."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from backend.samba_backend import samba_backend
from backend.nodomain_backend import nodomain_backend
from gpt.gpt import gpt
from test import test_backend_cleanup as cleanup


class StrictRetrievalTests(unittest.TestCase):
    def backend(self, machine=True, strict=True):
        back = samba_backend.__new__(samba_backend)
        back._is_machine = machine
        back.username = 'fixture-user'
        back.strict_policy_retrieval = strict
        back.get_policy_mode = lambda: 0
        policy = Mock(path='/fixture-policy')
        back._get_gpts = lambda *args: [policy]
        return back, policy

    def test_machine_and_user_merge_failures_propagate_in_strict_mode(self):
        for machine, method in ((True, 'merge_machine'), (False, 'merge_user')):
            with self.subTest(machine=machine):
                back, policy = self.backend(machine)
                getattr(policy, method).side_effect = OSError('unreadable GPO')
                with patch('backend.samba_backend.Dconf_registry.get_dictionary_from_dconf_file_db'), \
                        patch('backend.samba_backend.get_uid_by_username', return_value=1001):
                    with self.assertRaises(OSError):
                        back.retrieve_and_store()
                getattr(policy, method).assert_called_once_with(strict=True)

    def test_legacy_samba_keeps_its_existing_merge_contract(self):
        back, policy = self.backend(strict=False)
        policy.merge_machine.side_effect = OSError('legacy merge failure')
        with patch('backend.samba_backend.Dconf_registry.get_dictionary_from_dconf_file_db'):
            back.retrieve_and_store()
        policy.merge_machine.assert_called_once_with()

    def test_user_failover_reacquires_computer_chain_before_loopback_merge(self):
        back, _ = self.backend(machine=False)
        back.sambacreds = SimpleNamespace(selected_dc='dc-a')
        back.get_policy_mode = lambda: 1
        old, fresh = Mock(path='/dc-a/v1'), Mock(path='/dc-b/v2')
        user = Mock(path='/dc-b/user')
        calls = []
        def acquire(username=None):
            calls.append(username)
            if username is not None:
                back.sambacreds.selected_dc = 'dc-b'
                return [user]
            return [old if back.sambacreds.selected_dc == 'dc-a' else fresh]
        back._get_gpts = acquire
        with patch('backend.samba_backend.Dconf_registry.get_dictionary_from_dconf_file_db'), \
                patch('backend.samba_backend.get_uid_by_username', return_value=1001):
            back.retrieve_and_store()
        old.merge_user.assert_not_called()
        fresh.merge_user.assert_called_once_with(strict=True)
        user.merge_user.assert_called_once_with(strict=True)
        self.assertEqual(calls, [None, 'fixture-user', None, 'fixture-user'])

    def test_unavailable_nonlocal_gpo_is_not_silently_dropped(self):
        back, _ = self.backend()
        del back._get_gpts
        back.sambacreds = Mock()
        back.sambacreds.update_gpos.return_value = [SimpleNamespace(name='domain-policy')]
        back._check_sysvol_present = lambda policy: False
        with self.assertRaisesRegex(ValueError, 'no usable source'):
            back._get_gpts('fixture-user')

    def test_local_backend_uses_strict_merges_without_changing_factory_arguments(self):
        for machine in (True, False):
            with self.subTest(machine=machine):
                back = nodomain_backend.__new__(nodomain_backend)
                back.storage = Mock()
                back.is_machine, back.username = machine, 'fixture-user'
                back.strict_policy_retrieval = True
                policy = Mock()
                uid = None if machine else 1001
                with patch('backend.nodomain_backend.Dconf_registry.get_dictionary_from_dconf_file_db') as read, \
                        patch('backend.nodomain_backend.get_policy_uid', return_value=uid) as resolve, \
                        patch('backend.nodomain_backend.get_local_gpt', return_value=policy):
                    back.retrieve_and_store()
                resolve.assert_called_once_with(back.username, machine)
                read.assert_called_once_with(uid, save_dconf_db=True)
                if machine:
                    policy.merge_machine.assert_called_once_with(strict=True)
                    policy.merge_user.assert_not_called()
                else:
                    policy.merge_user.assert_called_once_with(strict=True)
                    policy.merge_machine.assert_not_called()
                    self.assertEqual(policy.username, back.username)

    def test_gpt_discovery_distinguishes_missing_files_from_read_errors(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'Machine').mkdir()
            policy = gpt.__new__(gpt)
            policy.path = directory
            policy.settings_list = ['files', 'scripts']
            self.assertEqual(policy._settings_for('machine', True),
                             dict(files=None, scripts=None, regpol=None))
            with patch('gpt.gpt.os.listdir', side_effect=PermissionError):
                with self.assertRaises(PermissionError):
                    policy._settings_for('machine', True)
            (root / 'Machine/Registry.pol').mkdir()
            with self.assertRaisesRegex(ValueError, 'Unexpected policy file'):
                policy._settings_for('machine', True)

    def test_pdc_connection_error_does_not_return_empty_gpo_list(self):
        from util.windows import smbcreds

        credentials = smbcreds.__new__(smbcreds)
        credentials.strict_policy_retrieval = True
        credentials.get_dconf_dict = Mock(return_value={})
        credentials.is_machine = True
        credentials.selected_dc = credentials.pdc_emulator_server = 'dc.example.test'
        credentials.lp = credentials.creds = None
        with patch('util.windows.samba.gpo.ADS_STRUCT') as ads:
            ads.return_value.connect.return_value = False
            with self.assertRaises(OSError):
                credentials.get_gpos('fixture-machine')

    def test_controller_never_saves_or_applies_a_failed_strict_snapshot(self):
        class Backend:
            strict_policy_retrieval = False
            def retrieve_and_store(self):
                if not self.strict_policy_retrieval:
                    raise AssertionError('controller did not enable strict retrieval')
                raise OSError('GPO cannot be read')
        for mode in ('profile', 'policy'):
            module, controller = cleanup.BackendCleanupTest()._controller()
            controller.registry_view_mode = mode
            controller.prepare_original_history = Mock()
            controller.start_frontend = Mock()
            controller.start_plugins = Mock()
            backend = Backend()
            backend.close = Mock()
            with patch.object(module, 'get_policy_uid', return_value=None), \
                    patch.object(module, 'is_root', return_value=True), \
                    patch.object(module, 'backend_factory', return_value=backend), \
                    patch.object(module, 'save_dconf') as save:
                with self.assertRaises(OSError):
                    controller.start_backend()
            save.assert_not_called()
            controller.start_frontend.assert_not_called()
            controller.start_plugins.assert_not_called()
            backend.close.assert_called_once_with()

    def test_only_authoritative_machine_runs_publish_windows_ca_snapshots(self):
        for nodomain in (False, True):
            with self.subTest(nodomain=nodomain):
                module, controller = cleanup.BackendCleanupTest()._controller()
                controller.registry_view_mode = 'profile'
                controller._gpoa_controller__args.nodomain = nodomain
                controller.prepare_original_history = Mock()
                controller._original_records = {}
                controller.prepare_registry_view = Mock()
                controller.prepare_originals = Mock()
                controller.start_frontend = Mock()
                controller.start_plugins = Mock()
                with patch.object(module, 'is_root', return_value=True), \
                        patch.object(module, 'backend_factory', return_value=Mock()), \
                        patch.object(module, 'save_dconf') as initial, \
                        patch.object(module, 'save_dconf_without_previous') as final:
                    controller.start_backend()
                for save in (initial, final):
                    self.assertFalse(save.call_args.args[2], 'modern views replace local input')
                    self.assertIs(save.call_args.kwargs.get('complete_machine', False), not nodomain)
