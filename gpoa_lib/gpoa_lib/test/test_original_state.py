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

"""Real dconf write-once storage, isolated from all host policy databases."""

import os
import shutil
import textwrap
import unittest

from gpoa_lib.test import test_storage_writer_native as native


SETUP = '''
from pathlib import Path
from gi.repository import GLib
from gpoa_lib.storage.original_state import (
    OriginalStateStore, OriginalRequest, OriginalStateError, read_database)
branch = 'Software/BaseALT/Policies/Control'
path = branch + '/example'
store = OriginalStateStore()
def request(value='original', key=path, resource='control:example'):
    return OriginalRequest(key, resource, lambda: GLib.Variant('s', value))
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class OriginalStateTests(unittest.TestCase):
    def run_program(self, program):
        native.StorageWriterNativeTests.run_program(self, SETUP + textwrap.dedent(program))

    def test_first_capture_survives_repeated_policy_and_os_changes(self):
        self.run_program('''
            assert store.capture([request()])[0]['status'] == 'saved'
            before = Path('/etc/dconf/db/default.d/gpupdate.ini').read_bytes()
            assert store.capture([request('changed')])[0]['status'] == 'saved'
            assert Path('/etc/dconf/db/default.d/gpupdate.ini').read_bytes() == before
            assert read_database('/etc/dconf/db/default')[path].unpack() == 'original'
        ''')

    def test_preexisting_empty_binary_without_ini_can_capture_its_first_original(self):
        self.run_program('''
            import subprocess
            directory = Path('/etc/dconf/db/default.d')
            directory.mkdir()
            (directory / 'locks').mkdir()
            subprocess.run(['/usr/bin/dconf', 'compile', '/etc/dconf/db/default', str(directory)], check=True)
            before = Path('/etc/dconf/db/default').read_bytes()
            assert read_database('/etc/dconf/db/default') == {}
            store.remember_previous({})
            assert Path('/etc/dconf/db/default').read_bytes() == before
            assert not (directory / 'gpupdate.ini').exists()
            assert store.capture([request()])[0]['status'] == 'saved'
            assert (directory / 'gpupdate.ini').exists()
            assert read_database('/etc/dconf/db/default')[path].unpack() == 'original'
        ''')

    def test_empty_machine_and_user_binaries_without_source_directories_can_be_initialized(self):
        self.run_program('''
            import subprocess
            inputs = Path('/tmp/empty-original-inputs'); inputs.mkdir()
            for uid in (None, 1001):
                selected = OriginalStateStore(uid)
                for name in selected.names:
                    subprocess.run(['/usr/bin/dconf', 'compile', '/etc/dconf/db/' + name, str(inputs)], check=True)
                    assert not Path('/etc/dconf/db/' + name + '.d').exists()
                assert selected.capture([request()])[0]['status'] == 'saved'
                assert read_database('/etc/dconf/db/' + selected.names[0])[path].unpack() == 'original'
                assert selected.records()['control:example']['status'] == 'saved'
        ''')

    def test_nonempty_source_less_binaries_are_never_rebuilt_or_overwritten(self):
        self.run_program('''
            import subprocess
            inputs = Path('/tmp/foreign-original-inputs'); inputs.mkdir()
            foreign = inputs / 'foreign.ini'
            for name in store.names:
                for literal in ('false', '0', "''", '@as []'):
                    foreign.write_text('[foreign]\\nvalue=' + literal + '\\n')
                    target = Path('/etc/dconf/db') / name
                    subprocess.run(['/usr/bin/dconf', 'compile', str(target), str(inputs)], check=True)
                    before = target.read_bytes()
                    try:
                        store.capture([request()])
                    except OriginalStateError as exc:
                        assert 'Cannot extend a database without its INI sources' in str(exc), str(exc)
                    else:
                        raise AssertionError('Nonempty source-less binary was replaced')
                    assert target.read_bytes() == before
                    assert not Path('/etc/dconf/db/default.d/gpupdate.ini').exists()
                    assert not Path('/etc/dconf/db/dirty_gpoa.d/gpupdate.ini').exists()
                    target.unlink()
        ''')

    def test_locks_only_source_less_binaries_are_not_treated_as_empty(self):
        self.run_program('''
            import subprocess
            from gi.repository import Gvdb
            inputs = Path('/tmp/locks-only-original-inputs')
            (inputs / 'locks').mkdir(parents=True)
            (inputs / 'locks' / 'foreign').write_text('/foreign/key\\n')
            for name in store.names:
                target = Path('/etc/dconf/db') / name
                subprocess.run(['/usr/bin/dconf', 'compile', str(target), str(inputs)], check=True)
                before = target.read_bytes()
                assert read_database(target) == {}
                table = Gvdb.Table.new_from_bytes(GLib.Bytes.new(before), False)
                assert table.get_table('.locks').get_names()
                try:
                    store.capture([request()])
                except OriginalStateError as exc:
                    assert 'Cannot extend a database without its INI sources' in str(exc), str(exc)
                else:
                    raise AssertionError('Source-less lock table was lost')
                assert target.read_bytes() == before
                assert not Path('/etc/dconf/db/default.d/gpupdate.ini').exists()
                assert not Path('/etc/dconf/db/dirty_gpoa.d/gpupdate.ini').exists()
                target.unlink()
        ''')

    def test_changed_empty_binary_is_not_overwritten_by_the_first_capture(self):
        self.run_program('''
            import subprocess
            inputs = Path('/tmp/changing-original-inputs'); inputs.mkdir()
            target = Path('/etc/dconf/db/default')
            subprocess.run(['/usr/bin/dconf', 'compile', str(target), str(inputs)], check=True)
            def observe():
                (inputs / 'foreign.ini').write_text('[foreign]\\nvalue=false\\n')
                subprocess.run(['/usr/bin/dconf', 'compile', str(target), str(inputs)], check=True)
                return GLib.Variant('s', 'original')
            try:
                store.capture([OriginalRequest(path, 'control:example', observe)])
            except OriginalStateError as exc:
                assert 'Concurrent original-state database change' in str(exc), str(exc)
            else:
                raise AssertionError('Concurrent binary replacement was overwritten')
            assert read_database(target)['foreign/value'].unpack() is False
            assert not Path('/etc/dconf/db/default.d/gpupdate.ini').exists()
            assert not Path('/etc/dconf/db/dirty_gpoa.d/gpupdate.ini').exists()
        ''')

    def test_corrupt_or_symlinked_source_less_binary_is_not_initialized(self):
        self.run_program('''
            import subprocess
            inputs = Path('/tmp/untrusted-original-inputs'); inputs.mkdir()
            empty = Path('/tmp/untrusted-original-target')
            subprocess.run(['/usr/bin/dconf', 'compile', str(empty), str(inputs)], check=True)
            target = Path('/etc/dconf/db/default')
            for symlink in (False, True):
                if symlink:
                    target.symlink_to(empty)
                else:
                    target.write_bytes(b'not a GVDB database')
                before = target.read_bytes()
                try:
                    store.capture([request()])
                except OriginalStateError:
                    pass
                else:
                    raise AssertionError('Untrusted binary was treated as empty')
                assert target.read_bytes() == before
                assert target.is_symlink() == symlink
                assert not Path('/etc/dconf/db/default.d/gpupdate.ini').exists()
                assert not Path('/etc/dconf/db/dirty_gpoa.d/gpupdate.ini').exists()
                target.unlink()
        ''')

    def test_truncated_source_less_binary_with_valid_header_is_not_treated_as_empty(self):
        self.run_program('''
            import subprocess
            inputs = Path('/tmp/truncated-original-inputs'); inputs.mkdir()
            valid = Path('/tmp/truncated-original-target')
            for with_locks in (False, True):
                if with_locks:
                    (inputs / 'locks').mkdir()
                subprocess.run(['/usr/bin/dconf', 'compile', str(valid), str(inputs)], check=True)
                content = valid.read_bytes()
                for name in store.names:
                    target = Path('/etc/dconf/db') / name
                    for length in (24, len(content) - 1):
                        before = content[:length]
                        target.write_bytes(before)
                        assert read_database(target) == {}
                        try:
                            store.capture([request()])
                        except OriginalStateError:
                            pass
                        else:
                            raise AssertionError('Truncated binary was treated as empty')
                        assert target.read_bytes() == before
                        assert not Path('/etc/dconf/db/default.d/gpupdate.ini').exists()
                        assert not Path('/etc/dconf/db/dirty_gpoa.d/gpupdate.ini').exists()
                        target.unlink()
        ''')

    def test_previous_goes_to_dirty_and_is_never_promoted(self):
        self.run_program('''
            result = store.capture([request('already managed')], previous=[path])
            assert result[0]['status'] == 'dirty'
            assert path not in read_database('/etc/dconf/db/default', missing_ok=True)
            assert read_database('/etc/dconf/db/dirty_gpoa')[path].unpack() == 'already managed'
            store.capture([request('later')])
            assert path not in read_database('/etc/dconf/db/default', missing_ok=True)
            assert read_database('/etc/dconf/db/dirty_gpoa')[path].unpack() == 'already managed'
        ''')

    def test_previous_history_is_persistent_even_for_removed_keys(self):
        self.run_program('''
            store.remember_previous({path: GLib.Variant('i', 0)})
            store.remember_previous({})
            def must_not_read():
                raise AssertionError('dirty resource was recaptured')
            result = store.capture([OriginalRequest(path, 'control:example', must_not_read)])
            assert result[0]['status'] == 'dirty'
            assert read_database('/etc/dconf/db/dirty_gpoa')[path].unpack() == 0
        ''')

    def test_saved_default_has_priority_over_previous_history(self):
        self.run_program('''
            store.capture([request()])
            store.remember_previous({path: GLib.Variant('s', 'policy')})
            assert path not in read_database('/etc/dconf/db/dirty_gpoa')
            store.capture([request('policy')], previous=[path])
            assert read_database('/etc/dconf/db/default')[path].unpack() == 'original'
        ''')

    def test_foreign_fragments_and_locks_are_preserved(self):
        self.run_program('''
            StorageWriter('default').write({branch: {'example': 0, 'foreign': 'keep'},
                'Locks/' + branch: {'foreign': 1}}).compile()
            foreign = Path('/etc/dconf/db/default.d/default.ini')
            locks = next(Path('/etc/dconf/db/default.d/locks').iterdir())
            before = foreign.read_bytes(), locks.read_bytes()
            store.capture([request('must not replace')])
            store.capture([request('new', key=branch + '/other', resource='control:other')])
            assert before == (foreign.read_bytes(), locks.read_bytes())
            assert read_database('/etc/dconf/db/default')[path].unpack() == 0
        ''')

    def test_all_gvariant_types_and_empty_values_survive(self):
        self.run_program('''
            values = [GLib.Variant('b', False), GLib.Variant('u', 0),
                GLib.Variant('s', ''), GLib.Variant('as', []),
                GLib.Variant('t', 2**63 + 1), GLib.Variant('(is)', (3, 'text')),
                GLib.Variant('a{sv}', {'flag': GLib.Variant('b', True)})]
            requests = [OriginalRequest(branch + '/key' + str(i), 'typed:' + str(i),
                lambda value=value: value) for i, value in enumerate(values)]
            store.capture(requests)
            actual = read_database('/etc/dconf/db/default')
            for request_, value in zip(requests, values):
                assert actual[request_.path].equal(value)
            def fail():
                raise AssertionError('empty value treated as missing')
            store.capture([OriginalRequest(r.path, r.resource, fail) for r in requests])
        ''')

    def test_known_absence_is_durable_but_not_a_fake_policy_value(self):
        self.run_program('''
            result = store.capture([OriginalRequest(path, 'absent:example', lambda: None)])
            assert result[0]['status'] == 'absent'
            assert path not in read_database('/etc/dconf/db/default', missing_ok=True)
            assert store.records()['absent:example']['status'] == 'absent'
            def fail():
                raise AssertionError('known absence was recaptured')
            assert store.capture([OriginalRequest(path, 'absent:example', fail)])[0]['status'] == 'absent'
            store.remember_previous({path: GLib.Variant('s', 'policy')})
            assert path not in read_database('/etc/dconf/db/dirty_gpoa')
        ''')

    def test_handler_failure_publishes_no_partial_observations(self):
        self.run_program('''
            def fail():
                raise OSError('observation failed')
            try:
                store.capture([request(), OriginalRequest(branch + '/second', 'second', fail)])
            except OriginalStateError:
                pass
            else:
                raise AssertionError('failed reader was accepted')
            assert not Path('/etc/dconf/db/default.d/gpupdate.ini').exists()
            assert not Path('/etc/dconf/db/dirty_gpoa.d/gpupdate.ini').exists()
        ''')

    def test_oversized_prepared_ini_is_rejected_before_publication(self):
        self.run_program('''
            from unittest.mock import patch
            store.remember_previous({})
            before = Path('/etc/dconf/db/default').read_bytes()
            with patch('gpoa_lib.storage.original_state.MAX_BYTES', 4096):
                try:
                    store.capture([request('x' * 5000)])
                except OriginalStateError:
                    pass
                else:
                    raise AssertionError('oversized prepared source was published')
            assert Path('/etc/dconf/db/default.d/gpupdate.ini').read_bytes() == b''
            assert Path('/etc/dconf/db/default').read_bytes() == before
        ''')

    def test_machine_and_two_uids_do_not_share_capture_or_dirty_history(self):
        self.run_program('''
            for uid, value in ((None, 'machine'), (1001, 'one'), (1002, 'two')):
                OriginalStateStore(uid).capture([request(value)])
            OriginalStateStore(1001).remember_previous({branch + '/old': GLib.Variant('i', 1)})
            for suffix, value in (('', 'machine'), ('1001', 'one'), ('1002', 'two')):
                assert read_database('/etc/dconf/db/default' + suffix)[path].unpack() == value
            assert branch + '/old' not in read_database('/etc/dconf/db/dirty_gpoa')
            assert branch + '/old' not in read_database('/etc/dconf/db/dirty_gpoa1002')
        ''')

    def test_resource_alias_does_not_recapture_an_already_changed_resource(self):
        self.run_program('''
            store.capture([request()])
            def fail():
                raise AssertionError('alias recaptured')
            result = store.capture([OriginalRequest(branch + '/alias', 'control:example', fail,
                aliases=(path,))])
            assert result[0]['status'] == 'saved'
        ''')

    @unittest.skipUnless(os.geteuid() == 0, 'per-UID filesystem ACLs require real root')
    def test_uid_can_read_but_not_modify_its_baseline_and_other_uids_cannot_read_it(self):
        self.run_program('''
            import os, pwd, subprocess, sys
            account = pwd.getpwnam('nobody')
            selected = OriginalStateStore(account.pw_uid)
            selected.capture([request('private user original')])
            filename = '/etc/dconf/db/default' + str(account.pw_uid)
            assert Path(filename).stat().st_uid == 0
            command = [sys.executable, '-I', '-B', '-c', 'import sys; open(sys.argv[1], "rb").read()', filename]
            own = subprocess.run(command, user=account.pw_uid, group=account.pw_gid,
                                 extra_groups=(), capture_output=True)
            assert own.returncode == 0, own.stderr
            foreign = subprocess.run(command, user=account.pw_uid + 1, group=account.pw_gid,
                                     extra_groups=(), capture_output=True)
            assert foreign.returncode != 0
            for action in ('open(sys.argv[1], "wb")', 'os.chmod(sys.argv[1], 0o666)'):
                denied = subprocess.run([sys.executable, '-I', '-B', '-c',
                    'import os,sys; ' + action, filename], user=account.pw_uid,
                    group=account.pw_gid, extra_groups=(), capture_output=True)
                assert denied.returncode != 0
            assert Path(filename + '.d/gpupdate.ini').stat().st_mode & 0o077 == 0
        ''')

    def test_parallel_first_captures_observe_once_and_keep_one_original(self):
        self.run_program('''
            from concurrent.futures import ThreadPoolExecutor
            calls = []
            def capture(value):
                def read():
                    calls.append(value)
                    return GLib.Variant('s', value)
                return OriginalStateStore().capture([OriginalRequest(path, 'control:example', read)])
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(capture, ('first', 'second')))
            assert len(calls) == 1, calls
            assert read_database('/etc/dconf/db/default')[path].unpack() == calls[0]
        ''')

    def test_lock_timeout_does_not_read_or_change_a_resource(self):
        self.run_program('''
            import fcntl, os, time
            store.remember_previous({})
            fd = os.open('/etc/dconf/db/.gpoa-originals-default.lock', os.O_RDWR)
            fcntl.flock(fd, fcntl.LOCK_EX)
            def fail():
                raise AssertionError('read while another transaction owns the lock')
            started = time.monotonic()
            try:
                OriginalStateStore(timeout=0.05).capture([OriginalRequest(path, 'control:example', fail)])
            except OriginalStateError:
                pass
            else:
                raise AssertionError('lock timeout ignored')
            finally:
                os.close(fd)
            assert time.monotonic() - started < 2
            assert path not in read_database('/etc/dconf/db/default')
        ''')

    def test_corrupt_sources_and_symlinks_fail_without_replacing_database(self):
        self.run_program('''
            store.capture([request()])
            database = Path('/etc/dconf/db/default')
            before = database.read_bytes()
            bad = Path('/etc/dconf/db/default.d/bad')
            for corrupt in (False, True):
                if corrupt:
                    bad.write_text('[broken]\\nvalue=NOT_GVARIANT\\n')
                else:
                    bad.symlink_to('/etc/passwd')
                try:
                    store.capture([request('new', key=branch + '/new', resource='new')])
                except OriginalStateError:
                    pass
                else:
                    raise AssertionError('bad input accepted')
                assert database.read_bytes() == before
                bad.unlink()
        ''')

    def test_interrupted_binary_publication_recovers_ini_without_recapture(self):
        self.run_program('''
            from unittest.mock import patch
            original = store._publish
            def interrupted(target, content, mode=0o644):
                if target == Path('/etc/dconf/db/default'):
                    raise OSError('power loss after INI')
                return original(target, content, mode)
            with patch.object(store, '_publish', side_effect=interrupted):
                try:
                    store.capture([request()])
                except OriginalStateError:
                    pass
                else:
                    raise AssertionError('interruption not reported')
            assert Path('/etc/dconf/db/default.d/gpupdate.ini').exists()
            def fail():
                raise AssertionError('published INI was recaptured')
            store.capture([OriginalRequest(path, 'control:example', fail)])
            assert read_database('/etc/dconf/db/default')[path].unpack() == 'original'
        ''')

    def test_publication_temporaries_are_outside_active_ini_directories(self):
        self.run_program('''
            import tempfile
            from unittest.mock import patch
            original = tempfile.mkstemp
            with patch('gpoa_lib.storage.original_state.tempfile.mkstemp', wraps=original) as prepare:
                store.capture([request()])
            assert prepare.call_args_list
            assert all(Path(call.kwargs['dir']) == store.directory for call in prepare.call_args_list)
        ''')

    def test_dirty_never_enters_native_profile_resolution(self):
        self.run_program('''
            store.capture([request('dirty value')], previous=[path])
            StorageWriter('policy').write({branch: {'current': 'policy'}}).compile()
            profile = Path('/etc/dconf/profile/system')
            profile.write_text('system-db:policy\\nsystem-db:default\\n')
            from gpoa_lib.storage.registry_profile import read_registry_profile
            assert read_registry_profile()[branch] == {'current': 'policy'}
            profile.write_text('system-db:policy\\nsystem-db:dirty_gpoa\\n')
            try:
                read_registry_profile()
            except ValueError:
                pass
            else:
                raise AssertionError('dirty profile entry was accepted')
        ''')

    def test_invalid_uids_are_rejected(self):
        from gpoa_lib.storage.original_state import OriginalStateStore
        for uid in (0, -1, True, '1001'):
            with self.assertRaises(ValueError):
                OriginalStateStore(uid)
