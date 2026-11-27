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

"""Unavailable desktop settings are not failed Machine policy applications."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gi.repository import Gio, GLib

from gpoa_lib.frontend.appliers.gsettings import system_gsettings, user_gsettings
from gpoa_lib.frontend.gsettings_applier import gsettings_applier, gsettings_applier_user


class GSettingsApplicabilityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        schemas = self.root / 'schemas'
        schemas.mkdir()
        self.override = schemas / 'zzz_policy.gschema.override'
        self.old_override = schemas / '0_policy.gschema.override'
        self.locks = self.root / 'dconf/db/policy.d/locks/policy'
        self.profile = self.root / 'dconf/profile/user'
        self.locks.parents[2].mkdir(parents=True)
        self.applier = gsettings_applier.__new__(gsettings_applier)
        self.applier._gsettings_applier__module_enabled = True
        self.applier.override_old_file = str(self.old_override)
        self.applier.gsettings_keys = []
        self.applier.gsettings_locks = []
        self.applier.locks = {}
        self.applier.file_cache = Mock()
        self.applier.gsettings = system_gsettings(str(self.override))
        self.applier.gsettings._system_gsettings__path_locks = str(self.locks)
        self.applier.gsettings._system_gsettings__path_profile = str(self.profile)
        self.gio = self.enterContext(patch('gpoa_lib.frontend.appliers.gsettings.Gio'))
        self.enterContext(patch('gpoa_lib.frontend.appliers.gsettings.GLib', GLib))
        self.gio.SettingsSchemaSource.get_default.return_value = None

    @staticmethod
    def setting(name, value):
        return SimpleNamespace(hive_key='Software/BaseALT/Policies/gsettings/' + name, data=value)

    @staticmethod
    def lock(name, value):
        return SimpleNamespace(hive_key='Software/BaseALT/Policies/GSettingsLocks/' + name, data=value)

    def install_schema(self):
        schema = self.override.parent / 'fixture.gschema.xml'
        schema.write_text('<schemalist><schema id="org.example.Test" path="/fixture/">'
                          '<key name="text" type="s"><default>"original"</default></key>'
                          '</schema></schemalist>')
        subprocess.run(['/usr/bin/glib-compile-schemas', '--strict', str(schema.parent)], check=True)
        source = Gio.SettingsSchemaSource.new_from_directory(str(schema.parent), None, False)
        self.gio.SettingsSchemaSource.get_default.return_value = source
        self.gio.Settings.return_value.get_value.return_value = GLib.Variant('s', 'original')
        self.gio.Settings.return_value.get_property.return_value = '/fixture/'

    def assert_read_only_skip(self):
        before = {path: path.read_bytes() if path.is_file() else None
                  for path in self.root.rglob('*')}
        with patch('gpoa_lib.frontend.gsettings_publication.subprocess.run') as compile_files:
            result = self.applier.apply()
        self.assertEqual(result.failed_count, 0, result)
        self.assertEqual(result.status, 'skipped')
        self.applier.file_cache.store.assert_not_called()
        compile_files.assert_not_called()
        after = {path: path.read_bytes() if path.is_file() else None
                 for path in self.root.rglob('*')}
        self.assertEqual(after, before)
        return result

    def test_no_schema_source_is_a_read_only_skip_not_a_failure(self):
        self.applier.gsettings_keys = [self.setting('org.example.Uninstalled.text', 'value')]
        result = self.assert_read_only_skip()
        self.assertEqual(result.skipped_count, 1)

    def test_no_policy_or_history_does_not_publish_empty_files(self):
        self.assert_read_only_skip()

    def test_unavailable_wallpaper_and_lock_are_not_processed(self):
        self.gio.SettingsSchemaSource.get_default.return_value = Mock(lookup=lambda *args: None)
        self.applier.gsettings_keys = [self.setting('org.mate.background.picture-filename', 'smb://invalid/image')]
        self.applier.gsettings_locks = [self.lock('org.mate.background.picture-filename', 'not-an-integer')]
        result = self.assert_read_only_skip()
        self.assertEqual(result.skipped_count, 1)

    def test_mixed_policy_applies_installed_keys_and_skips_unavailable_ones(self):
        self.install_schema()
        self.applier.gsettings_keys = [self.setting('org.example.Test.text', 'managed'),
                                      self.setting('org.example.Test.missing', object()),
                                      self.setting('org.mate.background.picture-filename', 'smb://invalid/image')]
        self.applier.gsettings_locks = [self.lock('org.example.Test.text', 1),
                                       self.lock('org.example.Test.missing', 'invalid'),
                                       self.lock('org.mate.background.picture-filename', 'invalid')]
        result = self.applier.apply()
        self.assertEqual(result.status, 'applied', result)
        self.assertEqual(result.failed_count, 0)
        self.assertEqual(result.skipped_count, 2)
        self.applier.file_cache.store.assert_not_called()
        self.assertEqual(self.locks.read_text(), '/fixture/text\n')
        self.assertIn("text = 'managed'", self.override.read_text())
        self.assertNotIn('missing', self.override.read_text())
        self.assertNotIn('org.mate', self.override.read_text())

    def test_removal_clears_managed_override_and_locks_but_keeps_unrelated_lock(self):
        self.install_schema()
        self.applier.gsettings_keys = [self.setting('org.example.Test.text', 'managed')]
        self.applier.gsettings_locks = [self.lock('org.example.Test.text', 1)]
        self.assertEqual(self.applier.apply().status, 'applied')
        self.locks.write_text('/fixture/text\n/admin/flag\n')
        self.applier.gsettings_keys = self.applier.gsettings_locks = []
        self.applier.gsettings.gsettings = []
        self.applier.gsettings.preserve_unrelated_locks = True
        self.applier.gsettings.historical_paths = ['/fixture/text']
        self.assertEqual(self.applier.apply().status, 'applied')
        self.assertEqual(self.locks.read_text(), '/admin/flag\n')
        self.assertEqual(self.override.read_bytes(), b'')
        source = Gio.SettingsSchemaSource.new_from_directory(str(self.override.parent), None, False)
        self.assertEqual(source.lookup('org.example.Test', False).get_key('text').get_default_value().unpack(),
                         'original')

    def test_unrelated_locks_alone_are_not_a_managed_cleanup(self):
        self.locks.parent.mkdir(parents=True)
        self.locks.write_text('/admin/flag\n')
        self.applier.gsettings.preserve_unrelated_locks = True
        self.applier.gsettings.historical_paths = ['/fixture/text']
        self.assert_read_only_skip()

    def test_missing_schema_in_a_previous_override_does_not_erase_live_state(self):
        for override in (self.override, self.old_override):
            with self.subTest(filename=override.name):
                override.write_text('[org.example.Uninstalled]\ntext="previous"\n')
                before = override.read_bytes()
                with patch('gpoa_lib.frontend.gsettings_publication.subprocess.run') as compile_files:
                    result = self.applier.apply()
                self.assertEqual(result.failed_count, 1)
                self.assertIn('schema/key is unavailable', result.items[-1].detail)
                compile_files.assert_not_called()
                self.assertEqual(override.read_bytes(), before)
                override.unlink()

    def test_user_append_also_skips_an_absent_schema_source(self):
        settings = user_gsettings()
        settings.append('org.example.Uninstalled', 'text', 'value')
        self.assertEqual(settings.gsettings, [])

    def test_user_administrative_pass_does_not_fetch_unavailable_wallpaper(self):
        applier = gsettings_applier_user.__new__(gsettings_applier_user)
        applier.storage = Mock()
        applier.storage.get_hkcu_entry.return_value = SimpleNamespace(data='smb://invalid/image')
        applier.file_cache = Mock()
        applier.admin_context_apply()
        applier.file_cache.store.assert_not_called()

    def test_schema_lookup_errors_are_not_reported_as_absent_keys(self):
        self.applier.gsettings_keys = [self.setting('org.example.Test.text', 'value')]
        self.gio.SettingsSchemaSource.get_default.side_effect = OSError('lookup failed')
        result = self.applier.apply()
        self.assertEqual(result.failed_count, 1)
        self.assertIn('lookup failed', result.items[-1].detail)
        self.assertFalse(self.override.exists())

    def test_invalid_lock_for_an_installed_key_still_fails(self):
        self.install_schema()
        self.applier.gsettings_keys = [self.setting('org.example.Test.text', 'value')]
        self.applier.gsettings_locks = [self.lock('org.example.Test.text', 'invalid')]
        result = self.applier.apply()
        self.assertEqual(result.failed_count, 1)
        self.assertFalse(self.override.exists())
        self.assertFalse(self.locks.exists())

    def test_saved_original_values_are_not_mistaken_for_an_empty_assignment(self):
        self.install_schema()
        self.applier.gsettings_keys = [self.setting('org.example.Test.text', 'managed')]
        self.assertEqual(self.applier.apply().status, 'applied')
        saved = self.setting('org.example.Test.text', 'saved-original')
        saved.original_value = True
        saved.native_variant = GLib.Variant('s', 'saved-original')
        self.applier.gsettings_keys = [saved]
        self.applier.gsettings.gsettings = []
        self.assertEqual(self.applier.apply().status, 'applied')
        source = Gio.SettingsSchemaSource.new_from_directory(str(self.override.parent), None, False)
        self.assertEqual(source.lookup('org.example.Test', False).get_key('text').get_default_value().unpack(),
                         'saved-original')
