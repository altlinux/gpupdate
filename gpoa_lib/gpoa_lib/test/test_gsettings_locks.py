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

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.frontend.gsettings_applier import gsettings_applier
from gpoa_lib.frontend.appliers.gsettings import system_gsettings
from gpoa_lib.frontend.gsettings_publication import GSettingsPublicationError, publish_gsettings


class GSettingsLocksTest(unittest.TestCase):
    def test_managed_absence_restore_is_repeatable_and_restores_locks(self):
        for initial in (None, b'', b'[org.example.Test]\nuntouched="keep"\n',
                        b'[org.example.Test]\ntext="managed"\n',
                        b'[org.example.Test]\ntext="managed"\nuntouched="keep"\n'):
            with self.subTest(initial=initial), TemporaryDirectory() as root:
                _, override, locks, profile, _, old = self.prepare_applier(root)
                if initial is None:
                    override.unlink()
                else:
                    override.write_bytes(initial)
                settings = system_gsettings(str(override))
                settings._system_gsettings__path_locks = str(locks)
                settings._system_gsettings__path_profile = str(profile)
                settings.preserve_unrelated_settings = True
                settings.preserve_unrelated_locks = True
                settings.removed_keys = {('org.example.Test', 'text')}
                settings.restored_locks = {'/fixture/text': True}
                for _ in range(2):
                    files, expected = settings.prepare()
                    publish_gsettings(override, old, locks, files, expected,
                                      preserve_legacy_override=True)
                    self.assertNotIn('text =', override.read_text())
                    if initial and b'untouched=' in initial:
                        self.assertIn('untouched = "keep"', override.read_text())
                    self.assertEqual(locks.read_bytes(), b'/fixture/text\n')

    def test_managed_merge_rejects_an_edit_after_the_override_snapshot(self):
        with TemporaryDirectory() as root:
            _, override, locks, profile, policy, old = self.prepare_applier(root)
            original = b"[org.example.Test]\ntext='before'\nremoved='managed'\n"
            edited = original.replace(b"'before'", b"'administrator edit'")
            override.write_bytes(original)
            settings = system_gsettings(str(override))
            settings._system_gsettings__path_locks = str(locks)
            settings._system_gsettings__path_profile = str(profile)
            settings.preserve_unrelated_settings = True
            settings.removed_keys = {('org.example.Test', 'removed')}
            protected = (override.with_name('gschemas.compiled'), locks, profile, policy)
            before = {path: path.read_bytes() for path in protected}
            read = Path.read_bytes
            snapshots = []

            def edit_after_read(path):
                content = read(path)
                if path == override and not snapshots:
                    snapshots.append(content)
                    override.write_bytes(edited)
                return content

            with patch.object(Path, 'read_bytes', edit_after_read):
                files, expected = settings.prepare()
                with self.assertRaises(GSettingsPublicationError):
                    publish_gsettings(override, old, locks, files, expected,
                                      preserve_legacy_override=True)
            self.assertEqual(override.read_bytes(), edited)
            self.assertEqual({path: path.read_bytes() for path in protected}, before)

    def test_managed_merge_rejects_an_edit_just_before_publication(self):
        with TemporaryDirectory() as root:
            _, override, locks, profile, _, old = self.prepare_applier(root)
            settings = system_gsettings(str(override))
            settings._system_gsettings__path_locks = str(locks)
            settings._system_gsettings__path_profile = str(profile)
            settings.preserve_unrelated_settings = True
            settings.removed_keys = {('org.example.Test', 'text')}
            files, expected = settings.prepare()
            edited = b"[org.example.Test]\ntext='administrator edit'\n"
            override.write_bytes(edited)
            with self.assertRaises(GSettingsPublicationError):
                publish_gsettings(override, old, locks, files, expected,
                                  preserve_legacy_override=True)
            self.assertEqual(override.read_bytes(), edited)

    def test_override_preserves_a_literal_percent(self):
        from gi.repository import GLib
        from gpoa_lib.frontend.appliers.gsettings import system_gsetting

        with TemporaryDirectory() as root:
            path = Path(root)
            settings = system_gsettings(str(path / 'override'))
            settings._system_gsettings__path_local_dir = str(path / 'local')
            settings._system_gsettings__path_locks = str(path / 'locks')
            settings._system_gsettings__path_profile = str(path / 'profile')
            value = GLib.Variant('s', '100%')
            settings.gsettings = [
                system_gsetting('org.example.Test', 'text', value, lock=False)]
            with patch('gpoa_lib.frontend.appliers.gsettings.GLib', GLib), \
                    patch('gpoa_lib.frontend.appliers.gsettings.Gio') as gio:
                gio.Settings.return_value.get_value.return_value = value
                gio.Settings.return_value.get_property.return_value = '/org/example/test/'
                settings.apply()
            self.assertIn("text = '100%'", (path / 'override').read_text())

    def test_lock_changes_are_independent_of_schema(self):
        with TemporaryDirectory() as root:
            path = Path(root)
            settings = system_gsettings(str(path / 'override'))
            settings._system_gsettings__path_local_dir = str(path / 'local')
            settings._system_gsettings__path_locks = str(path / 'locks')
            settings._system_gsettings__path_profile = str(path / 'profile')
            item = Mock(schema='test')
            settings.gsettings = [item]
            with patch('gpoa_lib.frontend.appliers.gsettings.Gio'):
                for lock, changed in ((False, True), (True, True), (True, False), (False, True)):
                    item.apply.side_effect = lambda s, c, locks: locks.extend(['/test/key'] if lock else [])
                    settings.apply()
                    self.assertEqual(changed, settings.locks_changed)
                    self.assertEqual('/test/key\n' if lock else '', (path / 'locks').read_text())

    @staticmethod
    def prepare_applier(root, *, override=b"[org.example.Test]\ntext = 'new'\n", lock=b'/fixture/text\n'):
        root = Path(root)
        schemas = root / 'glib-2.0/schemas'
        schemas.mkdir(parents=True)
        (schemas / 'fixture.gschema.xml').write_text(
            '<schemalist><schema id="org.example.Test" path="/fixture/">'
            '<key name="text" type="s"><default>"default"</default></key>'
            '<key name="untouched" type="s"><default>"factory"</default></key>'
            '</schema></schemalist>')
        path = schemas / 'zzz_policy.gschema.override'
        path.write_bytes(b"[org.example.Test]\ntext = 'old'\n")
        subprocess.run(['/usr/bin/glib-compile-schemas', '--strict', str(schemas)], check=True)
        locks = root / 'dconf/db/policy.d/locks/policy'
        locks.parent.mkdir(parents=True)
        locks.write_bytes(b'')
        policy = locks.parents[2] / 'policy'
        subprocess.run(['/usr/bin/dconf', 'compile', str(policy), str(locks.parents[1])], check=True)
        profile = root / 'dconf/profile/user'
        profile.parent.mkdir()
        profile.write_bytes(b'user-db:user\n')
        old = schemas / '0_policy.gschema.override'
        applier = gsettings_applier.__new__(gsettings_applier)
        applier._gsettings_applier__module_enabled = True
        applier.override_old_file = str(old)
        applier.gsettings_locks = []
        applier.gsettings_keys = []
        files = {path: override, locks: lock, profile: b'user-db:user\nsystem-db:policy\n'}
        expected = {file: file.read_bytes() for file in files}
        applier.gsettings = SimpleNamespace(override_file_path=str(path), lock_path=locks,
                                           needs_publication=lambda old: True,
                                           prepare=lambda: (files, expected))
        return applier, path, locks, profile, policy, old

    def test_standalone_lock_change_compiles_without_schema_rebuild(self):
        with TemporaryDirectory() as root:
            applier, override, locks, _, policy, _ = self.prepare_applier(
                root, override=b"[org.example.Test]\ntext = 'old'\n")
            before = policy.read_bytes()
            with patch('gpoa_lib.frontend.gsettings_publication._compile_schemas') as compile_schemas:
                applier.run()
                compile_schemas.assert_not_called()
            self.assertEqual(locks.read_bytes(), b'/fixture/text\n')
            self.assertNotEqual(policy.read_bytes(), before)
            self.assertEqual(str(override), applier.gsettings.override_file_path)

    def test_bad_schema_override_preserves_both_live_outputs_and_old_override(self):
        with TemporaryDirectory() as root:
            applier, override, locks, profile, policy, old = self.prepare_applier(
                root, override=b'[org.example.Test]\ntext = invalid\n')
            old.write_bytes(b"[org.example.Test]\ntext = 'legacy'\n")
            files = (override, override.with_name('gschemas.compiled'), locks, profile, policy, old)
            before = [file.read_bytes() for file in files]
            result = applier.apply()
            self.assertEqual(result.failed_count, 1)
            self.assertIn('compilation failed', result.items[0].detail)
            self.assertIn('schema compilation failed', result.metadata['policy_diagnostic'])
            self.assertIn('live files were not changed', result.metadata['policy_diagnostic'])
            self.assertEqual([file.read_bytes() for file in files], before)

    def test_bad_dconf_lock_compile_preserves_the_schema_override(self):
        with TemporaryDirectory() as root:
            applier, override, locks, profile, policy, old = self.prepare_applier(root)
            broken_source = locks.parents[1] / 'broken'
            broken_source.write_text('[invalid]\nsetting=invalid\n')
            files = (override, override.with_name('gschemas.compiled'), locks, profile, policy)
            before = [file.read_bytes() for file in files]
            result = applier.apply()
            self.assertEqual(result.failed_count, 1)
            self.assertIn('dconf policy compilation failed', result.items[0].detail)
            self.assertIn('lock compilation failed', result.metadata['policy_diagnostic'])
            self.assertEqual([file.read_bytes() for file in files], before)
            self.assertFalse(old.exists())

    def test_malformed_lock_is_not_silently_ignored_by_dconf(self):
        with TemporaryDirectory() as root:
            applier, override, locks, profile, policy, _ = self.prepare_applier(root, lock=b'/fixture//text\n')
            files = (override, override.with_name('gschemas.compiled'), locks, profile, policy)
            before = [file.read_bytes() for file in files]
            result = applier.apply()
            self.assertEqual(result.failed_count, 1)
            self.assertIn('Invalid Machine GSettings lock path', result.items[0].detail)
            self.assertEqual([file.read_bytes() for file in files], before)

    def test_empty_override_works_on_a_headless_installation(self):
        with TemporaryDirectory() as root:
            applier, override, _, _, _, _ = self.prepare_applier(root, override=b'', lock=b'')
            (override.parent / 'fixture.gschema.xml').unlink()
            compiled = override.with_name('gschemas.compiled')
            compiled.unlink()
            self.assertEqual(applier.apply().status, 'applied')
            self.assertEqual(override.read_bytes(), b'')
            self.assertFalse(compiled.exists())

    def test_publish_updates_both_binaries_and_retires_the_legacy_override(self):
        from gi.repository import Gio

        with TemporaryDirectory() as root:
            applier, override, locks, profile, policy, old = self.prepare_applier(root)
            old.write_bytes(b"[org.example.Test]\ntext = 'legacy'\n")
            before = policy.read_bytes()
            self.assertEqual(applier.apply().status, 'applied')
            self.assertFalse(old.exists())
            self.assertEqual(locks.read_bytes(), b'/fixture/text\n')
            self.assertNotEqual(policy.read_bytes(), before)
            schemas = Gio.SettingsSchemaSource.new_from_directory(str(override.parent), None, False)
            schema = schemas.lookup('org.example.Test', False)
            self.assertEqual(schema.get_key('text').get_default_value().unpack(), 'new')

    def test_failed_binary_publication_restores_all_prior_files(self):
        import os

        with TemporaryDirectory() as root:
            applier, override, locks, profile, policy, old = self.prepare_applier(root)
            old.write_bytes(b"[org.example.Test]\ntext = 'legacy'\n")
            compiled = override.with_name('gschemas.compiled')
            files = (override, compiled, locks, profile, policy, old)
            before = [file.read_bytes() for file in files]
            replace = os.replace

            def failed(source, target):
                if target == compiled:
                    raise OSError('injected schema publication failure')
                return replace(source, target)

            with patch('gpoa_lib.util.atomic_files.os.replace', side_effect=failed):
                self.assertEqual(applier.apply().failed_count, 1)
            self.assertEqual([file.read_bytes() for file in files], before)
