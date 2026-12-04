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

from pathlib import Path
import shutil
import tempfile
import unittest

from frontend.frontend_manager import apply_user_context
from gpoa_lib.applier_result import ApplierResult, ItemStatus

from gpoa_lib.test import test_storage_writer_native as native
from test.test_original_state_cli import CONTROL
from test.test_registry_profile_cli import BOOTSTRAP, FIXTURE, LOCAL_POLICY


class UserContextResultsTests(unittest.TestCase):
    def test_child_returns_resource_results_as_well_as_preference_markers(self):
        import json
        class Applier:
            def user_context_apply(self):
                return ApplierResult.applied('gsettings_user', [
                    ItemStatus('gsettings:org.example.test:text', 'restore', 'success')])
        payload = json.loads(json.dumps(apply_user_context({'gsettings': Applier()})))
        self.assertEqual(payload['markers'], [])
        self.assertEqual(payload['results'][0]['items'], [
            {'key': 'gsettings:org.example.test:text', 'action': 'restore',
             'result': 'success', 'detail': ''}])


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class ManagedStateCliTests(unittest.TestCase):
    def run_program(self, program, *, binds=()):
        with tempfile.TemporaryDirectory() as temporary:
            control = Path(temporary) / 'control'
            control.write_text(CONTROL)
            control.chmod(0o755)
            facilities = Path(temporary) / 'control.d/facilities'
            facilities.mkdir(parents=True)
            for name in ('example', 'dvd+rw-format'):
                facility = facilities / name
                facility.write_text('#!/bin/sh\nexit 0\n')
                facility.chmod(0o755)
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
''' + program, binds=('--ro-bind', str(control), '/usr/sbin/control',
                      '--bind', str(facilities.parent), '/etc/control.d', *binds),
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

    def test_missing_control_remains_pending_until_installation_without_blocking_available_work(self):
        self.run_program(r'''
from gpoa_lib.storage.original_state import read_database, CAPTURE_PENDING, CAPTURE_PENDING_KEY
missing = (control_branch + '/missing').casefold()
Path('/tmp/control-state-missing').write_text('disabled\n')
write_policy('enabled', [(control_branch, 'missing', 1, 'enabled')])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
first = store.records()['control:example']
assert set(store.records()) == {'control:example'}
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
assert Path('/tmp/control-state-missing').read_text().strip() == 'disabled'
pending = read_database('/etc/dconf/db/policy')[CAPTURE_PENDING + '/' + CAPTURE_PENDING_KEY].unpack()
assert pending == [missing], pending
assert json.loads(marker.read_text())[control_branch]['missing'] == 'enabled'
done = run_cli('--noupdate', '--registry-view=legacy')
assert done.returncode != 0, done.stdout + done.stderr
facility = Path('/etc/control.d/facilities/missing')
facility.write_text('#!/bin/sh\nexit 0\n'); facility.chmod(0o755)
done = run_cli('--noupdate')
assert done.returncode == 0, done.stdout + done.stderr
assert store.records()['control:example'] == first
assert store.value(store.records()['control:missing']).unpack() == 'disabled'
assert Path('/tmp/control-state-missing').read_text().strip() == 'enabled'
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert Path('/tmp/control-state-missing').read_text().strip() == 'disabled'
assert store.records() == {}
''')

    def test_all_missing_controls_skip_without_creating_absent_originals_or_hiding_pending_capture(self):
        self.run_program(r'''
from gpoa_lib.storage.original_state import read_database, CAPTURE_PENDING, CAPTURE_PENDING_KEY
write_policy(None, [(control_branch, 'missing', 1, 'enabled')])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert OriginalStateStore().records() == {}
assert marker.exists()
pending = read_database('/etc/dconf/db/policy')[CAPTURE_PENDING + '/' + CAPTURE_PENDING_KEY].unpack()
assert pending == [(control_branch + '/missing').casefold()], pending
done = run_cli('--noupdate', '--registry-view=legacy')
assert done.returncode != 0, done.stdout + done.stderr
assert 'capture is pending' in done.stderr, done.stderr
''')

    def test_uninstalled_control_restore_retains_its_original_and_does_not_block_current_controls(self):
        self.run_program(r'''
