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

"""Preference handlers enforce administrative rules on real private files."""

from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gpoa_lib.frontend.appliers.file_cp import Files_cp
from gpoa_lib.frontend.appliers.ini_file import Ini_file
from gpoa_lib.frontend.appliers.folder import Folder
from gpoa_lib.storage.dynamic_attributes import DynamicAttributes
from gpoa_lib.storage.gpp_state import cleanup_inifile
from gpoa_lib.util.secure_paths_config import SecurePathPolicy
from gpoa_lib.util.util import get_user_info


class SecureConfigurationApplicationTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.home = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.username = 'secure-fixture@example.test'
        account = SimpleNamespace(pw_name=self.username, pw_uid=os.geteuid(),
                                  pw_gid=os.getegid(), pw_dir=str(self.home))
        get_user_info.cache_clear()
        self.addCleanup(get_user_info.cache_clear)
        self.stack.enter_context(patch('pwd.getpwnam', return_value=account))
        self.stack.enter_context(patch('grp.getgrgid', side_effect=KeyError('no reverse mapping')))
        self.policy = SecurePathPolicy.from_text('''
[directory:~/.myapp/private]
profile=private
''')
        self.target = self.home / '.myapp/private/deep/token'
        self.source = self.home / 'source'
        self.source.write_bytes(b'new secret')

    def copy(self, action='U', source=None):
        item = DynamicAttributes(fromPath=str(source or self.source),
            targetPath=str(self.target), action=action, readOnly=False,
            archive=False, hidden=False, suppress=False, executable=False)
        check = SimpleNamespace(get_list_markers=lambda: [], get_list_paths=lambda: [])
        return Files_cp(item, None, check, self.username, secure_path_policy=self.policy)

    def test_file_preferences_create_and_protect_domain_owned_files_and_directories(self):
        self.copy('C')
        self.assertEqual(self.target.read_bytes(), b'new secret')
        self.assertEqual(self.target.stat().st_mode & 0o7777, 0o600)
        self.assertEqual((self.target.stat().st_uid, self.target.stat().st_gid),
                         (os.geteuid(), os.getegid()))
        self.assertEqual(self.target.parent.stat().st_mode & 0o7777, 0o700)
        self.assertEqual(self.target.parent.parent.stat().st_mode & 0o7777, 0o700)

    def test_update_rejects_symlinks_and_shared_inodes_before_overwriting_contents(self):
        self.target.parent.mkdir(parents=True)
        victim = self.home / 'unrelated'
        victim.write_bytes(b'original unrelated contents')
        for link in ('symlink', 'hardlink'):
            with self.subTest(link=link):
                victim.write_bytes(b'original unrelated contents')
                if link == 'symlink':
                    self.target.symlink_to(victim)
                else:
                    os.link(victim, self.target)
                try:
                    with self.assertRaises((ValueError, OSError)):
                        self.copy('U')
                    self.assertEqual(victim.read_bytes(), b'original unrelated contents')
                finally:
                    self.target.unlink()

    def test_create_repairs_metadata_without_replacing_existing_contents(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b'keep existing contents')
        self.target.chmod(0o644)
        self.copy('C')
        self.assertEqual(self.target.read_bytes(), b'keep existing contents')
        self.assertEqual(self.target.stat().st_mode & 0o7777, 0o600)

    def test_delete_of_an_absent_protected_tree_is_a_noop(self):
        self.copy('D')
        self.assertFalse(self.target.parent.exists())

    def test_ini_and_folder_preferences_share_the_same_rules_and_numeric_identity(self):
        folder = DynamicAttributes(path=str(self.target.parent), action='C',
            delete_files=False, delete_folder=False, delete_sub_folders=False,
            hidden_folder=False)
        Folder(folder, self.username, secure_path_policy=self.policy).act()
        ini = DynamicAttributes(path=str(self.target), action='U', section='service',
                                property='token', value='secret')
        result = Ini_file(ini, self.username, secure_path_policy=self.policy)
        self.assertTrue(result.modified)
        self.assertIn(b'token = secret', self.target.read_bytes())
        self.assertEqual(self.target.stat().st_mode & 0o7777, 0o600)
        self.assertEqual(self.target.parent.stat().st_mode & 0o7777, 0o700)
        self.target.chmod(0o644)
        repaired = Ini_file(ini, self.username, skip_if_matches=True,
                            secure_path_policy=self.policy)
        self.assertTrue(repaired.modified)
        self.assertEqual(self.target.stat().st_mode & 0o7777, 0o600)

    def test_ini_symlink_cannot_change_an_unrelated_file(self):
        self.target.parent.mkdir(parents=True)
        victim = self.home / 'victim.ini'
        victim.write_bytes(b'[service]\ntoken=original\n')
        self.target.symlink_to(victim)
        ini = DynamicAttributes(path=str(self.target), action='U', section='service',
                                property='token', value='secret')
        with self.assertRaises((ValueError, OSError)):
            Ini_file(ini, self.username, secure_path_policy=self.policy)
        self.assertEqual(victim.read_bytes(), b'[service]\ntoken=original\n')

    def test_control_file_cannot_bypass_the_computer_transaction(self):
        self.target.parent.mkdir(parents=True)
        with patch('gpoa_lib.util.secure_paths_config.CONFIG_PATH', str(self.target)):
            for operation in ('Files', 'INI'):
                with self.subTest(operation=operation):
                    self.target.write_bytes(b'[service]\ntoken=original\n')
                    with self.assertRaises(ValueError):
                        if operation == 'Files':
                            self.copy('U')
                        else:
                            item = DynamicAttributes(path=str(self.target), action='U',
                                section='service', property='token', value='secret')
                            Ini_file(item, self.username, secure_path_policy=self.policy)
                    self.assertEqual(self.target.read_bytes(), b'[service]\ntoken=original\n')

    def test_control_path_spellings_cannot_bypass_file_or_ini_guards(self):
        self.target.parent.mkdir(parents=True)
        original = b'[service]\ntoken=original\n'
        spellings = (
            str(self.target),
            '//' + str(self.target).lstrip('/'),
            '///' + str(self.target).lstrip('/'),
            str(self.target.parent) + '//./' + self.target.name,
            str(self.target.parent / '..' / self.target.parent.name / self.target.name),
        )
        check = SimpleNamespace(get_list_markers=lambda: [], get_list_paths=lambda: [])
        with patch('gpoa_lib.util.secure_paths_config.CONFIG_PATH', str(self.target)):
            for path in spellings:
                for action in ('C', 'U', 'R', 'D'):
                    for family in ('Files', 'INI'):
                        with self.subTest(path=path, action=action, family=family):
                            self.target.write_bytes(original)
                            with self.assertRaises(ValueError):
                                if family == 'Files':
                                    entry = DynamicAttributes(fromPath=str(self.source),
                                        targetPath=path, action=action, readOnly=False,
                                        archive=False, hidden=False, suppress=False, executable=False)
                                    Files_cp(entry, None, check, self.username,
                                             secure_path_policy=self.policy)
                                else:
                                    entry = DynamicAttributes(path=path, action=action,
                                        section='service', property='token', value='changed')
                                    Ini_file(entry, self.username, secure_path_policy=self.policy)
                            self.assertEqual(self.target.read_bytes(), original)

    def test_control_lock_aliases_cannot_be_written_as_ordinary_preferences(self):
        self.target.parent.mkdir(parents=True)
        lock = self.target.with_name('.' + self.target.name + '.lock')
        check = SimpleNamespace(get_list_markers=lambda: [], get_list_paths=lambda: [])
        with patch('gpoa_lib.util.secure_paths_config.CONFIG_PATH', str(self.target)):
            for prefix in ('/', '//', '///'):
                path = prefix + str(lock).lstrip('/')
                with self.subTest(path=path):
                    entry = DynamicAttributes(fromPath=str(self.source), targetPath=path,
                        action='U', readOnly=False, archive=False, hidden=False,
                        suppress=False, executable=False)
                    with self.assertRaises(ValueError):
                        Files_cp(entry, None, check, self.username, secure_path_policy=self.policy)
                    with self.assertRaises(ValueError):
                        Ini_file(DynamicAttributes(path=path, action='U', section='lock',
                            property='key', value='value'), self.username,
                            secure_path_policy=self.policy)
                    self.assertFalse(lock.exists())

    def test_ini_withdrawal_uses_protected_io_and_keeps_permissions(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b'[service]\ntoken=original\nkeep=yes\n')
        self.target.chmod(0o644)
        cleanup_inifile({'path': str(self.target), 'section': 'service', 'property': 'token'},
                        self.username, secure_path_policy=self.policy)
        self.assertNotIn(b'token', self.target.read_bytes())
        self.assertIn(b'keep', self.target.read_bytes())
        self.assertEqual(self.target.stat().st_mode & 0o7777, 0o600)

    def test_folder_replace_cannot_remove_the_administrative_control_tree(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b'control configuration')
        with patch('gpoa_lib.util.secure_paths_config.CONFIG_PATH', str(self.target)):
            for prefix in ('/', '//', '///', '////'):
                with self.subTest(prefix=prefix):
                    folder = DynamicAttributes(path=prefix + str(self.target.parent).lstrip('/'),
                        action='R', delete_files=False, delete_folder=False,
                        delete_sub_folders=False, hidden_folder=False)
                    with self.assertRaises(ValueError):
                        Folder(folder, self.username, secure_path_policy=self.policy).act()
                    self.assertEqual(self.target.read_bytes(), b'control configuration')

    def test_create_does_not_overwrite_a_concurrent_creator(self):
        target = self.target
        def acquire(uri, output):
            target.write_bytes(b'concurrent creator')
            output.write(b'policy contents')
        cache = SimpleNamespace(copy_to=acquire)
        item = DynamicAttributes(fromPath='//server/share/token', targetPath=str(target),
            action='C', readOnly=False, archive=False, hidden=False, suppress=False, executable=False)
        check = SimpleNamespace(get_list_markers=lambda: [], get_list_paths=lambda: [])
        Files_cp(item, cache, check, self.username, secure_path_policy=self.policy)
        self.assertEqual(target.read_bytes(), b'concurrent creator')
        self.assertEqual(target.stat().st_mode & 0o7777, 0o600)

    def test_failed_download_keeps_existing_content_and_removes_private_staging(self):
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b'original secret')
        self.target.chmod(0o600)
        def acquire(uri, output):
            self.assertEqual(os.fstat(output.fileno()).st_mode & 0o7777, 0o600)
            output.write(b'partial download')
            raise OSError('download failed')
        item = DynamicAttributes(fromPath='//server/share/token', targetPath=str(self.target),
            action='U', readOnly=False, archive=False, hidden=False, suppress=False, executable=False)
        check = SimpleNamespace(get_list_markers=lambda: [], get_list_paths=lambda: [])
        with self.assertRaises(OSError):
            Files_cp(item, SimpleNamespace(copy_to=acquire), check, self.username,
                     secure_path_policy=self.policy)
        self.assertEqual(self.target.read_bytes(), b'original secret')
        self.assertFalse(list(self.target.parent.glob('.gpupdate-*')))


if __name__ == '__main__':
    unittest.main()
