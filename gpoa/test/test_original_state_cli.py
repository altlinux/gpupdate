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

"""Full CLI cycles with a private control executable and native dconf."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest

from gpoa_lib.test import test_storage_writer_native as native
from test.test_registry_profile_cli import BOOTSTRAP, FIXTURE, LOCAL_POLICY


CONTROL = '''#!/bin/sh
case "$2" in
list) echo 'disabled enabled';;
enabled|disabled) echo "$2" > /tmp/control-state;;
*) if [ -e /tmp/fail-control-read ]; then exit 1; fi; cat /tmp/control-state;;
esac
'''


@unittest.skipUnless(os.geteuid() == 0 and shutil.which('bwrap') and shutil.which('dconf'),
                     'real root, bubblewrap and dconf are required')
class OriginalStateCliTests(unittest.TestCase):
    def run_program(self, program):
        with tempfile.TemporaryDirectory() as temporary:
            control = Path(temporary) / 'control'
            control.write_text(CONTROL)
            control.chmod(0o755)
            native.StorageWriterNativeTests.run_program(self,
                'from pathlib import Path\n' + BOOTSTRAP + FIXTURE + LOCAL_POLICY + '''
from gpoa_lib.storage.original_state import read_database
control_branch = 'Software/BaseALT/Policies/Control'
profile.write_text('system-db:policy\\nsystem-db:local\\nsystem-db:default\\n'
                  'system-db:local\\nsystem-db:policy\\n')
Path('/tmp/control-state').write_text('disabled\\n')
flags['ControlApplier'] = 1
def write_policy(with_control):
    root = ET.Element('PolFile', signature='PReg', version='1')
    values = [(settings, name, 4 if type(value) is int else 1, value)
              for name, value in flags.items()]
    if with_control:
        values.append((control_branch, 'example', 4, 1))
    for section, name, kind, value in values:
        entry = ET.SubElement(root, 'Entry', type=str(kind))
        ET.SubElement(entry, 'Key').text = section.replace('/', chr(92))
        ET.SubElement(entry, 'ValueName').text = name
        ET.SubElement(entry, 'Value').text = str(value)
    root.set('num_entries', str(len(values)))
    ET.ElementTree(root).write(directory / 'Registry.pol.xml', encoding='utf-8')
''' + program, binds=('--ro-bind', str(control), '/usr/sbin/control'))

    def test_profile_default_captures_applies_restores_and_policy_mode_excludes_default(self):
        self.run_program('''
config.write_text('[gpoa]\\nlocal-policy = /tmp/private-local-policy\\n')
write_policy(True)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
key = control_branch + '/example'
assert read_database('/etc/dconf/db/default')[key].unpack() == 'disabled'
assert key not in read_database('/etc/dconf/db/dirty_gpoa')
write_policy(False)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
Path('/tmp/control-state').write_text('enabled\\n')
done = run_cli('--nodomain', '--registry-view=policy')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
assert read_database('/etc/dconf/db/default')[key].unpack() == 'disabled'
''')

    def test_previous_management_is_dirty_not_an_active_restoration_input(self):
        self.run_program('''
StorageWriter('policy').write({control_branch: {'example': 'enabled'}}).compile()
write_policy(True)
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode == 0, done.stdout + done.stderr
key = control_branch + '/example'
assert key not in read_database('/etc/dconf/db/default')
assert read_database('/etc/dconf/db/dirty_gpoa')[key].unpack() == 'enabled'
write_policy(False)
Path('/tmp/control-state').write_text('disabled\\n')
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert key not in read_database('/etc/dconf/db/default')
''')

    def test_control_alias_priority_is_prepared_again_for_the_final_snapshot(self):
        self.run_program('''
StorageWriter('default').write({control_branch: {'dvd_rw-format': 'disabled'}}).compile()
before = read_database('/etc/dconf/db/default')[control_branch + '/dvd_rw-format']
write_policy(True)
tree = ET.parse(directory / 'Registry.pol.xml')
for entry in tree.getroot().findall('Entry'):
    if entry.findtext('ValueName') == 'example':
        entry.find('ValueName').text = 'dvd+rw-format'
tree.write(directory / 'Registry.pol.xml', encoding='utf-8')
Path('/tmp/fail-control-read').touch()
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
assert read_database('/etc/dconf/db/default')[control_branch + '/dvd_rw-format'].equal(before)
write_policy(False)
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert read_database('/etc/dconf/db/default')[control_branch + '/dvd_rw-format'].equal(before)
''')

    def test_failed_capture_does_not_apply_control_but_independent_late_plugin_runs(self):
        self.run_program('''
write_policy(True)
Path('/tmp/fail-control-read').touch()
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode != 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert marker.exists(), 'independent late plugin was incorrectly suppressed'
assert control_branch + '/example' not in read_database('/etc/dconf/db/default')
''')

    def test_retry_captures_a_previously_blocked_first_assignment(self):
        self.run_program('''
write_policy(True)
fault = Path('/tmp/fail-control-read')
fault.touch()
key = control_branch + '/example'
for _ in range(2):
    done = run_cli('--nodomain', '--registry-view=profile')
    assert done.returncode != 0 and 'Original-state capture failed' in done.stderr, done.stderr
    assert Path('/tmp/control-state').read_text().strip() == 'disabled'
    assert key not in read_database('/etc/dconf/db/dirty_gpoa')
done = run_cli('--noupdate', '--registry-view=legacy')
assert done.returncode != 0 and 'Original-state capture is pending' in done.stderr, done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
fault.unlink()
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
assert read_database('/etc/dconf/db/default')[key].unpack() == 'disabled'
write_policy(False)
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
''')

    def test_enabling_a_previous_assignment_captures_its_untouched_original(self):
        self.run_program('''
from gpoa_lib.storage.original_state import CAPTURE_PENDING, CAPTURE_PENDING_KEY
pending = CAPTURE_PENDING + '/' + CAPTURE_PENDING_KEY
key = control_branch + '/example'
config.write_text('[gpoa]\\nlocal-policy = /tmp/private-local-policy\\n')
flags['ControlApplier'] = 0
write_policy(True)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert key.casefold() in read_database('/etc/dconf/db/policy')[pending].unpack()
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
flags['ControlApplier'] = 1
write_policy(True)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert pending not in read_database('/etc/dconf/db/policy')
assert key not in read_database('/etc/dconf/db/dirty_gpoa')
assert read_database('/etc/dconf/db/default')[key].unpack() == 'disabled'
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
write_policy(False)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
''')
