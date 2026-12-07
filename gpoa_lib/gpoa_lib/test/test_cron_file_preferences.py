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
#

"""Cron deployment changes only policy-selected files, never the host's jobs."""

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
from gpoa_lib.frontend.file_applier import file_applier
from gpoa_lib.storage.dynamic_attributes import DynamicAttributes
from gpoa_lib.storage.gpp_state import cleanup_file
from gpoa_lib.storage.storage_adapter import StorageAdapter
from gpoa_lib.util import secure_paths
from gpoa_lib.util.secure_paths_config import SecurePathPolicy


class CronPathLookupTests(unittest.TestCase):
    def test_periodic_directories_protect_only_the_root_and_direct_jobs(self):
        for interval in ('hourly', 'daily', 'weekly', 'monthly'):
            root = '/etc/cron.' + interval
            with self.subTest(root=root):
                self.assertEqual(secure_paths.get_secure_settings(root, directory=True),
                                 (0o750, ('root', 'root')))
                self.assertEqual(secure_paths.get_secure_settings(root + '/000anacron'),
                                 (0o640, ('root', 'root')))
                self.assertEqual(secure_paths.get_secure_settings('/' + root + '//000anacron'),
                                 (0o640, ('root', 'root')))
                self.assertIsNone(secure_paths.get_secure_settings(root + '-backup/job'))
                self.assertIsNone(secure_paths.get_secure_settings(root + '/nested/job'))
                self.assertIsNone(secure_paths.get_secure_settings(root + '/nested', directory=True))

    def test_cron_tables_never_receive_executable_modes(self):
        self.assertEqual(secure_paths.get_secure_settings('/etc/crontab'),
                         (0o600, ('root', 'root')))
        self.assertEqual(secure_paths.get_secure_settings('/etc/cron.d/job'),
                         (0o600, ('root', 'root')))
        self.assertEqual(secure_paths.get_secure_settings('/etc/cron.d', directory=True),
                         (0o700, ('root', 'root')))

    def test_alt_name_filters_distinguish_tables_from_periodic_scripts(self):
        for path, ignored in (
                ('/etc/cron.d/job.sh', True), ('/etc/cron.d/job', False),
                ('/etc/cron.monthly/job.sh', False), ('/etc/cron.monthly/job.disabled', False),
                ('/etc/cron.monthly/job.rpmnew', True), ('/etc/cron.monthly/job~', True),
                ('/etc/cron.monthly/.job', True)):
            with self.subTest(path=path):
                self.assertEqual(secure_paths.cron_ignores_name(path), ignored)

    def test_local_profiles_cannot_override_periodic_job_protection(self):
        for kind, path in (('file', '/etc/cron.monthly/000anacron'),
                           ('directory', '/etc/cron.daily'),
                           ('directory', '/etc/cron.daily/nested')):
            with self.subTest(path=path), self.assertRaises(ValueError):
                SecurePathPolicy.from_text(
                    f'[{kind}:{path}]\nprofile=private\nowner=root\ngroup=root\n')


class CronFilePreferenceTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.jobs = self.root / 'periodic'
        self.jobs.mkdir(mode=0o750)
        self.target = self.jobs / 'job.sh'
        self.source = self.root / 'source.sh'
        self.source.write_bytes(b'#!/bin/sh\nexit 0\n')
        self.table_root = self.root / 'tables'
        self.table_root.mkdir(mode=0o700)
        self.stack.enter_context(patch.object(
            secure_paths, 'CRON_DIRECTORIES', (str(self.jobs),), create=True))
        self.stack.enter_context(patch.object(
            secure_paths, 'CRON_TABLE_DIRECTORIES', (str(self.table_root),)))
        self.stack.enter_context(patch.dict(secure_paths.SECURE_DIRECTORIES, {
            str(self.table_root): secure_paths.SecureDirectory(0o600, 0o700, ('root', 'root')),
        }))
        self.account = SimpleNamespace(pw_uid=os.geteuid(), pw_gid=os.getegid(),
                                       pw_dir=str(self.root / 'home'))
        self.stack.enter_context(patch.object(secure_paths.pwd, 'getpwnam', return_value=self.account))
        self.stack.enter_context(patch.object(secure_paths.grp, 'getgrnam',
                                             return_value=SimpleNamespace(gr_gid=os.getegid())))
        self.check = Mock()
        self.check.get_list_markers.return_value = []
        self.check.get_list_paths.return_value = []

    def copy(self, action='U', executable=None, read_only=False, source=None,
             enabled=True, username=None):
        item = SimpleNamespace(fromPath=str(source or self.source), targetPath=str(self.target),
            action=action, executable=executable, readOnly=read_only, archive=False,
            hidden=False, suppress=False)
        return Files_cp(item, Mock(), self.check, username,
                        secure_permissions=enabled, secure_path_policy=SecurePathPolicy())

    def existing(self, mode):
        self.target.unlink(missing_ok=True)
        content = b'local contents must not be trusted or replaced by Create'
        self.target.write_bytes(content)
        self.target.chmod(mode)
        return content

    def mode(self):
        return stat.S_IMODE(self.target.stat().st_mode)

    def test_deploy_modes_for_create_update_and_replace(self):
        for action in ('C', 'U', 'R'):
            for executable, readonly, mode in (
                    ('1', False, 0o750), ('1', True, 0o550),
                    ('0', False, 0o640), ('0', True, 0o440),
                    (None, False, 0o640)):
                with self.subTest(action=action, executable=executable, readonly=readonly):
                    self.target.unlink(missing_ok=True)
                    self.copy(action, executable, readonly)
                    self.assertEqual(self.mode(), mode)
                    self.assertEqual(self.target.read_bytes(), self.source.read_bytes())

    def test_update_and_replace_preserve_trusted_execution_when_unspecified(self):
        for action in ('U', 'R'):
            for previous, expected in ((0o750, 0o750), (0o550, 0o750), (0o640, 0o640)):
                with self.subTest(action=action, previous=previous):
                    self.existing(previous)
                    self.copy(action)
                    self.assertEqual(self.mode(), expected)
                    self.assertEqual(self.target.read_bytes(), self.source.read_bytes())

    def test_explicit_false_overrides_machine_extension_markers(self):
        self.check.get_list_markers.return_value = ['.sh']
        self.check.get_list_paths.return_value = [str(self.jobs)]
        self.copy(executable='0')
        self.assertEqual(self.mode(), 0o640)

    def test_unspecified_execution_keeps_machine_marker_support(self):
        self.check.get_list_markers.return_value = ['.sh']
        self.check.get_list_paths.return_value = [str(self.jobs)]
        self.copy()
        self.assertEqual(self.mode(), 0o750)

    def test_invalid_execution_value_fails_before_deployment(self):
        with self.assertRaises(ValueError):
            self.copy(executable='perhaps')
        self.assertFalse(self.target.exists())

    def test_create_cannot_enable_existing_contents(self):
        original = self.existing(0o640)
        with self.assertRaisesRegex(ValueError, 'Replace|replace'):
            self.copy('C', executable='1')
        self.assertEqual(self.mode(), 0o640)
        self.assertEqual(self.target.read_bytes(), original)

    def test_create_preserves_stronger_permissions_and_existing_contents(self):
        original = self.existing(0o700)
        self.copy('C', executable='1')
        self.assertEqual(self.mode(), 0o700)
        self.assertEqual(self.target.read_bytes(), original)

    def test_create_refuses_locally_writable_contents_without_chmod(self):
        original = self.existing(0o766)
        with self.assertRaises(ValueError):
            self.copy('C', executable='1')
        self.assertEqual(self.mode(), 0o766)
        self.assertEqual(self.target.read_bytes(), original)

    def test_create_checks_both_file_and_parent_acls_before_changes(self):
        original = self.existing(0o750)
        for path, attribute in ((self.target, 'system.posix_acl_access'),
                                (self.jobs, 'system.posix_acl_default')):
            inode = path.stat().st_ino

            def attributes(fd):
                return [attribute] if os.fstat(fd).st_ino == inode else []

            with self.subTest(attribute=attribute), \
                    patch('gpoa_lib.util.secure_paths.os.listxattr', side_effect=attributes):
                with self.assertRaises(ValueError):
                    self.copy('C', executable='1')
            self.assertEqual(self.mode(), 0o750)
            self.assertEqual(self.target.read_bytes(), original)

    def test_unspecified_execution_cannot_be_inferred_from_unsafe_metadata(self):
        original = self.existing(0o766)
        with self.assertRaises(ValueError):
            self.copy()
        self.assertEqual(self.mode(), 0o766)
        self.assertEqual(self.target.read_bytes(), original)

    def test_create_cannot_transfer_another_owners_inode(self):
        original = self.existing(0o750)
        inode = self.target.stat().st_ino
        real_fstat = os.fstat

        def foreign_owner(fd):
            info = real_fstat(fd)
            if info.st_ino == inode and stat.S_ISREG(info.st_mode):
                values = list(info)
                values[4] = os.geteuid() + 1
                return os.stat_result(values)
            return info

        with patch('gpoa_lib.util.secure_paths_io.os.fstat', side_effect=foreign_owner), \
                patch('gpoa_lib.util.secure_paths.os.fchown') as chown:
            with self.assertRaises(ValueError):
                self.copy('C', executable='1')
        chown.assert_not_called()
        self.assertEqual(self.target.read_bytes(), original)
        self.assertEqual(self.mode(), 0o750)

    def test_explicit_replace_publishes_policy_contents_not_the_old_inode(self):
        self.existing(0o766)
        with self.target.open('r+b') as old:
            self.copy('R', executable='1')
            old.seek(0)
            old.write(b'attacker still holds the old descriptor')
            old.flush()
        self.assertEqual(self.target.read_bytes(), self.source.read_bytes())
        self.assertEqual(self.mode(), 0o750)

    def test_concurrent_create_does_not_enable_the_winner(self):
        def concurrent_creator(*args, **kwargs):
            self.existing(0o640)
            raise FileExistsError('concurrent creator won')

        with patch('gpoa_lib.util.secure_paths_io.os.link', side_effect=concurrent_creator):
            with self.assertRaises(ValueError):
                self.copy('C', executable='1')
        self.assertEqual(self.mode(), 0o640)
        self.assertNotEqual(self.target.read_bytes(), self.source.read_bytes())
        self.assertFalse(list(self.jobs.glob('.gpupdate-*')))

    def test_smb_transfer_stays_private_and_never_uses_ordinary_copy(self):
        def download(source, stream):
            self.assertEqual(stat.S_IMODE(os.fstat(stream.fileno()).st_mode), 0o600)
            self.assertFalse(self.target.exists())
            stream.write(b'#!/bin/sh\nexit 0\n')

        item = SimpleNamespace(fromPath='//server/share/job', targetPath=str(self.target),
            action='R', executable='1', readOnly=False, archive=False, hidden=False, suppress=False)
        cache = Mock()
        cache.copy_to.side_effect = download
        Files_cp(item, cache, self.check, secure_path_policy=SecurePathPolicy())
        cache.copy_to.assert_called_once()
        cache.store.assert_not_called()
        self.assertEqual(self.mode(), 0o750)

    def test_failed_transfer_preserves_contents_and_permissions(self):
        original = self.existing(0o750)
        with patch('gpoa_lib.frontend.appliers.file_cp.shutil.copyfileobj',
                   side_effect=OSError('source unavailable')):
            with self.assertRaises(OSError):
                self.copy('R', executable='1')
        self.assertEqual(self.target.read_bytes(), original)
        self.assertEqual(self.mode(), 0o750)
        self.assertFalse(list(self.jobs.glob('.gpupdate-*')))

    def test_table_files_do_not_honor_execution_requests(self):
        self.target = self.table_root / 'job'
        self.copy(executable='1')
        self.assertEqual(self.mode(), 0o600)
        self.assertEqual(stat.S_IMODE(self.table_root.stat().st_mode), 0o700)

    def test_create_cannot_activate_a_table_by_removing_invalid_permissions(self):
        self.target = self.table_root / 'job'
        for mode in (0o750, 0o666):
            with self.subTest(mode=mode):
                original = self.existing(mode)
                with self.assertRaisesRegex(ValueError, 'Replace'):
                    self.copy('C')
                self.assertEqual(self.mode(), mode)
                self.target.chmod(0o600)
                self.assertEqual(self.target.read_bytes(), original)

    def test_create_can_only_tighten_an_already_valid_cron_table(self):
        self.target = self.table_root / 'job'
        original = self.existing(0o644)
        self.copy('C')
        self.assertEqual(self.mode(), 0o600)
        self.assertEqual(self.target.read_bytes(), original)

    def test_metadata_only_protection_does_not_disable_an_executable_job(self):
        original = self.existing(0o750)
        secure_paths.apply_secure_permissions(self.target)
        self.assertEqual(self.mode(), 0o750)
        self.assertEqual(self.target.read_bytes(), original)

    def test_ini_updates_preserve_execution_without_granting_it(self):
        for mode in (0o640, 0o750):
            with self.subTest(mode=mode):
                self.target.write_text('[job]\nvalue=old\n')
                self.target.chmod(mode)
                item = DynamicAttributes(path=str(self.target), action='U', section='job',
                                         property='value', value='new')
                Ini_file(item, secure_path_policy=SecurePathPolicy())
                self.assertEqual(self.mode(), mode)
                self.assertIn(b'new', self.target.read_bytes())

    def test_folder_protects_only_the_periodic_root(self):
        original = self.existing(0o644)
        self.jobs.chmod(0o755)
        item = SimpleNamespace(path=str(self.jobs), action='U', delete_files=False,
            delete_folder=False, delete_sub_folders=False, hidden_folder=False)
        Folder(item, secure_path_policy=SecurePathPolicy()).act()
        self.assertEqual(stat.S_IMODE(self.jobs.stat().st_mode), 0o750)
        self.assertEqual(self.mode(), 0o644)
        self.assertEqual(self.target.read_bytes(), original)

    def test_user_preference_keeps_system_ownership(self):
        with patch('gpoa_lib.frontend.appliers.file_cp.get_user_info', return_value=self.account), \
                patch('gpoa_lib.frontend.appliers.file_cp.get_homedir', return_value=self.account.pw_dir), \
                patch('gpoa_lib.frontend.appliers.file_cp.shutil.chown') as chown:
            self.copy(executable='1', username='alice')
        chown.assert_not_called()
        self.assertEqual(self.mode(), 0o750)

    def test_symlinks_and_shared_inodes_are_rejected(self):
        victim = self.root / 'victim'
        victim.write_bytes(b'unrelated')
        victim.chmod(0o640)
        for shared in (False, True):
            with self.subTest(shared=shared):
                self.target.unlink(missing_ok=True)
                if shared:
                    os.link(victim, self.target)
                else:
                    self.target.symlink_to(victim)
                with self.assertRaises((ValueError, OSError)):
                    self.copy('R', executable='1')
                self.assertEqual(victim.read_bytes(), b'unrelated')
                self.assertEqual(stat.S_IMODE(victim.stat().st_mode), 0o640)

    def test_disabled_protection_retains_ordinary_file_behavior(self):
        self.copy(executable='1', enabled=False)
        self.assertEqual(self.mode(), 0o755)

    def test_delete_never_repairs_or_enables_existing_contents(self):
        self.existing(0o640)
        self.copy('D', executable='1')
        self.assertFalse(self.target.exists())

    def test_cleanup_removes_only_the_selected_job(self):
        self.existing(0o640)
        neighbor = self.jobs / 'unmanaged'
        neighbor.write_bytes(b'local')
        neighbor.chmod(0o700)
        cleanup_file(dict(targetPath=str(self.target), managed_targets=[str(self.target)]),
                     secure_path_policy=SecurePathPolicy())
        self.assertFalse(self.target.exists())
        self.assertEqual(neighbor.read_bytes(), b'local')
        self.assertEqual(stat.S_IMODE(neighbor.stat().st_mode), 0o700)

    def test_ignored_target_name_has_a_coded_diagnostic_without_renaming(self):
        self.target = self.jobs / 'job.rpmnew'
        with patch('gpoa_lib.frontend.appliers.file_cp.log') as log:
            self.copy(executable='1')
        self.assertIn(unittest.mock.call('W64', {'path': str(self.target)}), log.call_args_list)
        self.assertTrue(self.target.exists())
        self.assertFalse((self.jobs / 'job').exists())

    def handler(self, **values):
        defaults = dict(fromPath=str(self.source), targetPath=str(self.target), action='C',
            executable='1', readOnly=False, archive=False, hidden=False, suppress=False,
            disabled=False, uid='cron-fixture', policy_guid='cron-fixture',
            apply_once=False, bypass_errors=False, remove_policy=False)
        defaults.update(values)
        item = DynamicAttributes(**defaults)

        class Preferences(StorageAdapter):
            def get_files(self, username=None):
                return [item]

        state = Mock()
        state.should_skip.return_value = False
        self.stack.enter_context(patch('gpoa_lib.frontend.file_applier.GppStateManager',
                                       return_value=state))
        return file_applier(Preferences(data={}), Mock(), secure_path_policy=SecurePathPolicy()), state

    def test_disabled_item_cannot_change_existing_metadata(self):
        original = self.existing(0o640)
        handler, state = self.handler(disabled=True)
        self.assertFalse(handler.run())
        self.assertEqual(self.mode(), 0o640)
        self.assertEqual(self.target.read_bytes(), original)
        state.mark_applied.assert_not_called()

    def test_apply_once_skip_cannot_enable_existing_contents(self):
        original = self.existing(0o640)
        handler, state = self.handler(apply_once=True)
        state.should_skip.return_value = True
        items = handler.run()
        self.assertEqual(items[0].result, 'skipped')
        self.assertEqual(self.mode(), 0o640)
        self.assertEqual(self.target.read_bytes(), original)
        state.mark_applied.assert_not_called()

    def test_failed_create_does_not_consume_apply_once_or_report_success(self):
        original = self.existing(0o640)
        handler, state = self.handler(apply_once=True, bypass_errors=True)
        items = handler.run()
        self.assertEqual(items[0].result, 'failed')
        state.mark_applied.assert_not_called()
        self.assertEqual(self.mode(), 0o640)
        self.assertEqual(self.target.read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
