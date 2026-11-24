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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

from contextlib import ExitStack
import multiprocessing
import os
from pathlib import Path
import signal
import tempfile
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.frontend.file_applier import file_applier_user
from gpoa_lib.storage.dynamic_attributes import DynamicAttributes
from gpoa_lib.util.windows_vars import WindowsVarExpander
from gpoa_lib.util import secure_paths


USERNAME = 'domain-user'
HOME = '/home/domain-user'
SOURCE = r'\\files.example.test\NETLOGON\ScreenSaver\fixture.scr'
CONTENT = b'file preference fixture'
FILE_MODULE = 'gpoa_lib.frontend.appliers.file_cp.'
LOOKUPS = (secure_paths.get_secure_permission, secure_paths.get_secure_ownership,
           secure_paths.get_secure_dir_permission, secure_paths.get_secure_dir_ownership)


def _lookup_from_root(function, path):
    # Only the worker changes directory. Relative input must not become /etc/...
    # just because the caller happens to run from /.
    os.chdir('/')
    return function(path)


def _lookup_as_user(function, path):
    account = SimpleNamespace(pw_dir='//home/domain-user', pw_gid=1000)
    with patch('gpoa_lib.util.secure_paths.pwd.getpwnam', return_value=account), \
            patch('gpoa_lib.util.secure_paths.grp.getgrgid',
                  return_value=SimpleNamespace(gr_name='domain-users')):
        return function(path, USERNAME)


