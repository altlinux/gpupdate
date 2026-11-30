# GPOA - GPO Applier for Linux
# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path
import shutil
import tempfile
import unittest

from frontend.frontend_manager import apply_user_context
from gpoa_lib.applier_result import ApplierResult, ItemStatus

from gpoa_lib.test import test_storage_writer_native as native
from test.test_original_state_cli import CONTROL
from test.test_registry_profile_cli import BOOTSTRAP, FIXTURE, LOCAL_POLICY


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class ManagedStateCliTests(unittest.TestCase):
    def run_program(self, program, *, binds=()):
        with tempfile.TemporaryDirectory() as temporary:
            control = Path(temporary) / 'control'
            control.write_text(CONTROL)
            control.chmod(0o755)
            native.StorageWriterNativeTests.run_program(self,
                'from pathlib import Path\n' + BOOTSTRAP + FIXTURE + LOCAL_POLICY + '''
from gpoa_lib.storage.original_state import OriginalStateStore
control_branch = 'Software/BaseALT/Policies/Control'
config.write_text('[gpoa]\\nlocal-policy = /tmp/private-local-policy\\n')
Path('/tmp/control-state').write_text('disabled\\n')
flags['ControlApplier'] = 1
def write_policy(value, extra=()):
    root = ET.Element('PolFile', signature='PReg', version='1')
    values = [(settings, name, 4 if type(field) is int else 1, field)
              for name, field in flags.items()]
    if value is not None:
        values.append((control_branch, 'example', 1, value))
    values.extend(extra)
    for section, name, kind, field in values:
        entry = ET.SubElement(root, 'Entry', type=str(kind))
        ET.SubElement(entry, 'Key').text = section.replace('/', chr(92))
        ET.SubElement(entry, 'ValueName').text = name
        ET.SubElement(entry, 'Value').text = str(field)
    root.set('num_entries', str(len(values)))
    ET.ElementTree(root).write(directory / 'Registry.pol.xml', encoding='utf-8')
''' + program, binds=('--ro-bind', str(control), '/usr/sbin/control', *binds),
                runtime_profiles=True, as_root=True, private_state=True)

    def test_single_assignment_is_restored_and_stale_previous_cannot_repeat_it(self):
        self.run_program('''
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
store = OriginalStateStore()
assert store.value(store.records()['control:example']).unpack() == 'disabled'
assert not Path('/etc/dconf/db/default.d/gpupdate.ini').exists()
assert not Path('/etc/dconf/db/dirty_gpoa').exists()
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert store.records() == {}
assert control_branch not in json.loads(marker.read_text()), 'Restore input leaked into plugin assignments'
Path('/tmp/control-state').write_text('enabled\\n')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
assert store.records() == {}
''')

    def test_profile_only_control_is_not_applied_or_captured(self):
        self.run_program('''
StorageWriter('local').write({control_branch: {'example': 'enabled'}}).compile()
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert OriginalStateStore().records() == {}
assert marker.exists(), 'Independent plugin did not run'
''')

    def test_handler_without_gpo_work_does_not_clean_unrelated_outputs(self):
        self.run_program('''
cached = Path('/var/cache/gpupdate_scripts_cache/machine/unrelated')
cached.parent.mkdir(parents=True)
cached.write_text('not managed in this snapshot')
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert cached.read_text() == 'not managed in this snapshot'
''')
