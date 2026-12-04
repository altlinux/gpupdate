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

"""CLI lifecycle uses current GPO membership, OS observations and private state."""

import shutil
import textwrap
import unittest

from gpoa_lib.test import test_storage_writer_native as native


SETUP = '''
import os, json, subprocess
from pathlib import Path
from unittest.mock import Mock, patch
from gi.repository import GLib
from gpoa_lib.storage.original_state import OriginalStateStore, OriginalRequest
from gpoa_lib.storage.registry_profile import RegistryProfileView
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.frontend.original_state import OriginalCapture, BROWSERS, GSETTINGS, CONTROL
from gpoa_lib.applier_result import ApplierResult, ItemStatus
store = OriginalStateStore()
settings = 'Software/BaseALT/Policies/GPUpdate'
flags = dict.fromkeys(('FirefoxApplier', 'ThunderbirdApplier', 'ChromiumApplier',
    'YandexBrowserApplier', 'GSettingsApplier', 'GSettingsApplierUser', 'ControlApplier'), 0)
def view(data, *, contextual=False):
    StorageWriter('policy').clear().write(data).compile()
    Path('/etc/dconf/profile/system').write_text('system-db:policy\\n')
    Dconf_registry._gpt_read_flag = True
    Dconf_registry.global_registry_dict = data
    return RegistryProfileView(Dconf_registry, contextual=contextual, managed=data)
def schema():
    schemas = Path('/tmp/schemas'); schemas.mkdir()
    (schemas / 'fixture.gschema.xml').write_text(
        '<schemalist><schema id="org.example.Test" path="/fixture/">'
        '<key name="flag" type="b"><default>false</default></key>'
        '<key name="items" type="as"><default>[]</default></key>'
        '</schema></schemalist>')
    subprocess.run(['/usr/bin/glib-compile-schemas', str(schemas)], check=True)
    os.environ['GSETTINGS_SCHEMA_DIR'] = str(schemas)
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class OriginalCaptureTests(unittest.TestCase):
    def run_program(self, program):
        native.StorageWriterNativeTests.run_program(self, SETUP + textwrap.dedent(program), private_state=True)

    def test_control_reads_actual_state_once_not_the_desired_policy(self):
        self.run_program('''
            flags['ControlApplier'] = 1
            selected = view({settings: flags, CONTROL: {'example': 'policy'}})
            with patch('gpoa_lib.frontend.original_state.read_control', return_value=GLib.Variant('s', 'original')) as read:
                assert OriginalCapture(selected, store).capture() == {}
                assert OriginalCapture(selected, store).capture() == {}
                read.assert_called_once_with('example')
            assert store.value(store.records()['control:example']).unpack() == 'original'
            restored = view({settings: flags})
            assert OriginalCapture(restored, store).capture() == {}
            assert restored.get_key_value(CONTROL + '/example') == 'original'
        ''')

    def test_disabled_control_stays_pending_until_enabled(self):
        self.run_program('''
            pending = (CONTROL + '/example').casefold()
            with patch('gpoa_lib.frontend.original_state.read_control', return_value=GLib.Variant('s', 'actual')) as read:
                capture = OriginalCapture(view({settings: flags, CONTROL: {'example': 'requested'}}), store)
                assert capture.capture() == {}
                assert capture.completed_pending([pending]) == set()
                read.assert_not_called()
                flags['ControlApplier'] = 1
                capture = OriginalCapture(view({settings: flags, CONTROL: {'example': 'requested'}}), store)
                assert capture.capture() == {}
                assert capture.completed_pending([pending]) == {pending}
                read.assert_called_once_with('example')
        ''')

    def test_numeric_control_original_is_a_literal_not_a_state_index(self):
        self.run_program('''
            from gpoa_lib.frontend.original_state import read_control
            from gpoa_lib.frontend.control_applier import control_applier
            actions = []
            def command(self, action=None, **options):
                if action == 'list': return b'1 2\\n', ''
                if action is None: return b'1\\n', ''
                actions.append(action)
                return b'', ''
            flags['ControlApplier'] = 1
            with patch('gpoa_lib.frontend.appliers.control.control._run_control', command):
                original = read_control('example')
                store.capture([OriginalRequest(CONTROL + '/example', 'control:example', lambda: original)])
                selected = view({settings: flags})
                capture = OriginalCapture(selected, store)
                assert capture.capture() == {}
                result = control_applier(selected).apply()
                assert result.status == 'applied', result
                assert actions == ['1'], actions
        ''')

    def test_ambiguous_control_aliases_are_blocked_before_observation(self):
        self.run_program('''
            flags['ControlApplier'] = 1
            selected = view({settings: flags, CONTROL: {'dvd_rw-format': 0, 'dvd+rw-format': 1}}, contextual=True)
            with patch('gpoa_lib.frontend.original_state.read_control', side_effect=AssertionError('ambiguous read')):
                failures = OriginalCapture(selected, store).capture()
            assert set(failures) == {'control'}, failures
            assert store.records() == {}
        ''')

    def test_capture_error_excludes_private_diagnostics_and_can_retry(self):
        self.run_program('''
            flags['ControlApplier'] = 1
            selected = view({settings: flags, CONTROL: {'example': 1}})
            with patch('gpoa_lib.frontend.original_state.read_control', side_effect=OSError('secret original')):
                failures = OriginalCapture(selected, store).capture()
            assert set(failures) == {'control'}
            assert 'secret' not in failures['control']
            assert store.records() == {}
            with patch('gpoa_lib.frontend.original_state.read_control', return_value=GLib.Variant('s', 'actual')):
                assert OriginalCapture(view({settings: flags, CONTROL: {'example': 1}}), store).capture() == {}
        ''')

    def test_missing_controls_preserve_one_observation_and_one_atomic_capture_of_available_resources(self):
        self.run_program('''
            from collections import Counter
            from gpoa_lib.frontend.appliers.control import ControlUnavailableError
            from gpoa_lib.frontend.control_applier import control_applier
            flags['ControlApplier'] = 1
            values = {'example': 'enabled', 'missing-one': 'enabled', 'missing-two': 'enabled'}
            selected = view({settings: flags, CONTROL: values})
            store.capture([])
            calls = []
            def read(name):
                calls.append(name)
                if name.startswith('missing-'):
                    raise ControlUnavailableError('private backend detail', facility=name,
                        action='list', returncode=1)
                return GLib.Variant('s', 'disabled')
            with patch('gpoa_lib.frontend.original_state.read_control', side_effect=read):
                with patch.object(store, '_write', wraps=store._write) as publish, \\
                        patch.object(store, 'capture', wraps=store.capture) as transaction:
                    capture = OriginalCapture(selected, store)
                    assert capture.capture() == {}
                    assert publish.call_count == 1, publish.call_count
                    assert transaction.call_count == 1, transaction.call_count
            assert Counter(calls) == Counter(values.keys()), calls
            assert set(store.records()) == {'control:example'}
            assert store.value(store.records()['control:example']).unpack() == 'disabled'
            pending = [(CONTROL + '/' + name).casefold() for name in values]
            assert capture.completed_pending(pending) == {(CONTROL + '/example').casefold()}
            assert capture.unavailable_controls == {'control:missing-one', 'control:missing-two'}
            assert selected.get_policy_data()[CONTROL] == values
            def command(self, action=None, **options):
                assert self.control_name == 'example', self.control_name
                return (b'disabled enabled\\n', '') if action == 'list' else (b'', '')
            with patch('gpoa_lib.frontend.appliers.control.control._run_control', command):
                result = control_applier(selected).apply()
            assert result.status == 'applied', result
            assert result.applied_count == 1 and result.skipped_count == 2
            assert all('private' not in item.detail for item in result.items)
        ''')

    def test_hard_control_error_after_missing_resources_keeps_the_capture_batch_unpublished(self):
        self.run_program('''
            from gpoa_lib.frontend.appliers.control import ControlUnavailableError
            from gpoa_lib.frontend.original_state import ControlObservationError
            flags['ControlApplier'] = 1
            selected = view({settings: flags, CONTROL: {'example': 1, 'missing': 1, 'broken': 1}})
            store.capture([])
            before = store.path.read_bytes()
            def read(name):
                if name == 'missing':
                    raise ControlUnavailableError('private missing detail', facility=name,
                        action='list', returncode=1)
                if name == 'broken':
                    raise ControlObservationError(name, 'status', 'failed (exit code 1)')
                return GLib.Variant('s', 'disabled')
            with patch('gpoa_lib.frontend.original_state.read_control', side_effect=read):
                with patch.object(store, '_write', wraps=store._write) as publish:
                    capture = OriginalCapture(selected, store)
                    failures = capture.capture()
                    publish.assert_not_called()
            assert set(failures) == {'control'}, failures
            assert 'broken status' in failures['control'] and 'exit code 1' in failures['control'], failures
            assert store.records() == {}
            assert store.path.read_bytes() == before
            assert capture.completed_pending([(CONTROL + '/example').casefold()]) == set()
        ''')

    def test_installation_after_preparation_cannot_apply_a_control_without_its_original(self):
        self.run_program('''
            from gpoa_lib.frontend.appliers.control import ControlUnavailableError
            from gpoa_lib.frontend.control_applier import control_applier
            flags['ControlApplier'] = 1
            selected = view({settings: flags, CONTROL: {'missing': 1}})
            missing = ControlUnavailableError('not installed', facility='missing', action='list', returncode=1)
            with patch('gpoa_lib.frontend.original_state.read_control', side_effect=missing):
                capture = OriginalCapture(selected, store)
                assert capture.capture() == {}
            with patch('gpoa_lib.frontend.control_applier.control', side_effect=AssertionError('uncaptured write')):
                result = control_applier(selected).apply()
            assert result.status == 'skipped' and result.skipped_count == 1, result
            assert store.records() == {}
            assert capture.completed_pending([(CONTROL + '/missing').casefold()]) == set()
        ''')

    def test_partial_local_snapshot_does_not_restore_domain_resources_even_from_cache(self):
        self.run_program('''
            flags['ControlApplier'] = 1
            record = store.capture([OriginalRequest(CONTROL + '/example', 'control:example',
                                   lambda: GLib.Variant('s', 'actual'))], source='domain')[0]
            selected = view({settings: flags})
            capture = OriginalCapture(selected, store, source='local', complete=False)
            assert capture.capture() == {}
            assert not capture.restorations
            assert selected.get_key_value(CONTROL + '/example') is None
            assert store.records()['control:example'] == record
            full = OriginalCapture(view({settings: flags}), store, source='domain', complete=True)
            assert full.capture() == {}
            assert set(full.restorations) == {'control:example'}
        ''')

    def test_browser_spelling_change_restores_both_exact_keys_and_upgrades_old_identity(self):
        self.run_program('''
            from gpoa_lib.frontend.firefox_applier import firefox_applier
            import json
            flags['FirefoxApplier'] = 1
            branch = 'Software/Policies/Mozilla/Firefox'
            target = Path('/tmp/policies.json')
            target.write_text(json.dumps({'policies': {'ExamplePolicy': True, 'Neighbor': 'keep'}}))
            definition = ('FirefoxApplier', branch, ((str(target), ''),))
            with patch.dict(BROWSERS, firefox=definition), patch.object(
                    firefox_applier, '_firefox_applier__firefox_policies', '/tmp'):
                old = store.capture([OriginalRequest(branch + '/ExamplePolicy',
                    'browser:firefox:examplepolicy', lambda: GLib.Variant('(ss)', ('gpoa-json-v1', 'true')))])[0]
                for rows in ({'ExamplePolicy': 0}, {'examplepolicy': 1}, {}):
                    selected = view({settings: flags, branch: rows})
                    capture = OriginalCapture(selected, store)
                    assert capture.capture() == {}, capture.failures
                    if rows == {'ExamplePolicy': 0}:
                        assert store.records()['browser:firefox:ExamplePolicy']['capture_id'] == old['capture_id']
                    result = firefox_applier(selected, 'fixture').apply()
                    assert not result.failed_count, result.to_dict()
                    capture.finish([result])
            assert json.loads(target.read_text()) == {'policies': {'ExamplePolicy': True, 'Neighbor': 'keep'}}
            assert store.records() == {}
        ''')

    def test_browser_scope_does_not_capture_or_publish_an_unassigned_case_variant(self):
        self.run_program('''
            from gpoa_lib.frontend.firefox_applier import firefox_applier
            from gpoa_lib.storage.managed_scope import with_assignment_manifest
            flags['FirefoxApplier'] = 1
            branch = 'Software/Policies/Mozilla/Firefox'
            target = Path('/tmp/policies.json')
            target.write_text('{' + '"policies":{"ExamplePolicy":true,"examplepolicy":"foreign"}}')
            accepted = with_assignment_manifest({settings: flags, branch: {'ExamplePolicy': 0}})
            StorageWriter('policy').write(accepted).compile()
            StorageWriter('local').write({branch: {'examplepolicy': 1}}).compile()
            Path('/etc/dconf/profile/system').write_text('system-db:policy\\nsystem-db:local\\n')
            selected = RegistryProfileView(Dconf_registry, contextual=True, managed=accepted)
            with patch.dict(BROWSERS, firefox=('FirefoxApplier', branch, ((str(target), ''),))), patch.object(
                    firefox_applier, '_firefox_applier__firefox_policies', '/tmp'):
                capture = OriginalCapture(selected, store)
                assert capture.capture() == {}, capture.failures
                assert set(store.records()) == {'browser:firefox:ExamplePolicy'}, store.records()
                result = firefox_applier(selected, 'fixture').apply()
                assert not result.failed_count, result.to_dict()
            assert json.loads(target.read_text()) == {'policies': {'ExamplePolicy': False, 'examplepolicy': 'foreign'}}
        ''')

    def test_browser_captures_only_owned_objects_with_exact_json_types(self):
        self.run_program('''
            flag, branch, _ = BROWSERS['firefox']
            flags[flag] = 1
            target = Path('/tmp/browser.json')
            target.write_text(json.dumps({'policies': {'Local': '007', 'Change': {'nested': [False, None]}}}))
            with patch.dict(BROWSERS, {'firefox': (flag, branch, ((str(target), ''),))}):
                selected = view({settings: flags, branch: {'Change': 0, 'New': 1}})
                assert OriginalCapture(selected, store).capture() == {}
                assert set(store.records()) == {'browser:firefox:Change', 'browser:firefox:New'}
                saved = store.value(store.records()['browser:firefox:Change']).unpack()
                assert saved[0] == 'gpoa-json-v1' and json.loads(saved[1]) == {'nested': [False, None]}
                assert store.records()['browser:firefox:New']['status'] == 'absent'
                original = dict(store.records())
                target.write_text('{malformed')
                assert OriginalCapture(view({settings: flags, branch: {'Change': 1, 'New': 0}}), store).capture() == {}
                assert store.records() == original
        ''')

    def test_invalid_browser_original_can_be_repaired_before_first_capture(self):
        self.run_program('''
            flag, branch, _ = BROWSERS['firefox']
            flags[flag] = 1
            target = Path('/tmp/browser.json')
            with patch.dict(BROWSERS, {'firefox': (flag, branch, ((str(target), ''),))}):
                for invalid in ('{broken', '[]', '{"policies":{"Bad/Key":true}}', '{"policies":{"Local":NaN}}'):
                    target.write_text(invalid)
                    failures = OriginalCapture(view({settings: flags, branch: {'Change': 1}}), store).capture()
                    assert set(failures) == {'firefox'}, failures
                    assert store.records() == {}
                target.write_text('{"policies":{"Change":true}}')
                assert OriginalCapture(view({settings: flags, branch: {'Change': 1}}), store).capture() == {}
                assert store.records()['browser:firefox:Change']['status'] == 'saved'
        ''')

    def test_user_absence_is_not_the_machine_default(self):
        self.run_program('''
            schema()
            uid = os.geteuid() or 65534
            user_store = OriginalStateStore(uid)
            flags['GSettingsApplierUser'] = 1
            with patch('gpoa_lib.frontend.original_state.read_gsetting', return_value=None) as reader:
                capture = OriginalCapture(view({settings: flags, GSETTINGS: {'org.example.Test.flag': 1}}), user_store, uid=uid)
                assert capture.capture() == {}
                reader.assert_called_once_with('org.example.Test', 'flag', uid)
                assert capture.user_resets() == ()
            assert user_store.records()['gsettings:org.example.test:flag']['status'] == 'absent'
            restore = OriginalCapture(view({settings: flags}), user_store, uid=uid)
            assert restore.capture() == {}
            assert restore.user_resets() == (('org.example.Test', 'flag'),)
        ''')

    def test_user_capture_ignores_unavailable_policy_keys_without_observation(self):
        self.run_program('''
            flags['GSettingsApplierUser'] = 1
            uid = os.geteuid() or 65534
            user_store = OriginalStateStore(uid)
            with patch('gpoa_lib.frontend.original_state.read_gsetting', side_effect=AssertionError('unavailable read')):
                capture = OriginalCapture(view({settings: flags, GSETTINGS: {'org.example.Unavailable.flag': 1}}), user_store, uid=uid)
                assert capture.capture() == {}
            assert user_store.records() == {}
        ''')

    def test_unavailable_restore_schema_keeps_its_state_for_retry(self):
        self.run_program('''
            flags['GSettingsApplierUser'] = 1
            uid = os.geteuid() or 65534
            user_store = OriginalStateStore(uid)
            user_store.capture([OriginalRequest(GSETTINGS + '/org.example.Missing.flag',
                'gsettings:org.example.missing:flag', lambda: None)])
            capture = OriginalCapture(view({settings: flags}), user_store, uid=uid)
            assert set(capture.capture()) == {'gsettings'}
            capture.finish([ApplierResult.applied('gsettings_user')])
            assert 'gsettings:org.example.missing:flag' in user_store.records()
        ''')

    def test_native_machine_reader_keeps_schema_types(self):
        self.run_program('''
            from gpoa_lib.frontend.original_state import read_gsetting
            schema()
            view({settings: flags})
            assert read_gsetting('org.example.Test', 'items').equal(GLib.Variant('as', []))
            assert read_gsetting('org.example.Test', 'flag').equal(GLib.Variant('b', False))
        ''')

    def test_user_original_does_not_inherit_the_administrators_gsettings_source(self):
        self.run_program('''
            from gpoa_lib.frontend.original_state import read_gsetting
            from types import SimpleNamespace
            os.environ.update(GSETTINGS_BACKEND='memory', DCONF_PROFILE='system',
                              GSETTINGS_SCHEMA_DIR='/administrator/schemas', XDG_DATA_DIRS='/administrator/data')
            uid = os.geteuid() or 65534
            with patch('gpoa_lib.frontend.original_state.subprocess.run', return_value=SimpleNamespace(
                    stderr='', stdout='{"supported":true,"literal":null}')) as command:
                assert read_gsetting('org.example.Test', 'flag', uid) is None
            env = command.call_args.kwargs['env']
            assert not {'GSETTINGS_BACKEND', 'DCONF_PROFILE', 'GSETTINGS_SCHEMA_DIR', 'XDG_DATA_DIRS'} & env.keys(), env
            assert env['XDG_CONFIG_HOME'] == str(Path(env['HOME']) / '.config')
        ''')
