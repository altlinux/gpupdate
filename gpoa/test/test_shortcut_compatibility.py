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

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from frontend import shortcut_applier as shortcuts
from gpt.shortcuts import shortcut, TargetType
from gpoa_lib.storage.dconf_registry import Dconf_registry


class ShortcutCompatibilityTest(unittest.TestCase):
    def test_last_machine_shortcut_is_cleaned_when_current_preferences_are_empty(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(Dconf_registry, 'global_registry_dict', {}), \
                patch.object(Dconf_registry, '_gpt_read_flag', True), \
                patch('gpoa_lib.util.preference_paths.expand_windows_var', side_effect=lambda value, user: value):
            target = Path(directory, 'withdrawn.desktop')
            target.write_text('old managed shortcut')
            previous = {'uid': 'withdrawn', 'policy_guid': 'old', 'dest': str(target.with_suffix('')),
                        'remove_policy': True, 'action': 'C'}
            Dconf_registry.global_registry_dict['Previous/Software/BaseALT/Policies/Preferences/Machine'] = {
                'Shortcuts': [previous]}
            storage = Mock()
            storage.get_key_value.return_value = 1
            storage.get_shortcuts.return_value = []
            shortcuts.shortcut_applier(storage).apply()
            self.assertFalse(target.exists())

    def test_origin_replacement_cleanup_preserves_the_current_shortcut_and_receipt(self):
        for origin in (None, 'previous.test'):
            with self.subTest(previous_origin=origin), tempfile.TemporaryDirectory() as home, \
                    patch.object(shortcuts, 'get_homedir', return_value=home), \
                    patch.object(shortcuts, 'homedir_exists', return_value=True), \
                    patch.object(shortcuts, 'mark_shortcut_trusted'), \
                    patch.object(shortcuts, 'expand_windows_var', side_effect=lambda value, user: value), \
                    patch('gpoa_lib.util.preference_paths.expand_windows_var', side_effect=lambda value, user: value), \
                    patch.object(Dconf_registry, 'global_registry_dict', {}), \
                    patch.object(Dconf_registry, '_gpt_read_flag', True):
                obj = shortcut(str(Path(home, 'link')), '/bin/true', '', 'Current', 'R')
                obj.dest = str(Path(home, 'link'))
                obj.uid, obj.policy_guid, obj.policy_origin = 'same-item', 'same-guid', 'trusted.test'
                obj.apply_once, obj.remove_policy = True, True
                obj.set_usercontext(False)
                previous = dict(obj, applied='old-origin-stamp')
                if origin is None:
                    previous.pop('policy_origin')
                else:
                    previous['policy_origin'] = origin
                Dconf_registry.global_registry_dict['Previous/Software/BaseALT/Policies/Preferences/user'] = {
                    'Shortcuts': [previous]}
                storage = Mock()
                storage.get_key_value.side_effect = lambda path: 0 if path.endswith('/ShortcutsMerge') else 1
                storage.get_shortcuts.return_value = [obj]
                applier = shortcuts.shortcut_applier_user(storage, 'user')
                applier.admin_context_apply()
                target = Path(home, 'link.desktop')
                self.assertTrue(target.is_file(), 'withdrawal deleted the accepted origin replacement')
                content, stamp = target.read_bytes(), obj.applied
                applier.user_context_apply()
                applier.admin_context_apply()
                self.assertEqual(target.read_bytes(), content)
                self.assertEqual(obj.applied, stamp)
                storage.get_shortcuts.return_value = []
                applier.admin_context_apply()
                self.assertFalse(target.exists(), 'a withdrawn destination was not cleaned')

    def test_machine_fields_and_url_type_survive_reconstruction(self):
        values = dict(dest='%DesktopDir%/link', path='https://example.org', arguments='',
                      name='Example', action='U', type='URL', icon='browser', comment='Description',
                      uid='uid', policy_guid='policy', disabled=True, remove_policy=True,
                      apply_once=True, bypass_errors=True, applied='machine-stamp',
                      filters=[{'FilterComputer': {'name': 'client', 'negate': False, 'bool': 'AND'}}])
        obj = shortcut.from_machine_dict(values)
        for name in ('dest', 'icon', 'comment', 'uid', 'policy_guid', 'disabled',
                     'remove_policy', 'apply_once', 'bypass_errors'):
            self.assertEqual(getattr(obj, name), values[name])
        self.assertTrue(obj.is_usercontext())
        self.assertFalse(hasattr(obj, 'applied'))
        self.assertEqual(dict(obj)['filters'], values['filters'])
        entry = obj.desktop()
        self.assertEqual(entry.get('Type'), 'Link')
        self.assertEqual(entry.get('Icon'), 'browser')
        # File-system shortcuts also retain their descriptions in the output.
        obj.set_type(TargetType.FILESYSTEM)
        self.assertEqual(obj.desktop().get('Comment'), 'Description')

    def test_merge_evaluates_restored_filters(self):
        obj = shortcuts.shortcut_applier_user.__new__(shortcuts.shortcut_applier_user)
        obj.username = 'user'
        obj.storage = Mock()
        obj.storage.get_dictionary_from_dconf_file_db.return_value = {
            'Software/BaseALT/Policies/Preferences/Machine': {'Shortcuts': str([
                dict(dest='link', path='/usr/bin/true', name='link', action='C',
                     filters=[{'FilterComputer': {'name': 'other-client'}}])])}}
        with patch.object(shortcuts, '_filter_objects', return_value=[]) as filter_objects:
            self.assertEqual(obj.get_machine_shortcuts(), [])
            self.assertTrue(filter_objects.call_args.args[0][0].filters)
            self.assertEqual(filter_objects.call_args.args[1], 'user')

    def test_create_update_replace_trust_final_content_but_not_noop_create(self):
        with tempfile.TemporaryDirectory() as home, \
                patch.object(shortcuts, 'get_homedir', return_value=home), \
                patch.object(shortcuts, 'homedir_exists', return_value=True), \
                patch.object(shortcuts, 'get_user_info', return_value=SimpleNamespace(pw_uid=os.geteuid())), \
                patch.object(shortcuts, 'expand_windows_var', side_effect=lambda value, user: value.replace('%HOME%', home)), \
                patch('gpoa_lib.util.preference_paths.expand_windows_var',
                      side_effect=lambda value, user: value.replace('%HOME%', home)), \
                patch.object(shortcuts.shutil, 'which', return_value='/usr/bin/gio'), \
                patch.object(shortcuts.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='', stderr='')) as run:
            obj = shortcut('link', '/usr/bin/true', '', 'Link', 'C')
            path = Path(home, 'link.desktop')
            for action in ('C', 'U', 'R'):
                obj.action = action
                obj.comment = action
                run.reset_mock()
                shortcuts.apply_shortcut(obj, 'user')
                self.assertEqual(run.call_count, 2)
                self.assertEqual(run.call_args.args[0][-2:],
                                 ['metadata::xfce-exe-checksum', hashlib.sha256(path.read_bytes()).hexdigest()])
                self.assertTrue(path.stat().st_mode & 0o100)
            path.write_text('[Desktop Entry]\nExec=modified\n')
            obj.action = 'C'
            run.reset_mock()
            shortcuts.apply_shortcut(obj, 'user')
            run.assert_not_called()
            self.assertIn('modified', path.read_text())
            obj.action = 'D'
            shortcuts.apply_shortcut(obj, 'user')
            run.assert_not_called()
            self.assertFalse(path.exists())

    def test_metadata_failure_is_optional_and_does_not_stop_other_backend(self):
        with tempfile.TemporaryDirectory() as home, \
                patch.object(shortcuts, 'get_homedir', return_value=home), \
                patch.object(shortcuts, 'get_user_info', return_value=SimpleNamespace(pw_uid=os.geteuid())), \
                patch.object(shortcuts.shutil, 'which', return_value='gio'), \
                patch.object(shortcuts.subprocess, 'run', side_effect=OSError('no metadata service')) as run:
            path = Path(home, 'link.desktop')
            path.write_text('content')
            shortcuts.mark_shortcut_trusted(str(path), 'user')
            self.assertEqual(run.call_count, 2)
            self.assertEqual(path.read_text(), 'content')

    def test_root_pass_does_not_set_another_users_metadata(self):
        with patch.object(shortcuts, 'get_user_info', return_value=SimpleNamespace(pw_uid=os.geteuid() + 1)), \
                patch.object(shortcuts.subprocess, 'run') as run:
            shortcuts.mark_shortcut_trusted('/home/user/link.desktop', 'user')
            run.assert_not_called()