def _user_file_scenario(target, action='R', missing_source=False, disabled=False):
    """Exercise the real user applier, redirecting only its OS/storage edges."""
    item = DynamicAttributes(fromPath=SOURCE, targetPath=target, action=action,
                             readOnly=False, archive=False, hidden=False, suppress=False,
                             executable=False, disabled=disabled, uid='file-fixture',
                             policy_guid='policy-fixture', remove_policy=False,
                             bypass_errors=True, apply_once=False)
    storage = Mock()
    storage.get_files.return_value = [item]
    storage.get_key_value.return_value = None
    storage.filter_hklm_entries.return_value = []
    cache = Mock()
    account = SimpleNamespace(pw_dir=HOME, pw_uid=1000, pw_gid=1000)
    group = SimpleNamespace(gr_name='domain-users')
    calls = []
    log_codes = []
    original_mkstemp = tempfile.mkstemp
    original_replace = os.replace
    original_chmod = os.chmod
    original_stat = Path.stat
    original_resolve = Path.resolve
    original_is_file = Path.is_file
    original_exists = Path.exists
    original_is_dir = Path.is_dir
    logical_targets = {'/SS.scr', '//SS.scr'}

    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / 'SS.scr'

        def mapped(path):
            return output if str(path) in logical_targets else path

        def mkdir(path, *args, **kwargs):
            if str(path) not in ('/', '//'):
                raise AssertionError('Unexpected directory creation: ' + str(path))

        def mkstemp(*args, **kwargs):
            if str(kwargs.get('dir')) not in ('/', '//'):
                raise AssertionError('Unexpected staging directory')
            kwargs['dir'] = directory
            return original_mkstemp(*args, **kwargs)

        def publish(source, destination):
            if Path(source).parent != Path(directory) or str(destination) not in logical_targets:
                raise AssertionError('Unexpected file publication')
            original_replace(source, output)

        def chmod(path, mode):
            if str(path) not in logical_targets:
                raise AssertionError('Unexpected permission change: ' + str(path))
            original_chmod(output, mode)

        def store(source, destination, **kwargs):
            calls.append((source, kwargs))
            if missing_source:
                raise FileNotFoundError('fixture source is unavailable')
            if destination.parent != Path(directory):
                raise AssertionError('Copy escaped the temporary directory')
            destination.write_bytes(CONTENT)

        cache.store.side_effect = store
        with ExitStack() as stack:
            def patched(name, **kwargs):
                return stack.enter_context(patch(name, **kwargs))

            patched('gpoa_lib.frontend.file_applier.homedir_exists', return_value=True)
            patched('gpoa_lib.frontend.file_applier.log',
                    side_effect=lambda code, *args: log_codes.append(code))
            patched('gpoa_lib.storage.gpp_state.get_current_gpo_guids', return_value=set())
            patched('gpoa_lib.storage.gpp_state.get_previous_elements', return_value=[])
            patched('gpoa_lib.util.windows_vars.get_homedir', return_value=HOME)
            patched('gpoa_lib.util.windows_vars.get_machine_name', return_value='fixture-host')
            patched('gpoa_lib.util.windows_vars.xdg_get_desktop', return_value=HOME + '/Desktop')
            patched('gpoa_lib.util.windows_vars.get_kerberos_domain_info',
                    side_effect=AssertionError('Local file paths must not discover DCs'))
            patched('gpoa_lib.util.windows_vars.get_kerberos_identity',
                    side_effect=AssertionError('Local file paths must not read domain credentials'))
            patched('gpoa_lib.util.windows_vars.get_sid', return_value='fixture-sid')
            patched('gpoa_lib.util.windows_vars.tempfile.gettempdir', return_value=directory)
            patched('gpoa_lib.util.secure_paths.pwd.getpwnam', return_value=account)
            patched('gpoa_lib.util.secure_paths.grp.getgrgid', return_value=group)
            patched(FILE_MODULE + 'get_homedir', return_value=HOME)
            patched(FILE_MODULE + 'get_user_info', return_value=account)
            patched(FILE_MODULE + 'Path.mkdir', autospec=True, side_effect=mkdir)
            patched(FILE_MODULE + 'Path.stat', autospec=True,
                    side_effect=lambda path, *args, **kw: original_stat(mapped(path), *args, **kw))
            patched(FILE_MODULE + 'Path.is_file', autospec=True,
                    side_effect=lambda path, *args, **kw: original_is_file(mapped(path), *args, **kw))
            patched(FILE_MODULE + 'Path.exists', autospec=True,
                    side_effect=lambda path, *args, **kw: original_exists(mapped(path), *args, **kw))
            patched(FILE_MODULE + 'Path.is_dir', autospec=True,
                    side_effect=lambda path, *args, **kw: original_is_dir(mapped(path), *args, **kw))
            patched(FILE_MODULE + 'Path.resolve', autospec=True,
                    side_effect=lambda path, *args, **kw:
                    Path('/SS.scr') if str(path) in logical_targets else original_resolve(path, *args, **kw))
            patched(FILE_MODULE + 'tempfile.mkstemp', side_effect=mkstemp)
            patched(FILE_MODULE + 'os.replace', side_effect=publish)
            patched(FILE_MODULE + 'shutil.os.chmod', side_effect=chmod)
            patched(FILE_MODULE + 'shutil.chown', side_effect=AssertionError('Unexpected chown'))
            WindowsVarExpander._build_map.cache_clear()
            try:
                result = file_applier_user(storage, cache, USERNAME).admin_context_apply()
            finally:
                WindowsVarExpander._build_map.cache_clear()

        return {'status': result.status, 'failed': result.failed_count, 'calls': calls,
                'logs': log_codes, 'content': output.read_bytes() if output.exists() else None,
                'mode': output.stat().st_mode & 0o777 if output.exists() else None}


def _worker(sender, function, args):
    # Do not inherit application signal handlers (including credential cleanup)
    # when the parent stops this test-owned worker after a timeout.
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    try:
        sender.send(('result', function(*args)))
    except BaseException:
        sender.send(('error', traceback.format_exc()))
    finally:
        sender.close()


