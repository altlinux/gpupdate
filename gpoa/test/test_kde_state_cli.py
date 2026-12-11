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

"""Real Machine CLI passes, with a private /etc/xdg and local GPO input."""

import shutil
import unittest


SETUP = r'''
from gpoa_lib.storage.original_state import read_database, CAPTURE_PENDING, CAPTURE_PENDING_KEY
flags.update(ControlApplier=0, KdeApplier=1)
kde = 'Software/BaseALT/Policies/KDE'
locks = 'Software/BaseALT/Policies/KDELocks'
target = Path('/etc/xdg/kdeglobals')
original = b'# vendor\n[KDE Action Restrictions]\n\n[General]\nSingleClick=true\nUnrelated=keep\n'
target.write_bytes(original)
target.chmod(0o640)
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class KdeStateCliTests(unittest.TestCase):
    def run_program(self, program):
        from test.test_managed_state_cli import ManagedStateCliTests
        ManagedStateCliTests.run_program(self, SETUP + program, binds=('--tmpfs', '/etc/xdg'))

    def test_empty_policy_preserves_files_in_profile_policy_and_legacy_modes(self):
        self.run_program(r'''
before = target.stat()
write_policy(None)
for mode in ('profile', 'policy', 'legacy'):
    done = run_cli('--nodomain', '--registry-view=' + mode)
    assert done.returncode == 0, done.stdout + done.stderr
    assert target.read_bytes() == original
    after = target.stat()
    assert (after.st_ino, after.st_mtime_ns, after.st_mode) == (
        before.st_ino, before.st_mtime_ns, before.st_mode)
    assert OriginalStateStore().records() == {}
''')

    def test_scoped_cli_changes_and_withdraws_only_assigned_kde_resources(self):
        self.run_program(r'''
for mode in ('profile', 'policy'):
    write_policy(None, [(kde + '/kdeglobals/General', 'SingleClick', 1, 'false'),
                        (locks, 'kdeglobals.General.SingleClick', 4, 1)])
    done = run_cli('--nodomain', '--registry-view=' + mode)
    assert done.returncode == 0, done.stdout + done.stderr
    assert b'SingleClick[$i]=false\n' in target.read_bytes(), target.read_bytes()
    assert b'[KDE Action Restrictions]\n\n' in target.read_bytes()
    assert b'Unrelated=keep\n' in target.read_bytes()
    assert target.stat().st_mode & 0o777 == 0o640
    assert OriginalStateStore().records()
    assert CAPTURE_PENDING + '/' + CAPTURE_PENDING_KEY not in read_database('/etc/dconf/db/policy')
    write_policy(None)
    done = run_cli('--nodomain', '--registry-view=' + mode)
    assert done.returncode == 0, done.stdout + done.stderr
    assert target.read_bytes() == original, target.read_bytes()
    assert OriginalStateStore().records() == {}
    target.write_bytes(original.replace(b'Unrelated=keep', b'Unrelated=later-edit'))
    done = run_cli('--noupdate', '--registry-view=' + mode)
    assert done.returncode == 0, done.stdout + done.stderr
    assert b'Unrelated=later-edit' in target.read_bytes()
    target.write_bytes(original)
''')

    def test_user_plasma_refresh_flag_is_not_a_pending_machine_file_original(self):
        self.run_program(r'''
write_policy(None, [(kde + '/Plasma', 'Update', 4, 1)])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert target.read_bytes() == original
assert OriginalStateStore().records() == {}
assert CAPTURE_PENDING + '/' + CAPTURE_PENDING_KEY not in read_database('/etc/dconf/db/policy')
done = run_cli('--noupdate', '--registry-view=legacy')
assert done.returncode == 0, done.stdout + done.stderr
assert target.read_bytes() == original
''')

    def test_localized_assignment_survives_profile_read_and_original_capture(self):
        self.run_program(r'''
env.update(LANG='C.UTF-8', LC_ALL='C.UTF-8', LANGUAGE='C')
original = ('[KDE Action Restrictions]\n\n[General]\nName=base\n'
            'Name[ru]=исходное\nName[de]=unrelated\n').encode('utf-8')
