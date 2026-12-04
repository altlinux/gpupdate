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

"""Private, typed, write-once originals for a single management period."""

from concurrent.futures import ThreadPoolExecutor
import fcntl
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gi.repository import GLib

from gpoa_lib.storage.original_state import OriginalStateStore, OriginalRequest, OriginalStateError
from gpoa_lib.test import test_storage_writer_native as native


class OriginalStateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = OriginalStateStore(directory=self.root)
        self.path = 'Software/BaseALT/Policies/Control/example'

    def request(self, value='original', resource='control:example', reader=None):
        return OriginalRequest(self.path, resource, reader or (lambda: GLib.Variant('s', value)))

    def test_first_capture_survives_repeated_policy_and_os_changes(self):
        first = self.store.capture([self.request()])[0]
        before = self.store.path.read_bytes()
        self.assertEqual(self.store.capture([self.request('changed')]), [first])
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.store.value(first).unpack(), 'original')

    def test_foreign_default_fragments_and_locks_are_never_touched(self):
        directory = self.root / 'default.d'
        (directory / 'locks').mkdir(parents=True)
        sources = {directory / 'foreign.ini': b'[foreign]\nkey=false\n',
                   directory / 'locks/foreign': b'/foreign/key\n',
                   self.root / 'default': b'foreign binary without INI sources'}
        for path, content in sources.items():
            path.write_bytes(content)
        self.store.capture([self.request()])
        self.assertEqual({path: path.read_bytes() for path in sources}, sources)
        self.assertFalse((directory / 'gpupdate.ini').exists())

    def test_all_gvariant_types_and_empty_values_survive(self):
        values = [GLib.Variant('b', False), GLib.Variant('u', 0), GLib.Variant('s', ''),
                  GLib.Variant('as', []), GLib.Variant('t', 2**63 + 1),
                  GLib.Variant('(is)', (3, 'text')),
                  GLib.Variant('a{sv}', {'flag': GLib.Variant('b', True)})]
        records = self.store.capture([self.request(resource='typed:' + str(i), reader=lambda v=v: v)
                                      for i, v in enumerate(values)])
        for record, expected in zip(records, values):
            self.assertTrue(self.store.value(record).equal(expected))

    def test_known_absence_is_durable_not_an_empty_string(self):
        original = self.store.capture([self.request(reader=lambda: None)])[0]
        self.assertEqual(original['status'], 'absent')
        self.assertIsNone(self.store.value(original))
        self.assertEqual(self.store.capture([self.request('now present')]), [original])

    def test_successful_restore_starts_a_new_capture_period(self):
        first = self.store.capture([self.request()])[0]
        self.store.forget({first['resource']: first['capture_id']})
        self.assertEqual(self.store.records(), {})
        second = self.store.capture([self.request('new original')])[0]
        self.assertNotEqual(second['capture_id'], first['capture_id'])
        self.assertEqual(self.store.value(second).unpack(), 'new original')
        with self.assertRaises(OriginalStateError):
            self.store.forget({first['resource']: first['capture_id']})
        self.assertEqual(self.store.records()[second['resource']], second)

    def test_observation_failure_publishes_no_partial_originals_and_can_retry(self):
        def fail():
            raise OSError('private detail')
        with self.assertRaises((OSError, OriginalStateError)):
            self.store.capture([self.request(), self.request(resource='second', reader=fail)])
        self.assertEqual(self.store.records(), {})
        self.assertEqual(self.store.capture([self.request()])[0]['status'], 'saved')

    def test_parallel_first_captures_observe_once_and_keep_one_original(self):
        calls = []
        def capture(value):
            def observe():
                calls.append(value)
                return GLib.Variant('s', value)
            return OriginalStateStore(directory=self.root).capture([self.request(reader=observe)])
        with ThreadPoolExecutor(max_workers=2) as pool:
            records = list(pool.map(capture, ('one', 'two')))
        self.assertEqual(len(calls), 1)
        self.assertEqual(records[0], records[1])
        self.assertEqual(self.store.value(records[0][0]).unpack(), calls[0])

    def test_lock_timeout_does_not_observe_or_change_a_resource(self):
        self.store.capture([])
        with (self.store.directory / '.lock').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            other = OriginalStateStore(directory=self.root, timeout=0.03)
            with self.assertRaises(OriginalStateError):
                other.capture([self.request(reader=lambda: self.fail('observed while locked'))])
        self.assertEqual(self.store.records(), {})

    def test_unsafe_lock_is_rejected_before_observation(self):
        self.store.capture([])
        lock = self.store.directory / '.lock'
        lock.chmod(0o666)
        with self.assertRaises(OriginalStateError):
            self.store.capture([self.request(reader=lambda: self.fail('unsafe lock was used'))])

    def test_corrupt_or_deleted_state_is_not_a_clean_installation(self):
        self.store.capture([self.request()])
        before = self.store.path.read_bytes()
        for content in (b'not GVDB', before[:24], before[:-1]):
            with self.subTest(size=len(content)):
                self.store.path.write_bytes(content)
                with self.assertRaises(OriginalStateError):
                    self.store.records()
        self.store.path.unlink()
        with self.assertRaises(OriginalStateError):
            self.store.capture([self.request('must not recapture')])

    def test_symlinked_scope_or_database_is_rejected(self):
        self.store.capture([self.request()])
        other = self.root / 'foreign'
        other.write_bytes(self.store.path.read_bytes())
        self.store.path.unlink()
        self.store.path.symlink_to(other)
        with self.assertRaises(OriginalStateError):
            self.store.records()
        self.assertEqual(other.read_bytes()[:8], b'GVariant')

    def test_symlinked_ancestor_is_not_used_for_reading_or_writing(self):
        self.store.capture([self.request()])
        link = self.root / 'alias'
        link.symlink_to(self.root, target_is_directory=True)
        other = OriginalStateStore(directory=link)
        with self.assertRaises(OriginalStateError):
            other.records()

    def test_publication_failure_preserves_existing_originals(self):
        self.store.capture([self.request()])
        before = self.store.path.read_bytes()
        with patch('gpoa_lib.storage.original_state.os.replace', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                self.store.capture([self.request('second', resource='second')])
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(set(self.store.records()), {'control:example'})

    def test_compilation_failure_does_not_leave_a_broken_initialized_scope(self):
        with patch('gpoa_lib.storage.original_state.subprocess.run',
                   return_value=subprocess.CompletedProcess([], 1, stderr=b'private error')):
            with self.assertRaises(OriginalStateError):
                self.store.capture([self.request()])
        self.assertEqual(self.store.records(), {})
        self.store.capture([self.request()])

    def test_oversized_state_is_rejected_before_publication(self):
        self.store.capture([])
        before = self.store.path.read_bytes()
        with patch('gpoa_lib.storage.original_state.MAX_BYTES', 4096):
            with self.assertRaises(OriginalStateError):
                self.store.capture([self.request('x' * 5000)])
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_machine_state_is_private_and_user_state_has_read_only_uid_acl(self):
        self.store.capture([self.request()])
        self.assertEqual(self.store.path.stat().st_mode & 0o077, 0)
        self.assertEqual(self.store.directory.stat().st_mode & 0o077, 0)
        uid = os.geteuid() or 65534
        user = OriginalStateStore(uid, directory=self.root)
        user.capture([self.request('user')])
        self.assertNotEqual(user.path, self.store.path)
        self.assertEqual(user.value(user.records()['control:example']).unpack(), 'user')
        self.assertEqual(user.path.stat().st_mode & 0o027, 0)
        self.assertTrue(os.getxattr(user.path, 'system.posix_acl_access'))

    def test_new_state_parents_allow_uid_traversal_independently_of_umask(self):
        for mask in (0o000, 0o022, 0o027, 0o077):
            with self.subTest(umask=oct(mask)):
                base = self.root / ('mask-' + str(mask))
                store = OriginalStateStore(os.geteuid() or 65534,
                                           directory=base / 'gpupdate/original-state')
                previous = os.umask(mask)
                try:
                    store.capture([self.request()])
                finally:
                    os.umask(previous)
                for path in (base, base / 'gpupdate', store.root, store.root / 'users'):
                    self.assertEqual(path.stat().st_mode & 0o111, 0o111, str(path))
                    self.assertEqual(path.stat().st_mode & 0o022, 0, str(path))
                self.assertEqual(store.path.stat().st_mode & 0o027, 0)
                self.assertEqual(store.directory.stat().st_mode & 0o027, 0)

    def test_existing_service_parents_are_repaired_without_changing_originals(self):
        native.StorageWriterNativeTests.run_program(self, '''
import os
from pathlib import Path
from gi.repository import GLib
from gpoa_lib.storage.original_state import OriginalStateStore, OriginalRequest
os.umask(0o077)
machine = OriginalStateStore()
request = OriginalRequest('Software/Example/key', 'fixture', lambda: GLib.Variant('s', 'saved'))
machine.capture([request])
store = OriginalStateStore(os.geteuid() or 65534)
original = store.capture([request])[0]
before = store.path.read_bytes()
parents = (store.root.parent, store.root, store.root / 'users')
for path in parents:
    path.chmod(0o700)
var_lib_mode = Path('/var/lib').stat().st_mode
def no_observation():
    raise AssertionError('An existing original was recaptured')
repeated = store.capture([OriginalRequest(request.path, request.resource, no_observation)])[0]
assert repeated == original
assert store.path.read_bytes() == before
for path in parents:
    assert path.stat().st_mode & 0o111 == 0o111, str(path)
assert Path('/var/lib').stat().st_mode == var_lib_mode
assert machine.path.stat().st_mode & 0o077 == 0
assert machine.directory.stat().st_mode & 0o077 == 0
assert store.path.stat().st_mode & 0o027 == 0
assert store.directory.stat().st_mode & 0o027 == 0
''', private_state=True)

    def test_traversal_setup_does_not_change_an_arbitrary_existing_ancestor(self):
        ancestor = self.root / 'foreign'
        ancestor.mkdir(mode=0o700)
        marker = ancestor / 'private'
        marker.write_bytes(b'foreign data')
        before = ancestor.stat().st_mode
        store = OriginalStateStore(os.geteuid() or 65534, directory=ancestor / 'state')
        store.capture([self.request()])
        self.assertEqual(ancestor.stat().st_mode, before)
        self.assertEqual(marker.read_bytes(), b'foreign data')

    def test_traversal_setup_does_not_adopt_an_unsafe_existing_parent(self):
        root = self.root / 'unsafe'
        root.mkdir()
        root.chmod(0o777)
        before = root.stat().st_mode
        store = OriginalStateStore(directory=root)
        with self.assertRaises(OriginalStateError):
            store.capture([self.request(reader=lambda: self.fail('unsafe observation'))])
        self.assertEqual(root.stat().st_mode, before)

    def test_invalid_uids_are_rejected(self):
        for uid in (0, -1, True, '1001'):
            with self.subTest(uid=uid), self.assertRaises(ValueError):
                OriginalStateStore(uid)

    def test_invalid_resource_identity_is_rejected_before_observation(self):
        for resource in ('', 'x' * 1025, 1):
            with self.subTest(resource_type=type(resource)), self.assertRaises(OriginalStateError):
                self.store.capture([self.request(resource=resource,
                    reader=lambda: self.fail('Invalid identity reached the OS reader'))])

    def test_full_domain_assignment_protects_a_locally_captured_original_from_partial_release(self):
        first = self.store.capture([self.request()], source='local')[0]
        second = self.store.capture([self.request('must not recapture')], source='domain')[0]
        self.assertEqual(second['source'], 'domain')
        self.assertEqual(second['capture_id'], first['capture_id'])
        self.assertEqual(self.store.value(second).unpack(), 'original')

    def test_domain_ownership_promotion_preserves_the_same_original_period(self):
        first = self.store.capture([self.request()], source='local')[0]
        captures = {first['resource']: first['capture_id']}
        promoted = self.store.promote_domain(captures)
        expected = dict(first, source='domain')
        self.assertEqual(promoted, {first['resource']: expected})
        self.assertEqual(self.store.records(), promoted)
        before = self.store.path.read_bytes()
        self.assertEqual(self.store.promote_domain(captures), promoted)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.store.capture([self.request(reader=lambda: self.fail('recaptured'))],
                                          source='local'), [expected])

    def test_read_only_domain_apply_requires_a_durable_ownership_promotion(self):
        first = self.store.capture([self.request()], source='local')[0]
        before = self.store.path.read_bytes()
        captures = {first['resource']: first['capture_id']}
        with patch('os.access', return_value=False):
            with self.assertRaises(OriginalStateError):
                self.store.capture([self.request(reader=lambda: self.fail('read-only observation'))],
                                   source='domain')
            with self.assertRaises(OriginalStateError):
                self.store.promote_domain(captures)
        self.assertEqual(self.store.path.read_bytes(), before)
        promoted = self.store.promote_domain(captures)
        with patch('os.access', return_value=False):
            self.assertEqual(self.store.capture([self.request(reader=lambda: self.fail('recaptured'))],
                                              source='domain'), list(promoted.values()))
            self.assertEqual(self.store.promote_domain(captures), promoted)

    def test_stale_promotion_cannot_change_a_new_management_period(self):
        first = self.store.capture([self.request()], source='local')[0]
        captures = {first['resource']: first['capture_id']}
        self.store.forget(captures)
        second = self.store.capture([self.request('new original')], source='local')[0]
        before = self.store.path.read_bytes()
        with self.assertRaises(OriginalStateError):
            self.store.promote_domain(captures)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.store.records()[second['resource']], second)

    def test_failed_domain_promotion_preserves_the_original_and_can_retry(self):
        first = self.store.capture([self.request()], source='local')[0]
        captures = {first['resource']: first['capture_id']}
        before = self.store.path.read_bytes()
        with patch('gpoa_lib.storage.original_state.os.replace', side_effect=OSError('interrupted')):
            with self.assertRaises(OSError):
                self.store.promote_domain(captures)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.store.records()[first['resource']], first)
        self.assertEqual(self.store.promote_domain(captures)[first['resource']], dict(first, source='domain'))

    @unittest.skipUnless(os.geteuid() == 0, 'cross-UID ACL enforcement requires real root')
    def test_target_uid_can_only_read_its_own_root_owned_originals(self):
        native.StorageWriterNativeTests.run_program(self, '''
import os, pwd, subprocess, sys
from pathlib import Path
from gi.repository import GLib
from gpoa_lib.storage.original_state import OriginalStateStore, OriginalRequest
os.umask(0o077)
uid = pwd.getpwnam('nobody').pw_uid
for target, value in ((None, 'machine'), (uid, 'one'), (uid + 1, 'two')):
    store = OriginalStateStore(target)
    store.capture([OriginalRequest('Software/Example/key', 'fixture', lambda value=value: GLib.Variant('s', value))])
    assert store.value(store.records()['fixture']).unpack() == value
own = OriginalStateStore(uid).path
foreign = OriginalStateStore(uid + 1).path
machine = OriginalStateStore().path
assert own.stat().st_uid == 0
def run(code, path):
    return subprocess.run([sys.executable, '-I', '-B', '-c', 'import os,sys; ' + code, str(path)],
        user=uid, group=uid, extra_groups=(), capture_output=True).returncode
assert run('open(sys.argv[1], "rb").read()', own) == 0
assert run('open(sys.argv[1], "rb").read()', foreign) != 0
assert run('open(sys.argv[1], "rb").read()', machine) != 0
assert run('open(sys.argv[1], "wb")', own) != 0
assert run('os.chmod(sys.argv[1], 0o666)', own) != 0
''', private_state=True)