facility = Path('/etc/control.d/facilities/missing')
facility.write_text('#!/bin/sh\nexit 0\n'); facility.chmod(0o755)
Path('/tmp/control-state-missing').write_text('disabled\n')
write_policy(None, [(control_branch, 'missing', 1, 'enabled')])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
original = store.records()['control:missing']
facility.unlink()
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode != 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
assert Path('/tmp/control-state-missing').read_text().strip() == 'enabled'
assert store.records()['control:missing'] == original
facility.write_text('#!/bin/sh\nexit 0\n'); facility.chmod(0o755)
done = run_cli('--noupdate')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
assert Path('/tmp/control-state-missing').read_text().strip() == 'disabled'
assert set(store.records()) == {'control:example'}
''')

    def test_control_capture_failure_names_the_facility_and_operation_without_private_stderr(self):
        self.run_program(r'''
write_policy('enabled')
Path('/tmp/fail-control-read').touch()
done = run_cli('--nodomain')
assert done.returncode != 0, done.stdout + done.stderr
assert 'example' in done.stderr and 'status' in done.stderr and 'exit code 1' in done.stderr, done.stderr
assert 'private fixture detail' not in done.stderr, done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert OriginalStateStore().records() == {}
''')

    def test_nonexecutable_control_is_a_capture_error_not_an_uninstalled_facility_skip(self):
        self.run_program(r'''
