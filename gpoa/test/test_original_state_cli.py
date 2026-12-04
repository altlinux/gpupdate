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

"""Complete CLI periods, with native dconf and a private control executable."""

import shutil
import unittest


CONTROL = '''#!/bin/sh
if [ ! -x "/etc/control.d/facilities/$1" ]; then
    echo "control: No such facility: $1" >&2
    exit 1
fi
state=/tmp/control-state
if [ -e "/tmp/control-state-$1" ]; then state="/tmp/control-state-$1"; fi
case "$2" in
list) echo 'disabled enabled';;
enabled|disabled)
    if [ -e /tmp/fail-control-write ]; then exit 1; fi
    if [ -e /tmp/ignore-control-write ]; then exit 0; fi
    echo "$2" > "$state";;
*) if [ -e /tmp/fail-control-read ]; then echo 'private fixture detail' >&2; exit 1; fi; cat "$state";;
esac
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class OriginalStateCliTests(unittest.TestCase):
    def run_program(self, program):
        from test.test_managed_state_cli import ManagedStateCliTests
        ManagedStateCliTests.run_program(self, program)

    def test_policy_mode_restores_private_state_without_default_layers(self):
        self.run_program('''
write_policy('enabled')
done = run_cli('--nodomain', '--registry-view=policy')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
write_policy(None)
done = run_cli('--nodomain', '--registry-view=policy')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert OriginalStateStore().records() == {}
''')

    def test_previous_policy_is_never_an_original_or_proof_of_ownership(self):
        self.run_program('''
StorageWriter('policy').write({control_branch: {'example': 'enabled'},
    'Previous/' + control_branch: {'example': 'enabled'}}).compile()
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
assert store.value(store.records()['control:example']).unpack() == 'disabled'
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
''')

    def test_control_alias_priority_keeps_profile_inputs_separate_from_os_original(self):
        self.run_program('''
StorageWriter('local').write({control_branch: {'dvd_rw-format': 'disabled'}}).compile()
before = Path('/etc/dconf/db/local').read_bytes()
write_policy(None, [(control_branch, 'dvd+rw-format', 1, 'enabled')])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
store = OriginalStateStore()
first = store.records()['control:dvd+rw-format']
assert store.value(first).unpack() == 'disabled'
write_policy(None, [(control_branch, 'dvd_rw-format', 1, 'enabled')])
Path('/tmp/fail-control-read').touch()
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert store.records()['control:dvd+rw-format']['capture_id'] == first['capture_id']
Path('/tmp/fail-control-read').unlink()
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert Path('/etc/dconf/db/local').read_bytes() == before
assert store.records() == {}
''')

    def test_disabled_assignment_observes_its_original_only_after_enablement(self):
        self.run_program('''
flags['ControlApplier'] = 0
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert OriginalStateStore().records() == {}
flags['ControlApplier'] = 1
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
assert store.value(store.records()['control:example']).unpack() == 'disabled'
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
''')

    def test_failed_restoration_is_retried_after_previous_is_gone(self):
        self.run_program('''
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
first = store.records()['control:example']
fault = Path('/tmp/fail-control-write'); fault.touch()
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode != 0, done.stdout + done.stderr
assert store.records()['control:example'] == first
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
fault.unlink()
done = run_cli('--noupdate')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert store.records() == {}
''')

    def test_reassignment_after_restoration_captures_a_new_original(self):
        self.run_program('''
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
first = store.records()['control:example']
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
Path('/tmp/control-state').write_text('enabled\\n')
write_policy('disabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
second = store.records()['control:example']
assert second['capture_id'] != first['capture_id']
assert store.value(second).unpack() == 'enabled'
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
''')

    def test_zero_exit_without_real_control_restoration_does_not_forget_state(self):
        self.run_program('''
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
Path('/tmp/ignore-control-write').touch()
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode != 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
assert 'control:example' in OriginalStateStore().records()
''')
