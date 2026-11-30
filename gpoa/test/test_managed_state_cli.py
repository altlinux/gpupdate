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

    def test_cached_snapshot_without_assignment_manifest_cannot_withdraw_a_policy(self):
        self.run_program('''
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
StorageWriter('policy').clear().write({settings: flags}).compile()
done = run_cli('--noupdate')
assert done.returncode != 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
assert 'control:example' in OriginalStateStore().records()
''')

    def test_cached_foreign_policy_fragment_does_not_add_an_assignment(self):
        self.run_program('''
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
Path('/etc/dconf/db/policy.d/foreign.ini').write_text('[' + control_branch + ']\\nexample="enabled"\\n')
subprocess.run(['/usr/bin/dconf', 'compile', '/etc/dconf/db/policy', '/etc/dconf/db/policy.d'], check=True)
done = run_cli('--noupdate')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert OriginalStateStore().records() == {}
''')

    def test_failed_first_observation_can_be_retried_without_changing_the_original(self):
        self.run_program('''
write_policy('enabled')
fault = Path('/tmp/fail-control-read'); fault.touch()
done = run_cli('--nodomain')
assert done.returncode != 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert marker.exists()
fault.unlink()
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
store = OriginalStateStore()
assert store.value(store.records()['control:example']).unpack() == 'disabled'
''')

    def test_pending_capture_cannot_be_bypassed_with_legacy_cached_apply(self):
        self.run_program('''
write_policy('enabled')
Path('/tmp/fail-control-read').touch()
done = run_cli('--nodomain')
assert done.returncode != 0, done.stdout + done.stderr
done = run_cli('--noupdate', '--registry-view=legacy')
assert done.returncode != 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
''')

    def test_legacy_branch_filter_publication_cannot_authorize_managed_absence(self):
        self.run_program('''
from unittest.mock import patch
sys.path[:0] = [str(source_root / 'gpoa'), str(source_root)]
from backend import save_dconf_without_previous
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage import branch_filter as selector
from gpoa_lib.storage.managed_scope import assignment_paths
Dconf_registry.global_registry_dict = {settings: flags}
Dconf_registry._branch_filter_metadata = {selector.SNAPSHOT: {'Branch': 'sisyphus'}}
with patch.object(selector, 'current_branch', return_value='sisyphus'):
    save_dconf_without_previous('fixture', True, strict=False, update_profile=False)
data = Dconf_registry.get_dictionary_from_dconf_file_db(strict=True)
try:
    assignment_paths(data, required=True)
except ValueError:
    pass
else:
    raise AssertionError('Legacy retrieval was promoted to a trusted complete snapshot')
''')