target.write_bytes(original)
write_policy(None, [(kde + '/kdeglobals/General', 'Name[ru]', 1, 'политика')])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert 'Name[ru]=политика\n'.encode() in target.read_bytes(), target.read_bytes()
store = OriginalStateStore()
records = store.records()
assert any('Name[ru]' in record['path'] for record in records.values()), records
assert CAPTURE_PENDING + '/' + CAPTURE_PENDING_KEY not in read_database('/etc/dconf/db/policy')
write_policy(None, [(kde + '/kdeglobals/General', 'Name[ru]', 1, 'изменено')])
done = run_cli('--nodomain', '--registry-view=policy')
assert done.returncode == 0, done.stdout + done.stderr
assert 'Name[ru]=изменено\n'.encode() in target.read_bytes(), target.read_bytes()
assert store.records() == records
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert target.read_bytes() == original, target.read_bytes()
assert store.records() == {}
''')

    def test_failed_publication_fails_cli_but_keeps_originals_for_a_cached_retry(self):
        self.run_program(r'''
write_policy(None, [(kde + '/kdeglobals/General', 'SingleClick', 1, 'false')])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
records = store.records()
lock = target.parent / '.gpupdate-kde.lock'
lock.chmod(0o644)
marker.unlink()
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode != 0, done.stdout + done.stderr
assert marker.exists(), 'Independent plugin did not run'
assert b'SingleClick=false\n' in target.read_bytes()
assert store.records() == records
lock.chmod(0o600)
done = run_cli('--noupdate')
assert done.returncode == 0, done.stdout + done.stderr
assert target.read_bytes() == original
assert store.records() == {}
''')

    def test_failed_policy_acquisition_is_not_a_kde_withdrawal(self):
        self.run_program(r'''
write_policy(None, [(kde + '/kdeglobals/General', 'SingleClick', 1, 'false')])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
records = store.records()
policy = Path('/etc/dconf/db/policy').read_bytes()
(directory / 'Registry.pol.xml').write_text('<invalid-fixture')
done = run_cli('--nodomain')
assert done.returncode != 0, done.stdout + done.stderr
assert b'SingleClick=false\n' in target.read_bytes()
assert store.records() == records
assert Path('/etc/dconf/db/policy').read_bytes() == policy
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert target.read_bytes() == original
assert store.records() == {}
''')

    def test_legacy_assignment_preserves_other_entries_without_capturing_state(self):
        self.run_program(r'''
write_policy(None, [(kde + '/kdeglobals/General', 'SingleClick', 1, 'false')])
done = run_cli('--nodomain', '--registry-view=legacy')
assert done.returncode == 0, done.stdout + done.stderr
assert target.read_bytes() == original.replace(b'SingleClick=true', b'SingleClick=false')
assert OriginalStateStore().records() == {}
assert not Path('/var/lib/gpupdate/original-state').exists()
write_policy(None)
done = run_cli('--nodomain', '--registry-view=legacy')
assert done.returncode == 0, done.stdout + done.stderr
assert b'SingleClick=false\n' in target.read_bytes()
assert b'[KDE Action Restrictions]\n\n' in target.read_bytes()
assert b'Unrelated=keep\n' in target.read_bytes()
assert OriginalStateStore().records() == {}
''')

    def test_domain_value_ownership_does_not_promote_a_removed_local_lock(self):
        self.run_program(r'''
write_policy(None, [(kde + '/kdeglobals/General', 'SingleClick', 1, 'false'),
                    (locks, 'kdeglobals.General.SingleClick', 4, 1)])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
assert all(record['source'] == 'local' for record in store.records().values())
# The full domain snapshot owns the value, but not the independent lock.
# Model interruption after publication and before lifecycle preparation.
StorageWriter('policy').clear().write(with_assignment_manifest({
    settings: dict(flags, KdeApplier=0), kde + '/kdeglobals/General': {'SingleClick': 'false'}},
    source='domain', complete=True)).compile()
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert b'SingleClick=false\n' in target.read_bytes(), target.read_bytes()
assert b'[$i]' not in target.read_bytes()
assert not any(resource.startswith('kde:lock:') for resource in store.records())
assert store.records() and all(record['source'] == 'domain' for record in store.records().values())
config.write_text('[gpoa]\nbackend = local\nlocal-policy = /tmp/private-local-policy\n')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert target.read_bytes() == original
assert store.records() == {}
''')
