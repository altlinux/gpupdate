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

"""Built-in directory protection reaches descendants without a disk walk."""

from contextlib import ExitStack
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.frontend.appliers.file_cp import Files_cp
from gpoa_lib.frontend.appliers.folder import Folder
from gpoa_lib.frontend.appliers.ini_file import Ini_file
from gpoa_lib.storage.dynamic_attributes import DynamicAttributes
from gpoa_lib.util import secure_paths


class SecureDirectoryLookupTests(unittest.TestCase):
    def test_private_files_inherit_independently_of_extension_and_depth(self):
        for root, owner in (
                ('/etc/ssl/private', ('root', 'ssl-cert')),
                ('/etc/pki/tls/private', ('root', 'root')),
                ('/etc/pki/CA/private', ('root', 'root'))):
            for suffix in ('secret', 'server.pem', 'nested/deep/credentials'):
                path = root + '/' + suffix
                with self.subTest(path=path):
                    self.assertEqual(
                        secure_paths.get_secure_permission(path), 0o600
                    )
                    self.assertEqual(
                        secure_paths.get_secure_ownership(path), owner
                    )

    def test_directories_never_receive_file_modes(self):
        for path, mode in (
                ('/etc/ssl/private/nested.key', 0o710),
                ('/etc/pki/tls/private/nested.key/deep', 0o710),
                ('/etc/sudoers.d/nested', 0o755),
                ('/etc/cron.d/nested', 0o755),
                ('/var/spool/cron/crontabs/nested', 0o700)):
            with self.subTest(path=path):
                self.assertEqual(
                    secure_paths.get_secure_dir_permission(path), mode
                )

    def test_individual_file_rules_do_not_protect_their_parents(self):
        for path in ('/etc/ssh', '/etc', '/etc/openvpn', '/etc/grafana',
                     '/etc/sssd', '/etc/sudoers/child'):
            with self.subTest(path=path):
                self.assertIsNone(secure_paths.get_secure_dir_permission(path))
                self.assertIsNone(secure_paths.get_secure_dir_ownership(path))

    def test_sibling_names_and_parent_components_do_not_inherit(self):
        for path in ('/etc/ssl/private-backup/secret',
                     '/etc/ssl/private/../public.pem',
                     '/etc/sssd/conf.d-backup/custom.conf',
                     '/etc/sudoers.d/../hosts', 'etc/ssl/private/secret'):
            for lookup in (secure_paths.get_secure_permission,
                           secure_paths.get_secure_ownership,
                           secure_paths.get_secure_dir_permission,
                           secure_paths.get_secure_dir_ownership):
                with self.subTest(path=path, lookup=lookup.__name__):
                    self.assertIsNone(lookup(path))

    def test_redundant_separators_preserve_inheritance(self):
        self.assertEqual(secure_paths.get_secure_permission(
            '//etc//ssl/private//nested//secret.pem'), 0o600)
        self.assertEqual(secure_paths.get_secure_dir_permission(
            '///etc//ssl/private//nested.key//'), 0o710)

    def test_exact_and_glob_file_rules_precede_nearest_directory_rule(self):
        with patch.dict(secure_paths.SECURE_DIRECTORIES, {
                '/etc/ssl/private/nested': secure_paths.SecureDirectory(
                    0o640, 0o750, ('root', 'service'))}), \
                patch.dict(secure_paths.EXACT_PATHS, {
                    '/etc/ssl/private/nested/token': 0o400}), \
                patch.dict(secure_paths.SECURE_OWNERSHIP, {
                    '/etc/ssl/private/nested/token': ('root', 'tokens')}):
            self.assertEqual(secure_paths.get_secure_settings(
                '/etc/ssl/private/nested/token'), (0o400, ('root', 'tokens')))
            self.assertEqual(
                secure_paths.get_secure_settings(
                    '/etc/ssl/private/nested/server.key'
                ),
                (0o600, ('root', 'ssl-cert')),
            )
            self.assertEqual(
                secure_paths.get_secure_settings(
                    '/etc/ssl/private/nested/deep/server.pem'
                ),
                (0o640, ('root', 'service')),
            )
            self.assertEqual(secure_paths.get_secure_settings(
                '/etc/ssl/private/nested/deep.key', directory=True),
                (0o750, ('root', 'service')))

    @patch('gpoa_lib.util.secure_paths.os.stat', side_effect=FileNotFoundError)
    def test_sssd_root_profile_protects_snippets_and_nested_paths(
        self, unused_stat
    ):
        for path in ('/etc/sssd/conf.d/custom.conf',
                     '/etc/sssd/conf.d/nested/secret'):
            with self.subTest(path=path):
                self.assertEqual(
                    secure_paths.get_secure_permission(path), 0o600
                )
                self.assertEqual(
                    secure_paths.get_secure_ownership(path), ('root', 'root')
                )
        self.assertEqual(
            secure_paths.get_secure_dir_permission('/etc/sssd/conf.d'), 0o700
        )

    @patch('gpoa_lib.util.secure_paths.grp.getgrnam',
           return_value=SimpleNamespace(gr_gid=454))
    def test_sssd_alt_profile_is_kept_for_main_config_and_snippets(
        self, unused_group
    ):
        info = os.stat_result(
            (stat.S_IFREG | 0o640, 0, 0, 1, 0, 454, 0, 0, 0, 0)
        )
        with patch('gpoa_lib.util.secure_paths.os.stat', return_value=info):
            for path in ('/etc/sssd/sssd.conf', '/etc/sssd/conf.d/custom.conf',
                         '/etc/sssd/conf.d/nested/secret'):
                with self.subTest(path=path):
                    self.assertEqual(
                        secure_paths.get_secure_permission(path), 0o640
                    )
                    self.assertEqual(
                        secure_paths.get_secure_ownership(path),
                        ('root', '_sssd'),
                    )
            self.assertEqual(
                secure_paths.get_secure_dir_permission('/etc/sssd/conf.d'),
                0o750,
            )
            self.assertEqual(secure_paths.get_secure_dir_ownership(
                '/etc/sssd/conf.d/nested'), ('root', '_sssd'))

    @patch('gpoa_lib.util.secure_paths.grp.getgrnam',
           return_value=SimpleNamespace(gr_gid=454))
    def test_sssd_does_not_copy_arbitrary_main_config_metadata(
        self, unused_group
    ):
        for mode, uid, gid in ((stat.S_IFREG | 0o644, 0, 454),
                               (stat.S_IFREG | 0o640, 500, 454),
                               (stat.S_IFREG | 0o640, 0, 999),
                               (stat.S_IFLNK | 0o640, 0, 454)):
            with self.subTest(mode=mode, uid=uid, gid=gid), patch(
                'gpoa_lib.util.secure_paths.os.stat',
                return_value=os.stat_result(
                    (mode, 0, 0, 1, uid, gid, 0, 0, 0, 0)
                ),
            ):
                self.assertEqual(secure_paths.get_secure_permission(
                    '/etc/sssd/conf.d/custom.conf'), 0o600)
                self.assertEqual(secure_paths.get_secure_ownership(
                    '/etc/sssd/conf.d/custom.conf'), ('root', 'root'))


class SecureDirectoryApplierTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(
            self.stack.enter_context(tempfile.TemporaryDirectory())
        )
        self.protected = self.root / 'private'
        self.protected.mkdir()
        self.target = self.protected / 'nested' / 'snippet.pem'
        self.source = self.root / 'source'
        self.source.write_text('[domain/example]\nkey = value\n')
        # Redirect the actual built-in rule lookup, not the applier methods.
        # All content and chmod operations stay in the test-owned directory.
        self.stack.enter_context(patch.dict(secure_paths.SECURE_DIRECTORIES, {
            str(self.protected): secure_paths.SecureDirectory(
                0o600, 0o700, ('root', 'root')),
        }))
        self.stack.enter_context(patch(
            'gpoa_lib.util.secure_paths.pwd.getpwnam',
            return_value=SimpleNamespace(pw_uid=os.geteuid()),
        ))
        self.stack.enter_context(patch(
            'gpoa_lib.util.secure_paths.grp.getgrnam',
            return_value=SimpleNamespace(gr_gid=os.getegid()),
        ))
        self.check = Mock()
        self.check.get_list_markers.return_value = []

    def copy(self, action='C', enabled=True):
        item = SimpleNamespace(
            fromPath=str(self.source),
            targetPath=str(self.target),
            action=action,
            readOnly=False,
            archive=False,
            hidden=False,
            suppress=False,
            executable=False,
        )
        return Files_cp(item, Mock(), self.check, secure_permissions=enabled)

    def ini(self, action='U', **kwargs):
        item = DynamicAttributes(path=str(self.target), action=action,
            section='domain/example', property='key', value='value')
        return Ini_file(item, **kwargs)

    def test_file_create_update_and_replace_use_inherited_modes(self):
        for action in ('C', 'U', 'R'):
            with self.subTest(action=action):
                self.target.unlink(missing_ok=True)
                self.copy(action)
                self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
                self.assertEqual(
                    self.target.parent.stat().st_mode & 0o777, 0o700
                )

    def test_create_repairs_existing_protected_file_without_replacing_content(
        self
    ):
        self.target.parent.mkdir()
        self.target.write_text('existing local content')
        self.target.chmod(0o644)
        self.copy('C')
        self.assertEqual(self.target.read_text(), 'existing local content')
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)

    def test_disabled_protection_keeps_standard_file_behavior(self):
        self.copy(enabled=False)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o644)

    def test_ini_creation_and_matching_value_both_enforce_protection(self):
        self.target.parent.mkdir()
        ini = self.ini()
        self.assertTrue(ini.modified)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        content = self.target.read_bytes()
        self.target.chmod(0o644)
        ini = self.ini(skip_if_matches=True)
        self.assertTrue(ini.modified)
        self.assertEqual(self.target.read_bytes(), content)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        ini = self.ini(skip_if_matches=True)
        self.assertFalse(ini.modified)

    def test_ini_protection_can_be_disabled(self):
        self.target.parent.mkdir()
        self.target.write_bytes(self.source.read_bytes())
        self.target.chmod(0o644)
        self.ini(secure_permissions=False)
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o644)

    def test_unrelated_files_and_parent_directories_are_not_walked(self):
        unrelated = self.protected / 'unrelated'
        unrelated.write_text('local')
        unrelated.chmod(0o644)
        self.root.chmod(0o750)
        self.copy()
        self.assertEqual(unrelated.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o750)

    def test_new_intermediate_directories_are_protected_too(self):
        self.target = self.protected / 'first' / 'second' / 'third' / 'secret'
        self.copy()
        for parent in self.target.parents:
            if parent == self.protected:
                break
            self.assertEqual(parent.stat().st_mode & 0o777, 0o700)

    def test_folder_preference_uses_directory_mode_not_file_mode(self):
        item = SimpleNamespace(
            path=str(self.target),
            action='C',
            delete_files=False,
            delete_folder=False,
            delete_sub_folders=False,
            hidden_folder=False,
        )
        Folder(item).act()
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.target.parent.stat().st_mode & 0o777, 0o700)

    def test_existing_folder_is_not_changed_when_protection_is_disabled(self):
        self.target.mkdir(parents=True)
        self.target.chmod(0o750)
        item = SimpleNamespace(
            path=str(self.target),
            action='C',
            delete_files=False,
            delete_folder=False,
            delete_sub_folders=False,
            hidden_folder=False,
        )
        Folder(item, secure_permissions=False).act()
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o750)

    def test_file_rule_is_snapshotted_before_content_replacement(self):
        # sssd.conf's installed group can be lost when an SMB copy or Replace
        # publishes a new inode. The pre-copy choice must survive that change.
        self.target.parent.mkdir()
        original_lookup = secure_paths.get_secure_settings

        def lookup(path, username=None):
            if Path(path) == self.target:
                mode = 0o640 if self.target.read_text() == 'old' else 0o600
                return mode, ('root', 'root')
            return original_lookup(path, username)

        for action in ('U', 'R'):
            with self.subTest(action=action):
                self.target.write_text('old')
                with patch(
                    'gpoa_lib.frontend.appliers.file_cp.get_secure_settings',
                    side_effect=lookup,
                ):
                    self.copy(action)
                self.assertEqual(self.target.stat().st_mode & 0o777, 0o640)
                self.assertEqual(
                    self.target.read_bytes(), self.source.read_bytes()
                )

    def test_inherited_ownership_is_applied_with_the_file_mode(self):
        self.copy()
        self.target.chmod(0o644)
        uid, gid = os.geteuid() + 1, os.getegid() + 1
        opened = []

        def chown_descriptor(fd, owner, group):
            info = os.fstat(fd)
            opened.append((info.st_dev, info.st_ino, owner, group))

        with patch('gpoa_lib.util.secure_paths.pwd.getpwnam',
                   return_value=SimpleNamespace(pw_uid=uid)), \
                patch('gpoa_lib.util.secure_paths.grp.getgrnam',
                      return_value=SimpleNamespace(gr_gid=gid)), \
                patch('os.geteuid', return_value=0), \
                patch('gpoa_lib.util.secure_paths.os.fchown',
                      side_effect=chown_descriptor) as chown:
            secure_paths.apply_secure_permissions(self.target)
        chown.assert_called_once()
        info = self.target.stat()
        self.assertEqual(opened, [(info.st_dev, info.st_ino, uid, gid)])
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)

    def test_permission_errors_are_not_reported_as_success(self):
        with patch(
            'gpoa_lib.util.secure_paths.os.fchmod', side_effect=PermissionError
        ):
            with self.assertRaises(PermissionError):
                self.copy()
        self.target.parent.mkdir(exist_ok=True)
        self.target.write_bytes(self.source.read_bytes())
        self.target.chmod(0o644)
        with patch(
            'gpoa_lib.util.secure_paths.os.fchmod', side_effect=PermissionError
        ):
            with self.assertRaises(PermissionError):
                self.ini(skip_if_matches=True)


class SecurePermissionsSwitchTests(unittest.TestCase):
    def test_existing_switch_keeps_its_boolean_semantics(self):
        for value in (True, 1, -1, '1', 'true', 'YES'):
            storage = Mock()
            storage.filter_hklm_entries.return_value = [
                SimpleNamespace(data=value)
            ]
            with self.subTest(value=value):
                self.assertFalse(
                    secure_paths.is_secure_permissions_enabled(storage)
                )
        for value in (False, 0, '0', 'false', None):
            storage = Mock()
            storage.filter_hklm_entries.return_value = [
                SimpleNamespace(data=value)
            ]
            with self.subTest(value=value):
                self.assertTrue(
                    secure_paths.is_secure_permissions_enabled(storage)
                )


if __name__ == '__main__':
    unittest.main()
