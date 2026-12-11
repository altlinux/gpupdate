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

"""Native profile reads feed appliers without changing the managed GPO data."""

import os
import shutil
import textwrap
import unittest

from gpoa_lib.test import test_storage_writer_native as native


SETUP = '''
from pathlib import Path
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.registry_profile import RegistryProfileView
branch = 'Software/BaseALT/Policies/Control'
StorageWriter('policy').write({branch: {'shared': 'policy', 'count': 2}}).compile()
StorageWriter('local').write({branch: {'shared': 'local', 'fallback': 'local'}}).compile()
Path('/etc/dconf/profile/system').write_text('system-db:policy\\nsystem-db:local\\n')
Dconf_registry.global_registry_dict = StorageAdapter.from_dconf_path('/etc/dconf/db/policy').get_dict()
Dconf_registry._gpt_read_flag = True
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required for native profile tests')
class RegistryProfileTests(unittest.TestCase):
    def run_program(self, program):
        native.StorageWriterNativeTests.run_program(self, SETUP + textwrap.dedent(program))

    def test_applier_receives_effective_profile_values_without_changing_gpo_data(self):
        self.run_program('''
            from gpoa_lib.frontend.control_applier import control_applier
            before = Dconf_registry.get_storage().copy()
            view = RegistryProfileView(Dconf_registry)
            applier = control_applier(view)
            actual = {entry.valuename: entry.data for entry in applier.control_settings}
            assert actual == {'shared': 'policy', 'count': 2, 'fallback': 'local'}, actual
            assert type(view.get_key_value(branch + '/count')) is int
            assert Dconf_registry.get_storage() == before
            assert StorageAdapter.from_dconf_path('/etc/dconf/db/policy').get_dict() == before
        ''')

    def test_locale_suffixed_registry_names_do_not_depend_on_the_reader_locale(self):
        self.run_program('''
            import os
            os.environ.update(LANG='C.UTF-8', LC_ALL='C.UTF-8', LANGUAGE='C')
            branch = 'Software/BaseALT/Policies/KDE/kdeglobals/General'
            values = {'Name': 'base', 'Name[ru]': 'policy-ru', 'Name[de]': 'policy-de'}
            from gpoa_lib.storage.policy_publication import publish_policy
            publish_policy(Path('/etc/dconf/db/policy.d/policy.ini'), {branch: values})
            view = RegistryProfileView(Dconf_registry)
            for name, value in values.items():
                assert view.get_key_value(branch + '/' + name) == value, (name, view.get_storage())
        ''')

    def test_scalar_lookup_does_not_copy_unrelated_managed_values(self):
        self.run_program('''
            class CountedList(list):
                copies = 0
                def __deepcopy__(self, memo):
                    type(self).copies += 1
                    return list(self)

            unrelated = CountedList(range(3000))
            Dconf_registry.global_registry_dict['Previous/Software/Unrelated'] = {
                'Items': unrelated,
            }
            view = RegistryProfileView(Dconf_registry)
            CountedList.copies = 0
            assert view.get_key_value(branch + '/count') == 2
            assert CountedList.copies == 0, CountedList.copies
        ''')

    def test_enable_check_does_not_copy_unrelated_managed_values(self):
        self.run_program('''
            class CountedList(list):
                copies = 0
                def __deepcopy__(self, memo):
                    type(self).copies += 1
                    return list(self)

            Dconf_registry.global_registry_dict['Previous/Software/Unrelated'] = {
                'Items': CountedList(range(3000)),
            }
            view = RegistryProfileView(Dconf_registry)
            CountedList.copies = 0
            assert view.check_enable_key(branch + '/count') is True
            assert CountedList.copies == 0, CountedList.copies
        ''')

    def test_scalar_lookup_has_bounded_temporary_memory_for_a_large_profile(self):
        self.run_program('''
            import tracemalloc
            StorageWriter('local').write({branch: {
                f'unrelated{index}': index for index in range(3000)
            }}).compile()
            view = RegistryProfileView(Dconf_registry)
            assert view.get_key_value(branch + '/count') == 2
            tracemalloc.start()
            try:
                assert view.get_entry(branch + '/count').data == 2
                assert view.get_key_value(branch + '/missing') is None
                assert view.check_enable_key(branch + '/count') is True
                current, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            assert peak < 64 * 1024, peak
        ''')

    def test_scalar_results_match_full_snapshot_and_detach_native_containers(self):
        self.run_program('''
            typed = Path('/etc/dconf/db/local.d/lookup-types')
            typed.write_text('[' + branch + ']\\n'
                "enabled=true\\nnames=['one', 'два']\\n"
                "options={'count': <uint32 7>, 'disabled': <false>, "
                "'nested': <{'leaf': <9>}>}\\nempty=@a{sv} {}\\n")
            StorageWriter('local').compile()
            view = RegistryProfileView(Dconf_registry, contextual=True)
            reference = StorageAdapter(data=view.get_storage())
            for path in (
                    branch + '/count', '/' + branch + '/count',
                    branch.replace('/', chr(92)) + chr(92) + 'count',
                    branch + '/missing', branch + '/enabled', branch + '/names',
                    branch + '/names/', branch + '/options', branch + '/empty',
                    branch + '/options/count', branch + '/options/nested/leaf',
                    branch + '/options/nested'):
                assert view.get_key_value(path) == reference.get_key_value(path), path
                actual = view.get_entry(path)
                expected = reference.get_entry(path)
                if expected is None:
                    assert actual is None, path
                else:
                    assert (actual.keyname, actual.valuename, actual.type, actual.data) == (
                        expected.keyname, expected.valuename, expected.type, expected.data), path
            entry = view.get_entry(branch + '/options')
            assert entry.native_variant.get_type_string() == 'a{sv}'
            entry.data['nested']['leaf'] = 99
            names = view.get_key_value(branch + '/names')
            names.append('changed')
            assert view.get_key_value(branch + '/options/nested/leaf') == 9
            assert view.get_key_value(branch + '/names') == ['one', 'два']
            assert view.check_enable_key(branch + '/enabled') is True
        ''')

    def test_registry_snapshot_keeps_managed_history_live_and_explicit_inputs_detached(self):
        self.run_program('''
            preferences = 'Software/BaseALT/Policies/Preferences/Machine'
            previous = 'Previous/' + branch
            diagnostics = 'GPUpdate/Diagnostics/Test'
            Dconf_registry.global_registry_dict.update({
                preferences: {'Files': 'before'}, previous: {'count': 1},
                diagnostics: {'Hidden': 1},
            })
            view = RegistryProfileView(Dconf_registry)
            assert view.get_key_value(preferences + '/Files') == 'before'
            Dconf_registry.global_registry_dict[preferences]['Files'] = 'after'
            Dconf_registry.global_registry_dict[previous]['count'] = 3
            Dconf_registry.global_registry_dict[branch]['count'] = 99
            assert view.get_key_value(preferences + '/Files') == 'after'
            assert view.get_key_value(previous + '/count') == 3
            assert view.get_key_value(branch + '/count') == 2
            assert view.get_key_value(diagnostics + '/Hidden') is None
            supplied = {branch: {'count': 7, 'names': ['supplied']}}
            assert view.get_entry(branch + '/count', supplied, preg=False) == 7
            entry = view.get_entry(branch + '/names', supplied)
            entry.data.append('changed')
            assert supplied[branch]['names'] == ['supplied']
            assert view.get_entry(branch + '/count', {}, preg=False) is None
        ''')

    def test_dconf_locks_and_repeated_layers_are_resolved_before_snapshotting(self):
        self.run_program('''
            StorageWriter('local').write({'Locks/' + branch: {'shared': 1}}).compile()
            Path('/etc/dconf/profile/system').write_text(
                'system-db:policy\\nsystem-db:local\\nsystem-db:policy\\n')
            view = RegistryProfileView(Dconf_registry)
            assert view.get_key_value(branch + '/shared') == 'local'
            StorageWriter('local').write({branch: {'shared': 'changed'},
                'Locks/' + branch: {'shared': 1}}).compile()
            assert view.get_key_value(branch + '/shared') == 'local'
            assert RegistryProfileView(Dconf_registry).get_key_value(branch + '/shared') == 'changed'
        ''')

    def test_batch_defaults_match_cli_with_locks_and_repeated_layers(self):
        self.run_program('''
            import time
            from gi.repository import GLib
            from gpoa_lib.storage.registry_profile import (
                _identity, _read_defaults, _run_dconf,
            )
            profile = Path('/etc/dconf/profile/system')
            profile.write_text(
                'user-db:user\\nsystem-db:policy\\nsystem-db:local\\n'
                'system-db:policy\\n')
            home = Path('/tmp/fixture-config')
            StorageWriter(db_path=home / 'dconf/user').write({
                branch: {'user-only': 'not a default', 'shared': 'overridden'},
            }).compile()
            (Path('/etc/dconf/db/local.d') / 'typed').write_text(
                '[' + branch + ']\\nunsigned=uint32 2\\nempty=@as []\\n'
                "nested={'choices': <['два', 'one']>}\\n"
                "escaped='first\\\\nsecond'\\n")
            locks = {'Locks/' + branch: {'shared': 1}}
            StorageWriter('local').write(locks).compile()
            env, identity = _identity(None)
            env.update(XDG_CONFIG_HOME=str(home), XDG_RUNTIME_DIR='/tmp')
            paths = ['/' + branch + '/' + key for key in (
                'shared', 'unsigned', 'empty', 'nested', 'escaped', 'user-only',
            )]
            deadline = time.monotonic() + 5
            defaults = _read_defaults(profile, paths, deadline, env, identity)
            assert len(defaults) == len(paths)
            for path, default in zip(paths, defaults):
                cli = _run_dconf(profile, ['read', '-d', path], deadline,
                                 env, identity).strip()
                if cli:
                    assert GLib.Variant.parse(None, default, None, None).equal(
                        GLib.Variant.parse(None, cli, None, None)), path
                else:
                    assert default == '', path
            assert defaults[0] == "'local'"
            assert defaults[-1] == ''
        ''')

    def test_batch_defaults_use_one_process_at_each_policy_size(self):
        self.run_program('''
            import subprocess
            import time
            from unittest.mock import patch
            from gpoa_lib.storage import registry_profile as reader
            profile = Path('/etc/dconf/profile/system')
            keys = {f'key{index}': index for index in range(3000)}
            StorageWriter('policy').write({branch: keys}).compile()
            env, identity = reader._identity(None)
            for size in (100, 1000, 3000):
                paths = ['/' + branch + '/' + key for key in list(keys)[:size]]
                deadline = time.monotonic() + 5
                spawn = patch.object(subprocess, 'Popen',
                                     wraps=subprocess.Popen)
                with spawn as p:
                    defaults = reader._read_defaults(profile, paths, deadline,
                                                     env, identity)
                assert defaults == [str(index) for index in range(size)]
                assert p.call_count == 1, p.call_count
        ''')

    def test_batch_defaults_reject_incomplete_or_invalid_responses(self):
        self.run_program('''
            import time
            from unittest.mock import patch
            from gpoa_lib.storage import registry_profile as reader
            profile = Path('/etc/dconf/profile/system')
            paths = ['/' + branch + '/shared', '/' + branch + '/count']
            env, identity = reader._identity(None)
            for output in (b'', b'1\\0', b'1\\x002', b'1\\x002\\x003\\0',
                           b'1\\0\\xff\\0'):
                script = ('import sys; sys.stdin.buffer.read(); '
                          f'sys.stdout.buffer.write({output!r})')
                deadline = time.monotonic() + 5
                with patch.object(reader, '_DEFAULT_READER', script):
                    try:
                        reader._read_defaults(profile, paths, deadline,
                                              env, identity)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError('Invalid response was accepted')
        ''')

    def test_batch_defaults_bound_request_output_and_blocked_stdin(self):
        self.run_program('''
            import time
            from unittest.mock import patch
            from gpoa_lib.storage import registry_profile as reader
            profile = Path('/etc/dconf/profile/system')
            paths = ['/' + branch + '/count'] * 3000
            env, identity = reader._identity(None)
            for script, limits, expected in (
                ('', {'_MAX_DEFAULT_REQUEST_BYTES': 128}, ValueError),
                ('import sys; sys.stdin.buffer.read(); print("x" * 1024)',
                 {'_MAX_DUMP_BYTES': 128}, ValueError),
                ('import time; time.sleep(10)', {}, TimeoutError),
            ):
                with patch.multiple(reader, _DEFAULT_READER=script, **limits):
                    started = time.monotonic()
                    seconds = 0.2 if expected is TimeoutError else 5
                    try:
                        reader._read_defaults(profile, paths, started + seconds,
                                              env, identity)
                    except expected:
                        assert time.monotonic() - started < 2
                    else:
                        raise AssertionError('Unbounded batch was accepted')
        ''')

    @unittest.skipUnless(os.geteuid() == 0, 'root-owned ALT runtime profiles require real root')
    def test_root_owned_user_profile_in_alt_sticky_runtime_directory_is_readable(self):
        self.run_program('''
            import pwd
            from types import SimpleNamespace
            from unittest.mock import patch
            account = pwd.getpwnam('nobody')
            home = Path('/tmp/target-home'); home.mkdir()
            target = SimpleNamespace(pw_uid=account.pw_uid, pw_gid=account.pw_gid,
                                     pw_name=account.pw_name, pw_dir=str(home))
            profile = Path('/run/dconf/user') / str(account.pw_uid)
            profile.parent.mkdir(parents=True)
            profile.parent.chmod(0o1777)
            profile.write_text('system-db:policy\\nsystem-db:local\\n')
            profile.chmod(0o644)
            before = profile.read_bytes()
            with patch('gpoa_lib.storage.registry_profile.pwd.getpwuid', return_value=target):
                selected = RegistryProfileView(Dconf_registry, account.pw_uid)
            assert selected.get_key_value(branch + '/shared') == 'policy'
            assert profile.read_bytes() == before
        ''')

    @unittest.skipUnless(os.geteuid() == 0, 'cross-UID runtime profile validation requires real root')
    def test_sticky_runtime_directory_does_not_trust_user_owned_files_or_symlinks(self):
        self.run_program('''
            import os, pwd
            account = pwd.getpwnam('nobody')
            profile = Path('/run/dconf/user') / str(account.pw_uid)
            profile.parent.mkdir(parents=True)
            profile.parent.chmod(0o1777)
            target = Path('/etc/dconf/profile/trusted-user')
            target.write_text('system-db:policy\\nsystem-db:local\\n')
            for linked in (False, True):
                if linked:
                    profile.symlink_to(target)
                    os.lchown(profile, account.pw_uid, account.pw_gid)
                else:
                    profile.write_bytes(target.read_bytes())
                    os.chown(profile, account.pw_uid, account.pw_gid)
                try:
                    RegistryProfileView(Dconf_registry, account.pw_uid)
                except PermissionError:
                    pass
                else:
                    raise AssertionError('User-owned runtime profile was accepted')
                profile.unlink()
        ''')

    @unittest.skipUnless(os.geteuid() == 0, 'root-owned ALT runtime profiles require real root')
    def test_runtime_profile_exception_does_not_allow_nonsticky_or_writable_ancestors(self):
        self.run_program('''
            import pwd
            account = pwd.getpwnam('nobody')
            profile = Path('/run/dconf/user') / str(account.pw_uid)
            profile.parent.mkdir(parents=True)
            profile.write_text('system-db:policy\\nsystem-db:local\\n')
            for mode, ancestor in ((0o777, 0o755), (0o1777, 0o777)):
                profile.parent.chmod(mode)
                profile.parent.parent.chmod(ancestor)
                try:
                    RegistryProfileView(Dconf_registry, account.pw_uid)
                except PermissionError:
                    pass
                else:
                    raise AssertionError('Unprotected writable runtime path was accepted')
        ''')

    def test_native_types_are_preserved_and_preferences_and_metadata_stay_managed(self):
        self.run_program('''
            import subprocess
            directory = Path('/etc/dconf/db/local.d')
            (directory / 'typed').write_text('[' + branch + ']\\n'
                "enabled=true\\nnames=['one', 'два']\\n"
                "options={'count': <uint32 7>, 'disabled': <false>}\\n")
            preferences = 'Software/BaseALT/Policies/Preferences/Machine'
            priority = 'Software/BaseALT/Policies/GpoPriority/Machine/1'
            StorageWriter('local').write({preferences: {'Files': 'not GPO objects'},
                priority: {'name': 'not managed metadata'}}).compile()
            Dconf_registry.global_registry_dict[preferences] = {'Files': 'managed objects'}
            Dconf_registry.global_registry_dict[priority] = {'name': 'managed GPO'}
            Dconf_registry.global_registry_dict['Previous/' + branch] = {'shared': 'old'}
            view = RegistryProfileView(Dconf_registry)
            assert view.get_key_value(branch + '/enabled') is True
            assert view.get_key_value(branch + '/names') == ['one', 'два']
            assert view.get_key_value(branch + '/options') == {'count': 7, 'disabled': False}
            assert view.get_storage()[preferences] == {'Files': 'managed objects'}
            assert view.get_storage()[priority] == {'name': 'managed GPO'}
            assert view.get_key_value('Previous/' + branch + '/shared') == 'old'
            assert view.get_storage({}) == {}
            detached = view.get_storage()
            detached[branch]['names'].append('changed')
            assert view.get_key_value(branch + '/names') == ['one', 'два']
        ''')

    def test_invalid_profiles_and_corrupt_layers_never_become_empty_policy(self):
        self.run_program('''
            profile = Path('/etc/dconf/profile/system')
            for content in ('', 'not-a-profile\\n', 'system-db:../policy\\n'):
                profile.write_text(content)
                try:
                    RegistryProfileView(Dconf_registry)
                except (ValueError, OSError):
                    pass
                else:
                    raise AssertionError('invalid profile was accepted')
            profile.unlink()
            try:
                RegistryProfileView(Dconf_registry)
            except OSError:
                pass
            else:
                raise AssertionError('missing profile was accepted')
            profile.write_text('system-db:policy\\nsystem-db:local\\n')
            Path('/etc/dconf/db/local').write_bytes(b'not a GVDB database')
            try:
                RegistryProfileView(Dconf_registry)
            except (ValueError, OSError):
                pass
            else:
                raise AssertionError('corrupt layer was ignored')
        ''')

    def test_profile_must_be_a_regular_file_without_blocking_on_a_fifo(self):
        self.run_program('''
            import os
            import signal
            profile = Path('/etc/dconf/profile/system')
            profile.unlink()
            os.mkfifo(profile)
            def blocked(*args):
                raise AssertionError('profile reader blocked on a FIFO')
            signal.signal(signal.SIGALRM, blocked)
            signal.alarm(2)
            try:
                RegistryProfileView(Dconf_registry)
            except (ValueError, OSError):
                pass
            else:
                raise AssertionError('FIFO profile was accepted')
            finally:
                signal.alarm(0)
        ''')

    @unittest.skipIf(os.geteuid() == 0, 'Same-user case requires a non-root account')
    def test_user_profile_uses_the_selected_accounts_home_not_inherited_xdg_paths(self):
        self.run_program('''
            import os
            import pwd
            from types import SimpleNamespace
            from unittest.mock import patch
            account = pwd.getpwuid(os.getuid())
            home = Path('/tmp/target-home')
            wrong = Path('/tmp/inherited-home')
            StorageWriter(db_path=home / '.config/dconf/user').write(
                {branch: {'user_value': 'target user'}}).compile()
            StorageWriter(db_path=wrong / 'dconf/user').write(
                {branch: {'user_value': 'wrong user'}}).compile()
            preferences = 'Software/BaseALT/Policies/Preferences/' + account.pw_name
            StorageWriter('policy', uid=account.pw_uid).write({
                branch: {'user_gpo': 'own'}, preferences: {'Files': 'managed'}}).compile()
            profile = Path('/run/dconf/user') / str(account.pw_uid)
            profile.parent.mkdir(parents=True)
            profile.write_text('user-db:user\\nsystem-db:policy' + str(account.pw_uid) +
                '\\nsystem-db:policy\\nsystem-db:local\\n')
            os.environ['HOME'] = str(wrong)
            os.environ['XDG_CONFIG_HOME'] = str(wrong)
            os.environ['XDG_CACHE_HOME'] = '/etc/gpoa-profile-cache-must-not-be-created'
            selected = SimpleNamespace(pw_uid=account.pw_uid, pw_gid=account.pw_gid,
                pw_name=account.pw_name, pw_dir=str(home))
            with patch('gpoa_lib.storage.registry_profile.pwd.getpwuid', return_value=selected):
                view = RegistryProfileView(Dconf_registry, uid=account.pw_uid)
            assert view.get_key_value(branch + '/user_value') == 'target user'
            assert view.get_key_value(branch + '/fallback') == 'local'
            received = view.get_policy_data(account.pw_uid)
            assert received[branch]['user_gpo'] == 'own'
            assert received[preferences] == {'Files': 'managed'}
            assert 'fallback' not in view.get_policy_data()[branch]
            assert os.environ['HOME'] == str(wrong)
        ''')

    @unittest.skipUnless(os.geteuid() == 0, 'Requires real root to exercise another UID')
    def test_root_rejects_user_database_overrides_but_accepts_locked_system_values(self):
        self.run_program('''
            import os
            import pwd
            import subprocess
            from types import SimpleNamespace
            from unittest.mock import patch
            account = pwd.getpwnam('nobody')
            home = Path('/tmp/target-home')
            userdb = home / '.config/dconf/user'
            StorageWriter(db_path=userdb).write({branch: {'shared': 'user override'}}).compile()
            (userdb.parent / 'user.d' / 'typed').write_text(
                '[' + branch + ']\\ncount=uint32 2\\n')
            StorageWriter(db_path=userdb).compile()
            for directory in (home, home / '.config', userdb.parent):
                directory.chmod(0o755)
                os.chown(directory, account.pw_uid, account.pw_gid)
            userdb.chmod(0o644)
            os.chown(userdb, account.pw_uid, account.pw_gid)
            profile = Path('/run/dconf/user') / str(account.pw_uid)
            profile.parent.mkdir(parents=True)
            profile.write_text('user-db:user\\nsystem-db:policy\\nsystem-db:local\\n')
            for directory in (Path('/etc/dconf/db'), profile.parent.parent, profile.parent):
                directory.chmod(0o755)
            for database in ('policy', 'local'):
                Path('/etc/dconf/db', database).chmod(0o644)
            profile.chmod(0o644)
            env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / '.config'),
                DCONF_PROFILE=str(profile))
            env.pop('XDG_RUNTIME_DIR', None)
            env.pop('DBUS_SESSION_BUS_ADDRESS', None)
            probe = subprocess.run(['/usr/bin/dconf', 'dump', '/Software/'],
                env=env, user=account.pw_uid, group=account.pw_gid,
                extra_groups=os.getgrouplist(account.pw_name, account.pw_gid),
                capture_output=True, text=True, timeout=5)
            assert probe.returncode == 0 and not probe.stderr, probe.stderr
            assert 'user override' in probe.stdout, probe.stdout
            selected = SimpleNamespace(pw_uid=account.pw_uid, pw_gid=account.pw_gid,
                pw_name=account.pw_name, pw_dir=str(home))
            with patch('gpoa_lib.storage.registry_profile.pwd.getpwuid', return_value=selected):
                try:
                    RegistryProfileView(Dconf_registry, uid=account.pw_uid)
                except PermissionError:
                    pass
                else:
                    raise AssertionError('root accepted user-controlled registry input')
                # The unpacked count is equal but the native type is different.
                StorageWriter('policy').write({'Locks/' + branch: {'shared': 1}}).compile()
                Path('/etc/dconf/db/policy').chmod(0o644)
                try:
                    RegistryProfileView(Dconf_registry, uid=account.pw_uid)
                except PermissionError:
                    pass
                else:
                    raise AssertionError('root accepted a mismatched type')
                locks = {'Locks/' + branch: {'shared': 1, 'count': 1}}
                StorageWriter('policy').write(locks).compile()
                Path('/etc/dconf/db/policy').chmod(0o644)
                view = RegistryProfileView(Dconf_registry, uid=account.pw_uid)
                assert view.get_key_value(branch + '/shared') == 'policy'
                assert view.get_key_value(branch + '/fallback') == 'local'
                Path('/etc/dconf/db/local').chmod(0o666)
                try:
                    RegistryProfileView(Dconf_registry, uid=account.pw_uid)
                except PermissionError:
                    pass
                else:
                    raise AssertionError('root accepted a writable system layer')
        ''')

    def test_blocked_reader_is_deadline_bounded_and_reaped(self):
        self.run_program('''
            import os
            import subprocess
            import sys
            import time
            from unittest.mock import patch
            original = subprocess.Popen
            children = []
            def blocked(command, **kwargs):
                child = original([sys.executable, '-B', '-c',
                    'import time; time.sleep(10)'], **kwargs)
                children.append(child.pid)
                return child
            started = time.monotonic()
            with patch('gpoa_lib.storage.registry_profile.subprocess.Popen', side_effect=blocked):
                try:
                    RegistryProfileView(Dconf_registry, timeout=0.2)
                except TimeoutError:
                    pass
                else:
                    raise AssertionError('blocked profile reader was accepted')
            assert time.monotonic() - started < 2
            assert children
            for pid in children:
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    pass
                else:
                    raise AssertionError('profile reader was not reaped')
        ''')

    def test_output_limit_stops_the_reader_without_returning_its_contents(self):
        self.run_program('''
            import subprocess
            import sys
            from unittest.mock import patch
            original = subprocess.Popen
            def flood(command, **kwargs):
                return original([sys.executable, '-B', '-c',
                    "import os,time; os.write(1,b'private-sentinel'*10000); time.sleep(10)"], **kwargs)
            with patch('gpoa_lib.storage.registry_profile.subprocess.Popen', side_effect=flood), \\
                    patch('gpoa_lib.storage.registry_profile._MAX_DUMP_BYTES', 128):
                try:
                    RegistryProfileView(Dconf_registry)
                except ValueError as exc:
                    assert 'limit' in str(exc)
                    assert 'private-sentinel' not in str(exc)
                else:
                    raise AssertionError('unbounded profile output was accepted')
        ''')

    def test_invalid_uids_are_rejected_before_selecting_a_profile(self):
        self.run_program('''
            for uid in (0, -1, True, '500'):
                try:
                    RegistryProfileView(Dconf_registry, uid=uid)
                except ValueError:
                    pass
                else:
                    raise AssertionError('invalid user identity was accepted')
        ''')

    def test_symlink_does_not_hide_a_writable_profile_directory(self):
        self.run_program('''
            profile = Path('/etc/dconf/profile/system')
            target = Path('/etc/dconf/db/trusted-profile')
            target.write_text(profile.read_text())
            profile.unlink()
            profile.symlink_to(target)
            profile.parent.chmod(0o777)
            try:
                RegistryProfileView(Dconf_registry)
            except PermissionError:
                pass
            else:
                raise AssertionError('writable profile directory was hidden by a symlink')
        ''')

    def test_plugins_share_the_appliers_registry_snapshot_and_keep_managed_preferences(self):
        self.run_program('''
            from gpoa_lib.frontend.control_applier import control_applier
            from gpoa_lib.plugin.plugin_manager import plugin_manager
            from gpoa_lib.test.test_applier_plugin_runner import PLUGIN
            settings = 'Software/BaseALT/Policies/GPUpdate'
            preferences = 'Software/BaseALT/Policies/Preferences/Machine'
            StorageWriter('local').write({settings: {'Plugins': 1, 'PluginsList': "['Probe']"},
                preferences: {'Files': 'not managed'}}).compile()
            StorageWriter('policy').write({preferences: {'Files': 'managed'}}).compile()
            Path('/usr/lib/gpoa/plugins/dm_applier.py').write_text(PLUGIN)
            view = RegistryProfileView(Dconf_registry)
            applier = control_applier(view)
            expected = {entry.valuename: entry.data for entry in applier.control_settings}
            StorageWriter('policy').write({branch: {'shared': 'saved after capture'}}).compile()
            manager = plugin_manager(True, None, registry_view=view)
            manager.run()
            assert len(manager.results) == 1 and manager.results[0].status == 'applied'
            received = manager.plugins[0].dict_dconf_db
            assert received[branch] == expected, received
            assert received[preferences] == {'Files': 'managed'}
            actual = StorageAdapter.from_dconf_path('/etc/dconf/db/policy').get_dict()
            assert actual[branch]['shared'] == 'saved after capture'
            assert 'fallback' not in actual[branch]
            legacy = plugin_manager(True, None)
            legacy.run()
            assert legacy.results == []
        ''')

    def test_windows_ca_snapshot_obeys_effective_mapping_without_accepting_other_layers(self):
        self.run_program('''
            import sys
            from types import SimpleNamespace
            import gpoa_lib
            from gpoa_lib.storage.dconf_registry import load_preg_dconf
            from gpoa_lib.storage.policy_source import read_policy_data
            from gpoa_lib.storage.registry_profile import RegistryPolicyView
            from gpoa_lib.storage.windows_ca_policy import (
                WINDOWS_CA_ROOT, WINDOWS_CA_TRANSPORT, WINDOWS_CA_VALUE,
            )
            source_root = Path(gpoa_lib.__file__).resolve().parents[2]
            sys.path[:0] = [str(source_root), str(source_root / 'gpoa')]
            from backend import save_dconf_without_previous

            settings = 'Software/BaseALT/Policies/GPUpdate'
            flag = 'WindowsPoliciesMapping'
            origin = SimpleNamespace(name='10000000-0000-0000-0000-000000000001',
                                     cache_source='test.example')
            Dconf_registry.reset()
            thumbprint = 'a' * 40
            entries = [SimpleNamespace(keyname=WINDOWS_CA_ROOT + '/' + thumbprint,
                                       valuename='Blob', type=3, data=b'public fixture'),
                       SimpleNamespace(keyname=settings, valuename=flag, type=4, data=1),
                       SimpleNamespace(keyname=WINDOWS_CA_TRANSPORT, valuename=WINDOWS_CA_VALUE,
                                       type=1, data='forged from Registry.pol')]
            for _ in range(2):
                load_preg_dconf(SimpleNamespace(entries=entries), 'Machine/Registry.pol',
                               'Test GPO', None, origin)
            save_dconf_without_previous('fixture-machine', True, strict=True,
                                        update_profile=False, complete_machine=True)

            def ca(data):
                return data[WINDOWS_CA_TRANSPORT][WINDOWS_CA_VALUE]

            def profile():
                return ca(RegistryProfileView(Dconf_registry).get_policy_data())

            def explicit():
                return ca(read_policy_data(registry_profile=True,
                                           profile_branches=(WINDOWS_CA_TRANSPORT,)))

            published = ca(RegistryPolicyView(Dconf_registry).get_policy_data())
            assert len(published) == 5 and published[:2] == ['1', '1'] and published[-2] == thumbprint
            assert profile() == published == explicit()

            local = StorageWriter('local')
            local.clear().write({settings: {flag: 0}, 'Locks/' + settings: {flag: 1}}).compile()
            assert profile() == explicit() == ['1', '0', *published[2:]]
            assert ca(RegistryPolicyView(Dconf_registry).get_policy_data()) == published

            local.clear().write({'Locks/' + settings: {flag: 1}}).compile()
            assert profile() == explicit() == ['1', 'invalid-mapping', *published[2:]]

            local.clear().write({WINDOWS_CA_TRANSPORT: {WINDOWS_CA_VALUE: ['1', '0']},
                                 'Locks/' + WINDOWS_CA_TRANSPORT: {WINDOWS_CA_VALUE: 1}}).compile()
            assert profile() == explicit() == ['invalid']

            # A profile containing only the replacement cannot supply a marker.
            Path('/etc/dconf/profile/system').write_text('system-db:local\\n')
            assert profile() == explicit() == ['invalid']
        ''')

    def test_plain_profile_sources_do_not_open_off_profile_ca_transport(self):
        self.run_program('''
            from gpoa_lib.storage.policy_source import read_policy_data
            from gpoa_lib.storage.windows_ca_policy import WINDOWS_CA_TRANSPORT
            branch = 'Software/BaseALT/Policies/Control'
            Path('/etc/dconf/profile/system').write_text('system-db:local\\n')
            Path('/etc/dconf/db/policy').write_bytes(b'damaged policy outside the profile')
            data = read_policy_data(registry_profile=True, profile_branches=(branch,))
            assert data[branch]['fallback'] == 'local', data
            try:
                read_policy_data(registry_profile=True, profile_branches=(WINDOWS_CA_TRANSPORT,))
            except Exception as exc:
                assert 'gvdb' in str(exc).lower() or 'gvdb' in type(exc).__name__.lower(), exc
            else:
                raise AssertionError('Invalid Machine CA publisher was accepted')
        ''')

    def test_frontend_manager_passes_the_view_to_its_real_appliers(self):
        self.run_program('''
            import gpoa_lib
            import sys
            source_root = Path(gpoa_lib.__file__).resolve().parents[2]
            sys.path[:0] = [str(source_root), str(source_root / 'gpoa')]
            from frontend.frontend_manager import frontend_manager
            view = RegistryProfileView(Dconf_registry)
            manager = frontend_manager(None, True, registry_view=view)
            applier = manager.machine_appliers['control']
            actual = {entry.valuename: entry.data for entry in applier.control_settings}
            assert actual == {'shared': 'policy', 'count': 2, 'fallback': 'local'}, actual
        ''')

    def test_cifs_registry_settings_follow_the_profile_but_drive_objects_do_not(self):
        self.run_program('''
            from gpoa_lib.frontend.cifs_applier import cifs_applier
            settings = 'Software/BaseALT/Policies/GPUpdate'
            preferences = 'Software/BaseALT/Policies/Preferences/Machine'
            StorageWriter('local').write({settings: {'DriveMapsName': 'profile.drives',
                'TimeoutAutofs': 42, 'CifsaclDisable': 1},
                preferences: {'Drives': 'not managed drive objects'}}).compile()
            view = RegistryProfileView(Dconf_registry)
            writer = cifs_applier(view).applier_cifs
            assert writer.mntTarget == 'profile.drives', writer.mntTarget
            assert writer.timeout == 42
            assert writer.cifsacl_disable is True
            assert writer.drives == []
        ''')

    def test_empty_machine_view_does_not_suppress_user_polkit_rules(self):
        self.run_program('''
            from types import SimpleNamespace
            from gpoa_lib.frontend.polkit_applier import polkit_applier_user

            branch = 'Software/BaseALT/Policies/Polkit'
            deny = 'Software/Policies/Microsoft/Windows/RemovableStorageDevices'
            Dconf_registry.global_registry_dict = {
                branch: {'org.example.user-only': 'No'}, deny: {'Deny_All': 1}}
            instance = polkit_applier_user.__new__(polkit_applier_user)
            instance.storage = SimpleNamespace(
                _contextual=True, machine_policy_context=lambda: ('local', True), get_policy_data=lambda: {})
            assert instance._get_machine_polkit_actions() == set()
            assert not instance._machine_defines_deny_all()
        ''')

    @unittest.skipIf(os.geteuid() == 0, 'unprivileged target account is required for this native fixture')
    def test_missing_machine_publication_is_not_complete_dependency_authority(self):
        self.run_program('''
            import os
            from gpoa_lib.storage.managed_scope import with_assignment_manifest
            from gpoa_lib.storage.registry_profile import RegistryPolicyView

            uid = os.getuid()
            flags = 'Software/BaseALT/Policies/GPUpdate'
            preferences = 'Software/BaseALT/Policies/Preferences/Machine'
            data = with_assignment_manifest({flags: {'ShortcutsMerge': 1}})
            StorageWriter('policy', uid=uid).clear().write(data).compile()
            Path('/etc/dconf/db/policy').unlink()
            missing = RegistryPolicyView(Dconf_registry, uid, contextual=True, managed=data)
            try:
                missing.machine_policy_context()
            except ValueError:
                pass
            else:
                raise AssertionError('missing Machine publication authorized dependency withdrawal')
            empty = with_assignment_manifest({}, source='local', complete=True)
            StorageWriter('policy').clear().write(empty).compile()
            accepted = RegistryPolicyView(Dconf_registry, uid, contextual=True, managed=data)
            assert accepted.machine_policy_context() == ('local', True)
            assert accepted.get_policy_data().get(preferences, {}).get('Shortcuts', []) == []
        ''')
