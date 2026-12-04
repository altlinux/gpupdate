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

import importlib.machinery
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from gpt.cached import load_cached_policy
from storage.dconf_registry import Dconf_registry
from gpt.files import fileentry


class CachedPolicyTests(unittest.TestCase):
    def test_failed_retrieval_never_applies_partial_policy(self):
        loader = importlib.machinery.SourceFileLoader('failed_controller_test', str(Path(__file__).parents[1] / 'gpoa'))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        controller = module.gpoa_controller.__new__(module.gpoa_controller)
        controller.username, controller.is_machine, controller.noupdate = 'host', True, False
        controller._gpoa_controller__args = SimpleNamespace(dc=None, nodomain=False)
        controller.start_frontend, controller.start_plugins = Mock(), Mock()
        backend = Mock()
        backend.retrieve_and_store.side_effect = OSError('offline')
        with patch.object(module, 'get_policy_uid', return_value=None), patch.object(module, 'is_root', return_value=True), \
                patch.object(module, 'backend_factory', return_value=backend), patch.object(module, 'save_dconf') as save:
            with self.assertRaises(OSError):
                controller.start_backend()
            save.assert_not_called()
            controller.start_frontend.assert_not_called()
            controller.start_plugins.assert_not_called()

    def tearDown(self):
        Dconf_registry.reset()

    def test_hydration_keeps_current_and_previous_preferences_consistent(self):
        prefix = 'Software/BaseALT/Policies/Preferences/user'
        data = {prefix: {'Files': "[{'uid': 'f', 'fromPath': '/source', 'apply_once': True, 'applied': 'stamp'}]"}}
        with patch.object(Dconf_registry, 'get_dictionary_from_dconf_file_db', return_value=data):
            load_cached_policy('user', 1234, False)
        self.assertIsInstance(Dconf_registry.files[0], fileentry)
        self.assertEqual(Dconf_registry.files[0].applied, 'stamp')
        self.assertEqual(Dconf_registry.global_registry_dict[prefix], Dconf_registry.global_registry_dict['Previous/' + prefix])

    def test_interrupted_withdrawal_keeps_accepted_previous_for_cached_cleanup(self):
        from gpoa_lib.storage.gpp_state import GppStateManager
        prefix = 'Software/BaseALT/Policies/Preferences/user'
        withdrawn = {'uid': 'withdrawn-file', 'remove_policy': True, 'action': 'C',
                     'policy_guid': 'old-gpo', 'targetPath': '/fixture/old-file'}
        data = {prefix: {'Files': []}, 'Previous/' + prefix: {'Files': [withdrawn]}}
        with patch.object(Dconf_registry, 'get_dictionary_from_dconf_file_db', return_value=data):
            accepted = load_cached_policy('user', 1234, False)
        removed = []
        GppStateManager('user').cleanup_removed('Files', [], lambda element, user: removed.append(element))
        self.assertIn(withdrawn, removed)
        self.assertEqual(accepted['Previous/' + prefix]['Files'], [withdrawn])

    def test_completed_cached_apply_once_keeps_current_receipt_and_pending_withdrawals(self):
        from gpoa_lib.storage.gpp_state import GppStateManager
        prefix = 'Software/BaseALT/Policies/Preferences/user'
        for kind in ('Files', 'Folders', 'Shortcuts'):
            with self.subTest(kind=kind):
                Dconf_registry.reset()
                current = {'uid': 'current', 'policy_guid': 'current-gpo', 'apply_once': True,
                           'applied': 'confirmed-success', 'is_in_user_context': True, 'type': 'FILESYSTEM'}
                previous = {'uid': 'withdrawn', 'policy_guid': 'old-gpo', 'action': 'C', 'remove_policy': True}
                data = {prefix: {kind: [current]}, 'Previous/' + prefix: {kind: [previous]}}
                with patch.object(Dconf_registry, 'get_dictionary_from_dconf_file_db', return_value=data):
                    accepted = load_cached_policy('user', 1234, False)
                state = GppStateManager('user')
                obj = getattr(Dconf_registry, kind.lower())[0]
                self.assertTrue(state.should_skip(dict(obj), kind, obj))
                self.assertEqual(obj.applied, 'confirmed-success')
                self.assertEqual(state.find_removed(kind, [dict(obj)]), [previous])
                self.assertEqual(accepted['Previous/' + prefix][kind], [previous])

    def test_cached_filters_remain_evaluable_and_serializable(self):
        from gpt.filter import Filter
        from gpoa_lib.storage.dconf_registry import _evaluate_filters
        prefix = 'Software/BaseALT/Policies/Preferences/user'
        filters = [dict(Filter('FilterComputer', name='host', negate=False))]
        data = {prefix: {'Files': str([{'uid': 'f', 'filters': filters}])}}
        with patch.object(Dconf_registry, 'get_dictionary_from_dconf_file_db', return_value=data):
            load_cached_policy('user', 1234, False)
        restored = Dconf_registry.files[0]
        self.assertEqual(filters, dict(restored)['filters'])
        with patch('gpoa_lib.storage.dconf_registry.FilterChecker._get_handlers',
                   return_value={'FilterComputer': lambda item, user: item.name == 'host'}):
            self.assertTrue(_evaluate_filters(restored.filters, 'user'))

    def test_cached_controller_does_not_construct_backend_or_save(self):
        loader = importlib.machinery.SourceFileLoader('cached_controller_test', str(Path(__file__).parents[1] / 'gpoa'))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        controller = module.gpoa_controller.__new__(module.gpoa_controller)
        controller.username, controller.is_machine, controller.noupdate = 'user', False, True
        controller._gpoa_controller__args = SimpleNamespace(dc=None)
        controller.start_frontend, controller.start_plugins = Mock(), Mock()
        with patch.object(module, 'get_policy_uid', return_value=1234), patch.object(module, 'is_root', return_value=True), \
                patch.object(module, 'backend_factory') as backend, patch.object(module, 'save_dconf') as save, \
                patch('gpt.cached.load_cached_policy') as load:
            controller.start_backend()
            backend.assert_not_called()
            save.assert_not_called()
            load.assert_called_once_with('user', 1234, False)
            controller.start_frontend.assert_called_once()
            controller.start_plugins.assert_called_once()