class SecurePathRootRegressionTests(unittest.TestCase):
    def bounded(self, function, *args):
        # A regression must fail rather than leave the test runner spinning.
        context = multiprocessing.get_context('fork')
        receiver, sender = context.Pipe(duplex=False)
        process = context.Process(target=_worker, args=(sender, function, args))
        process.start()
        sender.close()
        try:
            process.join(timeout=3)
            self.assertFalse(process.is_alive(), '{}{} did not terminate'.format(function.__name__, args))
            self.assertEqual(process.exitcode, 0)
            self.assertTrue(receiver.poll(), 'Worker returned no result')
            kind, value = receiver.recv()
            self.assertEqual(kind, 'result', value)
            return value
        finally:
            if process.is_alive():
                process.terminate()
                process.join(timeout=3)
                if process.is_alive():
                    process.kill()
                    process.join()
            receiver.close()
            process.close()

    def test_user_replace_with_windows_root_finishes_after_d169(self):
        result = self.bounded(_user_file_scenario, r'%windir%\SS.scr')
        self.assertIn('D169', result['logs'])
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(result['failed'], 0)
        self.assertEqual(result['content'], CONTENT)
        self.assertEqual(result['mode'], 0o644)
        self.assertEqual(result['calls'], [
            ('//files.example.test/NETLOGON/ScreenSaver/fixture.scr', {'checked': True})])

    def test_double_slash_paths_keep_sensitive_permissions_and_ownership(self):
        cases = [
            (secure_paths.get_secure_permission, '//etc/sudoers', 0o440),
            (secure_paths.get_secure_ownership, '//etc/sudoers', ('root', 'root')),
            (secure_paths.get_secure_permission, '//etc/ssl/private/server.key', 0o600),
            (secure_paths.get_secure_ownership, '//etc/ssl/private/server.key', ('root', 'ssl-cert')),
            (secure_paths.get_secure_dir_permission, '//etc/ssl/private/nested', 0o710),
            (secure_paths.get_secure_dir_ownership, '//etc/ssl/private/nested', ('root', 'ssl-cert')),
        ]
        for function, path, expected in cases:
            with self.subTest(function=function.__name__, path=path):
                self.assertEqual(self.bounded(function, path), expected)

    def test_empty_roots_and_relative_paths_terminate_without_cwd_resolution(self):
        paths = (None, '', '/', '//', '///', '.', '..', 'relative/child', 'etc/ssl/private')
        for function in LOOKUPS:
            for path in paths:
                with self.subTest(function=function.__name__, path=path):
                    self.assertIsNone(self.bounded(_lookup_from_root, function, path))

    def test_redundant_local_separators_keep_exact_glob_and_parent_matches(self):
        cases = [
            (secure_paths.get_secure_permission, '///etc//sudoers', 0o440),
            (secure_paths.get_secure_ownership, '///etc//sudoers', ('root', 'root')),
            (secure_paths.get_secure_permission, '//etc//sudoers.d//fixture', 0o440),
            (secure_paths.get_secure_ownership, '//etc//sudoers.d//fixture', ('root', 'root')),
            (secure_paths.get_secure_dir_permission, '//etc//ssl//private//nested//', 0o710),
            (secure_paths.get_secure_dir_ownership, '//etc//ssl//private//nested//', ('root', 'ssl-cert')),
        ]
        for function, path, expected in cases:
            with self.subTest(function=function.__name__, path=path):
                self.assertEqual(self.bounded(function, path), expected)

    def test_double_slash_home_keeps_user_key_permissions_and_primary_group(self):
        for path in ('~/.ssh/id_rsa', '//home//domain-user/.ssh/id_rsa'):
            with self.subTest(path=path):
                self.assertEqual(self.bounded(_lookup_as_user, secure_paths.get_secure_permission, path), 0o600)
                self.assertEqual(self.bounded(_lookup_as_user, secure_paths.get_secure_ownership, path),
                                 (USERNAME, 'domain-users'))

    def test_similarly_named_directories_do_not_inherit_protected_rules(self):
        for function in LOOKUPS:
            for path in ('//etc/ssl/private-backup', '//etc/sudoers.backup'):
                with self.subTest(function=function.__name__, path=path):
                    self.assertIsNone(self.bounded(function, path))

    def test_parent_components_are_not_resolved_during_local_matching(self):
        for function in LOOKUPS:
            with self.subTest(function=function.__name__):
                self.assertIsNone(self.bounded(function, '//not-present/../etc/sudoers'))

    def test_single_slash_destination_remains_a_control_case(self):
        result = self.bounded(_user_file_scenario, '/SS.scr')
        self.assertEqual(result['status'], 'applied')
        self.assertEqual(result['content'], CONTENT)
        self.assertEqual(result['mode'], 0o644)

    def test_missing_source_finishes_with_failure_instead_of_hanging(self):
        result = self.bounded(_user_file_scenario, r'%windir%\SS.scr', 'R', True)
        self.assertIn('D169', result['logs'])
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['failed'], 1)
        self.assertIsNone(result['content'])
        self.assertEqual(len(result['calls']), 1)

    def test_disabled_preference_does_not_copy_anything(self):
        result = self.bounded(_user_file_scenario, r'%windir%\SS.scr', 'R', False, True)
        self.assertEqual(result['failed'], 0)
        self.assertIsNone(result['content'])
        self.assertEqual(result['calls'], [])
