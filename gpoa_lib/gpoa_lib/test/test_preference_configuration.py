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

"""Read preference history and Machine configuration without widening scope."""

from contextlib import ExitStack
import copy
import importlib
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.frontend.folder_applier import folder_applier_user
from gpoa_lib.frontend.ini_applier import ini_applier, ini_applier_user
from gpoa_lib.storage.dynamic_attributes import DynamicAttributes
from gpoa_lib.storage.registry_profile import RegistryPolicyView, RegistryProfileView
from gpoa_lib.storage.storage_adapter import StorageAdapter
from gpoa_lib.util.gpoa_ini_parsing import GpoaConfigObj
from gpoa_lib.util.secure_paths import SECURE_PERMS_KEY, is_secure_permissions_enabled


INI = importlib.import_module('gpoa_lib.frontend.ini_applier')
CONFIG = 'Software/BaseALT/Policies/GPUpdate'
EMPTY_VALUES = 'IniFilesWriteEmptyValues'
SWITCH_BRANCH, SWITCH_NAME = SECURE_PERMS_KEY.rsplit('/', 1)


def profile_view(managed, user, machine=None, *, uid=None, cls=RegistryProfileView,
                 contextual=True, items=()):
    storage = SimpleNamespace(get_storage=lambda: managed,
                              get_ini=lambda *args: list(items),
                              get_folders=lambda *args: [])
    def read(target, **kwargs):
        return copy.deepcopy(machine if target is None and uid is not None
                             else user)
    with patch.object(cls, '_read', side_effect=read):
        return cls(storage, uid=uid, managed=managed, contextual=contextual)


class ScopedIniFormattingTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.path = Path(directory) / 'fixture.ini'
        self.stack.enter_context(patch('pwd.getpwnam', return_value=SimpleNamespace(
            pw_dir='/home/fixture', pw_uid=12345, pw_gid=12345)))
        state = Mock()
        state.should_skip.return_value = False
        self.stack.enter_context(patch.object(INI, 'GppStateManager', return_value=state))
        self.stack.enter_context(patch.object(INI, 'check_enabled', return_value=True))
        self.stack.enter_context(patch(
            'gpoa_lib.frontend.appliers.ini_file.expand_windows_var',
            side_effect=lambda path, username: path))

    def applier(self, current, previous, username=None):
        profile = {} if current is None else {CONFIG: {EMPTY_VALUES: current}}
        history = 'Previous/' + CONFIG
        managed = {**profile, history: {EMPTY_VALUES: previous}}
        item = DynamicAttributes(path=str(self.path), action='U', section='global',
                                 property='param', value='', uid='active-empty',
                                 disabled=False, apply_once=False, bypass_errors=False)
        view = profile_view(managed, profile, {},
                            uid=None if username is None else 12345, items=[item])
        return ini_applier(view) if username is None else ini_applier_user(view, username)

    def test_disable_and_removal_rewrite_matching_empty_value(self):
        for username in (None, 'fixture'):
            for current in (0, None):
                with self.subTest(username=username, current=current):
                    self.path.write_text('[global]\nparam = \n')
                    self.applier(current, 1, username).run()
                    self.assertEqual(self.path.read_text(), '[global]\nparam = ""\n')

    def test_unchanged_enabled_flag_does_not_rewrite_matching_value(self):
        for username in (None, 'fixture'):
            with self.subTest(username=username):
                self.path.write_text('[global]\nparam=\n')
                applier = self.applier(1, 1, username)
                with patch.object(GpoaConfigObj, 'write',
                                  side_effect=AssertionError('unexpected rewrite')) as write:
                    applier.run()
                write.assert_not_called()

    def test_unchanged_enabled_flag_normalizes_legacy_spelling_only_once(self):
        for username in (None, 'fixture'):
            with self.subTest(username=username):
                self.path.write_text('[global]\nparam = \n')
                self.applier(1, 1, username).run()
                self.assertEqual(self.path.read_bytes(), b'[global]\nparam=\n')
                with patch.object(GpoaConfigObj, 'write',
                                  side_effect=AssertionError('unexpected rewrite')) as write:
                    self.applier(1, 1, username).run()
                write.assert_not_called()

    def test_history_reads_do_not_turn_previous_keys_into_assignments(self):
        branch = 'Software/BaseALT/Policies/Control'
        managed = {'Previous/' + branch: {'fixture': 1}}
        selected = profile_view(managed, {})
        self.assertEqual(selected.get_key_value('Previous/' + branch + '/fixture'), 1)
        self.assertIsNone(selected.get_key_value(branch + '/fixture'))
        self.assertFalse(selected.assignment_active('Previous/' + branch + '/fixture'))
        self.assertEqual(selected.filter_hklm_entries('Previous/' + branch), [])


class MachineProtectionConfigurationTests(unittest.TestCase):
    def test_user_consumers_use_machine_switch_in_both_profile_views(self):
        managed = {'Software/BaseALT/Policies/Preferences/fixture': {'Inifiles': []}}
        machine = {SWITCH_BRANCH: {SWITCH_NAME: 1}}
        user = {SWITCH_BRANCH: {SWITCH_NAME: 0}}
        for cls in (RegistryProfileView, RegistryPolicyView):
            for contextual in (False, True):
                with self.subTest(view=cls.__name__, contextual=contextual):
                    selected = profile_view(managed, user, machine, uid=12345,
                                            cls=cls, contextual=contextual)
                    self.assertFalse(is_secure_permissions_enabled(selected))
                    with patch.object(INI, 'check_enabled', return_value=True), \
                            patch.object(INI, 'GppStateManager'), \
                            patch('gpoa_lib.frontend.folder_applier.check_enabled', return_value=True), \
                            patch('gpoa_lib.frontend.folder_applier.GppStateManager'):
                        self.assertFalse(ini_applier_user(selected, 'fixture').secure_permissions)
                        self.assertFalse(folder_applier_user(selected, 'fixture').secure_permissions)

    def test_user_assignment_cannot_disable_machine_protection(self):
        user = {SWITCH_BRANCH: {SWITCH_NAME: 1}}
        selected = profile_view(user, user, {}, uid=12345)
        self.assertTrue(is_secure_permissions_enabled(selected))

    def test_captured_machine_configuration_is_not_reread(self):
        machine = {SWITCH_BRANCH: {SWITCH_NAME: 1}}
        selected = profile_view({}, {}, machine, uid=12345)
        machine[SWITCH_BRANCH][SWITCH_NAME] = 0
        with patch.object(RegistryProfileView, '_read',
                          side_effect=AssertionError('live Machine reread')):
            self.assertFalse(is_secure_permissions_enabled(selected))

    def test_changed_machine_publication_is_not_silently_ignored(self):
        selected = profile_view({}, {}, {SWITCH_BRANCH: {SWITCH_NAME: 1}}, uid=12345)
        selected._machine_snapshot = Mock()
        selected._machine_snapshot.validate.side_effect = ValueError('publication changed')
        with self.assertRaisesRegex(ValueError, 'publication changed'):
            is_secure_permissions_enabled(selected)

    def test_explicit_sdk_dictionary_keeps_its_selected_inputs(self):
        for value, expected in ((1, False), (0, True)):
            with self.subTest(value=value):
                selected = StorageAdapter(data={SWITCH_BRANCH: {SWITCH_NAME: value}})
                self.assertEqual(is_secure_permissions_enabled(selected), expected)
