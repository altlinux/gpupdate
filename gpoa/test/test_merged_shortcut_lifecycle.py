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

import json
from unittest import TestCase
from unittest.mock import Mock, patch
from frontend.shortcut_applier import shortcut_applier_user
from gpt.shortcuts import shortcut
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.gpp_state import merge_applied_markers


class MergedShortcutLifecycleTest(TestCase):
    def test_contextual_merge_uses_the_frozen_machine_preferences(self):
        machine = shortcut(dest='link', path='/bin/true', arguments='', name='Accepted', action='R')
        machine.uid, machine.policy_guid = 'accepted-item', 'accepted-policy'
        accepted = {'Software/BaseALT/Policies/Preferences/Machine': {'Shortcuts': [dict(machine)]}}
        for live in ({}, {'Software/BaseALT/Policies/Preferences/Machine': {'Shortcuts': 'corrupt'}}):
            with self.subTest(live=live), patch.object(Dconf_registry, 'shortcuts', []), \
                    patch('frontend.shortcut_applier._filter_objects', side_effect=lambda objects, user: objects):
                storage = Mock()
                storage._contextual = True
                storage.machine_policy_context.return_value = ('domain', True)
                storage.get_policy_data.return_value = accepted
                storage.get_dictionary_from_dconf_file_db.return_value = live
                storage.get_key_value.return_value = 1
                shortcut_applier_user(storage, 'alice')
                self.assertEqual([obj.uid for obj in Dconf_registry.shortcuts], ['accepted-item'])
                storage.get_dictionary_from_dconf_file_db.assert_not_called()

    def test_contextual_merge_errors_and_partial_authority_do_not_become_withdrawal(self):
        cases = ((True, {'Software/BaseALT/Policies/Preferences/Machine': {'Shortcuts': 'corrupt'}}),
                 (False, {}))
        for complete, data in cases:
            with self.subTest(complete=complete), patch.object(Dconf_registry, 'shortcuts', []):
                storage = Mock()
                storage._contextual = True
                storage.machine_policy_context.return_value = ('domain' if complete else 'local', complete)
                storage.get_policy_data.return_value = data
                storage.get_dictionary_from_dconf_file_db.return_value = {}
                storage.get_key_value.return_value = 1
                with self.assertRaises(ValueError):
                    shortcut_applier_user(storage, 'alice')
                self.assertEqual(Dconf_registry.shortcuts, [])

    def test_user_owned_marker_survives_refresh_without_machine_stamp(self):
        machine = shortcut(dest='/tmp/link', path='/bin/true', arguments='', name='test', action='R')
        machine.uid, machine.policy_guid, machine.apply_once = 'one', 'machine-gpo', True
        machine.applied = 'machine stamp must not be borrowed'
        storage = Mock()
        storage.get_dictionary_from_dconf_file_db.return_value = {
            'Software/BaseALT/Policies/Preferences/Machine': {'Shortcuts': repr([dict(machine)])}}
        storage.get_shortcuts.side_effect = lambda user: list(Dconf_registry.shortcuts)
        storage.get_key_value.return_value = 1
        previous = []
        with patch.object(Dconf_registry, 'shortcuts', []), \
             patch('frontend.shortcut_applier.check_enabled', return_value=True), \
             patch('frontend.shortcut_applier._filter_objects', side_effect=lambda objects, user: objects), \
             patch('gpoa_lib.storage.gpp_state.get_previous_elements', side_effect=lambda *args: previous), \
             patch('frontend.shortcut_applier.expand_windows_var', side_effect=lambda value, user: value), \
             patch('frontend.shortcut_applier.apply_shortcut') as apply:
            for refresh in range(3):
                Dconf_registry.shortcuts = []
                applier = shortcut_applier_user(storage, 'alice')
                self.assertEqual(len(Dconf_registry.shortcuts), 1)
                parent = Dconf_registry.shortcuts[0]
                self.assertFalse(hasattr(parent, 'applied'))
                applier.run(True)
                merge_applied_markers(json.loads(json.dumps(applier.state_manager.applied_markers)))
                self.assertTrue(parent.applied)
                self.assertNotEqual(parent.applied, machine.applied)
                previous = [dict(parent)]
            self.assertEqual(apply.call_count, 1)
            # A second user's lifecycle is independent.
            previous = []
            Dconf_registry.shortcuts = []
            shortcut_applier_user(storage, 'bob').run(True)
            self.assertEqual(apply.call_count, 2)