Path('/etc/control.d/facilities/example').chmod(0o644)
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode != 0, done.stdout + done.stderr
assert 'example list' in done.stderr and 'exit code 1' in done.stderr, done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert OriginalStateStore().records() == {}
assert marker.exists()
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

    def test_partial_refresh_recovers_domain_ownership_from_an_interrupted_cache(self):
        self.run_program('''
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
original = store.records()['control:example']
assert original['source'] == 'local'
# Model interruption after accepting a full domain snapshot, before state preparation.
StorageWriter('policy').clear().write(with_assignment_manifest({
    settings: dict(flags, ControlApplier=0), control_branch: {'example': 'enabled'}},
    source='domain', complete=True)).compile()
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'enabled'
assert store.records() == {'control:example': dict(original, source='domain')}
done = run_cli('--noupdate')
assert done.returncode == 0, done.stdout + done.stderr
assert store.records() == {'control:example': dict(original, source='domain')}
# A configured local backend is complete and may end the same period.
config.write_text('[gpoa]\\nbackend = local\\nlocal-policy = /tmp/private-local-policy\\n')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert store.records() == {}
''')

    def test_partial_refresh_does_not_infer_prior_ownership_from_untrusted_cache(self):
        self.run_program('''
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
before = store.path.read_bytes()
write_policy(None)
for kind in ('missing-manifest', 'invalid-manifest', 'corrupt-database'):
    data = {settings: flags}
    if kind == 'invalid-manifest':
        data['GPUpdate/ManagedAssignments'] = {'Version': 0}
    StorageWriter('policy').clear().write(data).compile()
    policy = Path('/etc/dconf/db/policy')
    if kind == 'corrupt-database':
        policy.write_bytes(b'not a GVDB database')
    cached = policy.read_bytes()
    done = run_cli('--nodomain')
    assert done.returncode != 0, (kind, done.stdout, done.stderr)
    assert 'refresh complete policy' in done.stderr, done.stderr
    assert store.path.read_bytes() == before
    assert policy.read_bytes() == cached
    assert Path('/tmp/control-state').read_text().strip() == 'enabled'
# A complete accepted refresh can repair the cache and establish absence.
config.write_text('[gpoa]\\nbackend = local\\nlocal-policy = /tmp/private-local-policy\\n')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert Path('/tmp/control-state').read_text().strip() == 'disabled'
assert store.records() == {}
''')

    def test_foreign_cached_fragment_cannot_promote_local_ownership_to_domain(self):
        self.run_program('''
write_policy('enabled')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
StorageWriter('policy').clear().write(with_assignment_manifest({settings: flags},
    source='domain', complete=True)).compile()
Path('/etc/dconf/db/policy.d/foreign.ini').write_text('[' + control_branch + ']\\nexample="enabled"\\n')
StorageWriter('policy').compile()
write_policy(None)
done = run_cli('--nodomain')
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

    def test_machine_gsettings_restores_absence_and_preserves_other_override_keys(self):
        with tempfile.TemporaryDirectory() as schemas:
            self.run_program('''
from gi.repository import Gio
schemas = Path('/usr/share/glib-2.0/schemas')
(schemas / 'fixture.gschema.xml').write_text(
    '<schemalist><schema id="org.example.Test" path="/fixture/">'
    '<key name="text" type="s"><default>"factory"</default></key>'
    '<key name="untouched" type="s"><default>"factory"</default></key>'
    '</schema></schemalist>')
subprocess.run(['/usr/bin/glib-compile-schemas', '--strict', str(schemas)], check=True)
override = schemas / 'zzz_policy.gschema.override'
override.write_text('[org.example.Test]\\nuntouched="foreign"\\n')
legacy = schemas / '0_policy.gschema.override'
legacy.write_text('[org.example.Test]\\ntext="legacy"\\n')
legacy_before = legacy.read_bytes()
flags['ControlApplier'] = 0
flags['GSettingsApplier'] = 1
write_policy(None)
tree = ET.parse(directory / 'Registry.pol.xml')
entry = ET.SubElement(tree.getroot(), 'Entry', type='1')
ET.SubElement(entry, 'Key').text = 'Software/BaseALT/Policies/gsettings'.replace('/', chr(92))
ET.SubElement(entry, 'ValueName').text = 'org.example.Test.text'
ET.SubElement(entry, 'Value').text = 'managed'
tree.getroot().set('num_entries', str(len(tree.getroot())))
tree.write(directory / 'Registry.pol.xml', encoding='utf-8')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert 'untouched' in override.read_text(), override.read_text()
assert 'managed' in override.read_text(), override.read_text()
assert legacy.exists() and legacy.read_bytes() == legacy_before, 'An independent override was removed'
assert 'gsettings:org.example.test:text' in OriginalStateStore().records()
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert 'untouched' in override.read_text(), override.read_text()
assert 'text =' not in override.read_text(), override.read_text()
assert OriginalStateStore().records() == {}
source = Gio.SettingsSchemaSource.new_from_directory(str(schemas), None, False)
assert source.lookup('org.example.Test', False).get_key('text').get_default_value().unpack() == 'legacy'
''', binds=('--bind', schemas, '/usr/share/glib-2.0/schemas'))

    def test_browser_restore_updates_only_owned_objects_and_keeps_later_neighbour_edits(self):
        for handler, flag, branch, parent, wrapped in (
                ('firefox', 'FirefoxApplier', 'Software/Policies/Mozilla/Firefox', '/etc/firefox', True),
                ('thunderbird', 'ThunderbirdApplier', 'Software/Policies/Mozilla/Thunderbird', '/etc/thunderbird', True),
                ('chromium', 'ChromiumApplier', 'Software/Policies/Google/Chrome', '/etc/chromium', False),
                ('yandex_browser', 'YandexBrowserApplier', 'Software/Policies/YandexBrowser', '/etc/opt/yandex', False)):
            with self.subTest(handler=handler), tempfile.TemporaryDirectory() as files:
                self.run_program('''
handler, flag, browser_branch, parent, wrapped = ''' + repr((handler, flag, branch, parent, wrapped)) + '''
target = Path(parent) / ('policies/policies.json' if wrapped else
    'browser/policies/managed/policies.json' if handler == 'yandex_browser' else
    'policies/managed/policies.json')
target.parent.mkdir(parents=True)
def write_json(data):
    target.write_text(json.dumps({'policies': data} if wrapped else data))
def read_json():
    document = json.loads(target.read_text())
    return document['policies'] if wrapped else document
write_json({'Change': {'nested': [False, None, 42]}, 'Keep': '007'})
flags['ControlApplier'] = 0
flags[flag] = 1
write_policy(None, [(browser_branch, 'Change', 4, 0), (browser_branch, 'New', 4, 1)])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert read_json() == {'Change': False, 'New': True, 'Keep': '007'}, read_json()
assert len(OriginalStateStore().records()) == 2
actual = read_json(); actual.update(Keep='later edit', Later=['foreign'])
write_json(actual)
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert read_json() == {'Change': {'nested': [False, None, 42]}, 'Keep': 'later edit',
                       'Later': ['foreign']}, read_json()
assert OriginalStateStore().records() == {}
''', binds=('--bind', files, parent))

    def test_machine_absence_restore_retries_after_state_acknowledgement_failure(self):
        with tempfile.TemporaryDirectory() as schemas:
            self.run_program('''
schemas = Path('/usr/share/glib-2.0/schemas')
(schemas / 'fixture.gschema.xml').write_text(
    '<schemalist><schema id="org.example.Test" path="/fixture/">'
    '<key name="text" type="s"><default>"factory"</default></key>'
    '</schema></schemalist>')
subprocess.run(['/usr/bin/glib-compile-schemas', '--strict', str(schemas)], check=True)
flags.update(ControlApplier=0, GSettingsApplier=1)
write_policy(None, [('Software/BaseALT/Policies/gsettings', 'org.example.Test.text', 1, 'managed')])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
store = OriginalStateStore()
original = store.records()['gsettings:org.example.test:text']
CLI_IN_NAMESPACE = CLI_IN_NAMESPACE.replace('with patch.object(Path,', """
replace = os.replace
def fail_state_acknowledgement(source, target):
    if (Path(target) == Path('/var/lib/gpupdate/original-state/machine/state.gvdb')
            and Path('/tmp/fail-state-acknowledgement').exists()):
        raise OSError('injected state publication failure')
    return replace(source, target)
os.replace = fail_state_acknowledgement
with patch.object(Path,""")
def run_cli(*arguments):
    return subprocess.run([sys.executable, '-B', '-c', CLI_IN_NAMESPACE, str(cli), *arguments],
        env=env, capture_output=True, text=True, timeout=15)
fault = Path('/tmp/fail-state-acknowledgement'); fault.touch()
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode != 0, done.stdout + done.stderr
override = schemas / 'zzz_policy.gschema.override'
assert override.read_text().strip() == ''
assert store.records() == {'gsettings:org.example.test:text': original}
fault.unlink()
done = run_cli('--noupdate')
assert done.returncode == 0, done.stdout + done.stderr
assert override.read_text().strip() == ''
assert store.records() == {}
''', binds=('--bind', schemas, '/usr/share/glib-2.0/schemas'))

    def test_partial_local_gsettings_pass_preserves_domain_state_and_lock(self):
        with tempfile.TemporaryDirectory() as schemas:
            self.run_program('''
from gi.repository import GLib
from gpoa_lib.storage.original_state import OriginalRequest
schemas = Path('/usr/share/glib-2.0/schemas')
(schemas / 'fixture.gschema.xml').write_text(
    '<schemalist><schema id="org.example.Test" path="/fixture/">'
    '<key name="domain" type="s"><default>"factory"</default></key>'
    '<key name="local" type="s"><default>"factory"</default></key>'
    '</schema></schemalist>')
subprocess.run(['/usr/bin/glib-compile-schemas', str(schemas)], check=True)
override = schemas / 'zzz_policy.gschema.override'
override.write_text('[org.example.Test]\\ndomain="domain-policy"\\n')
locks = Path('/etc/dconf/db/policy.d/locks/policy')
locks.parent.mkdir(parents=True, exist_ok=True)
locks.write_text('/fixture/domain\\n')
store = OriginalStateStore()
domain = store.capture([OriginalRequest('Software/BaseALT/Policies/gsettings/org.example.Test.domain',
    'gsettings:org.example.test:domain', lambda: GLib.Variant('(bssb)', (False, '', '', False)))],
    source='domain')[0]
flags.update(ControlApplier=0, GSettingsApplier=1)
write_policy(None, [('Software/BaseALT/Policies/gsettings', 'org.example.Test.local', 1, 'local-policy')])
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert '/fixture/domain' in locks.read_text().splitlines(), locks.read_text()
assert 'domain-policy' in override.read_text(), override.read_text()
write_policy(None)
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert '/fixture/domain' in locks.read_text().splitlines(), locks.read_text()
assert store.records() == {'gsettings:org.example.test:domain': domain}, store.records()
''', binds=('--bind', schemas, '/usr/share/glib-2.0/schemas'))
