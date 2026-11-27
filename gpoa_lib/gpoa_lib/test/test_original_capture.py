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

"""Capture actual OS state; dirty and disabled resources cannot become defaults."""

import shutil
import os
import textwrap
import unittest

from gpoa_lib.test import test_storage_writer_native as native


SETUP = '''
from pathlib import Path
from unittest.mock import patch
from gi.repository import GLib
from gpoa_lib.storage.original_state import OriginalStateStore, read_database
from gpoa_lib.storage.registry_profile import RegistryProfileView
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.frontend.original_state import OriginalCapture, BROWSERS, GSETTINGS
store = OriginalStateStore()
store.remember_previous({})
settings = 'Software/BaseALT/Policies/GPUpdate'
flags = dict.fromkeys(('FirefoxApplier', 'ThunderbirdApplier', 'ChromiumApplier',
    'YandexBrowserApplier', 'GSettingsApplier', 'GSettingsApplierUser', 'ControlApplier'), 0)
def view(data):
    StorageWriter('policy').clear().write(data).compile()
    Path('/etc/dconf/profile/system').write_text('system-db:policy\\nsystem-db:default\\n'
        'system-db:policy\\n')
    Dconf_registry._gpt_read_flag = True
    Dconf_registry.global_registry_dict = data
    return RegistryProfileView(Dconf_registry)
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class OriginalCaptureTests(unittest.TestCase):
    def run_program(self, program):
        native.StorageWriterNativeTests.run_program(self, SETUP + textwrap.dedent(program))

    def test_control_reads_actual_state_once_not_the_desired_policy(self):
        self.run_program('''
            branch = 'Software/BaseALT/Policies/Control'
            flags['ControlApplier'] = 1
            selected = view({settings: flags, branch: {'example': 'policy'}})
            with patch('gpoa_lib.frontend.original_state.read_control', return_value=GLib.Variant('s', 'original')) as read:
                assert OriginalCapture(selected, store).capture() == {}
                assert OriginalCapture(selected, store).capture() == {}
                assert read.call_count == 1
            assert read_database('/etc/dconf/db/default')[branch + '/example'].unpack() == 'original'
            restored = view({settings: flags})
            assert restored.get_key_value(branch + '/example') == 'original'
        ''')

    def test_disabled_control_does_not_complete_a_pending_first_assignment(self):
        self.run_program('''
            branch = 'Software/BaseALT/Policies/Control'
            pending = (branch + '/example').casefold()
            data = {settings: flags, branch: {'example': 'requested'}}
            with patch('gpoa_lib.frontend.original_state.read_control',
                       return_value=GLib.Variant('s', 'actual')) as read:
                capture = OriginalCapture(view(data), store)
                assert capture.capture() == {}
                assert capture.completed_pending([pending]) == set()
                read.assert_not_called()
                flags['ControlApplier'] = 1
                capture = OriginalCapture(view(data), store)
                assert capture.capture() == {}
                assert capture.completed_pending([pending]) == {pending}
                read.assert_called_once_with('example')
            assert read_database('/etc/dconf/db/default')[branch + '/example'].unpack() == 'actual'
        ''')

    def test_disabled_control_does_not_observe_or_capture_resources(self):
        self.run_program('''
            selected = view({settings: flags, 'Software/BaseALT/Policies/Control': {'example': 1}})
            with patch('gpoa_lib.frontend.original_state.read_control', side_effect=AssertionError('disabled read')):
                assert OriginalCapture(selected, store).capture() == {}
            assert not read_database('/etc/dconf/db/default')
        ''')

    def test_numeric_control_state_restores_as_a_literal_not_a_state_index(self):
        self.run_program('''
            from gpoa_lib.frontend.original_state import read_control
            from gpoa_lib.frontend.control_applier import control_applier
            from gpoa_lib.storage.original_state import OriginalRequest
            from gpoa_lib.builtin_status import create_control_checker
            actions = []
            def command(self, action=None, **options):
                if action == 'list': return b'1 2\\n', ''
                if action is None: return b'1\\n', ''
                actions.append(action)
                return b'', ''
            branch = 'Software/BaseALT/Policies/Control'
            flags['ControlApplier'] = 1
            with patch('gpoa_lib.frontend.appliers.control.control._run_control', command):
                original = read_control('example')
                store.capture([OriginalRequest(branch + '/example', 'control:example', lambda: original)])
                selected = view({settings: flags})
                assert control_applier(selected).apply().status == 'applied'
                assert actions == ['1'], actions
            with patch('gpoa_lib.builtin_status._control_query', side_effect=
                    lambda name, *args: '1 2' if args else '1'):
                checker = create_control_checker({branch: {'example': original.unpack()}})
                assert checker.status().status == 'compliant'
        ''')

    def test_multiple_control_aliases_are_blocked_before_observation_or_application(self):
        self.run_program('''
            flags['ControlApplier'] = 1
            selected = view({settings: flags, 'Software/BaseALT/Policies/Control':
                {'dvd_rw-format': 0, 'dvd+rw-format': 1}})
            with patch('gpoa_lib.frontend.original_state.read_control', side_effect=AssertionError('ambiguous read')):
                failures = OriginalCapture(selected, store).capture()
            assert set(failures) == {'control'}
            assert not read_database('/etc/dconf/db/default')
        ''')

    def test_capture_failure_is_scoped_to_the_handler_and_publishes_no_fake_default(self):
        self.run_program('''
            flags['ControlApplier'] = 1
            selected = view({settings: flags, 'Software/BaseALT/Policies/Control': {'example': 1}})
            with patch('gpoa_lib.frontend.original_state.read_control', side_effect=OSError('private detail')):
                failures = OriginalCapture(selected, store).capture()
            assert set(failures) == {'control'}
            assert 'private detail' not in failures['control']
            assert not read_database('/etc/dconf/db/default')
        ''')

    def test_all_four_browsers_keep_unrelated_json_types_and_restore_settings(self):
        self.run_program('''
            import json
            import importlib
            from gpoa_lib.util.util import get_machine_name
            original = {'KeepString': '007', 'KeepObject': {'1': {'flag': False}},
                'KeepList': [], 'KeepNull': None, 'KeepNumber': 42, 'Change': True}
            for handler, (flag, branch, oldfiles) in BROWSERS.items():
                flags.update(dict.fromkeys(flags, 0))
                flags[flag] = 1
                root = Path('/tmp') / handler
                root.mkdir()
                files = []
                for index, (_, suffix) in enumerate(oldfiles):
                    filename = root / ('file' + str(index) + '.json')
                    payload = {'policies': original} if handler in ('firefox', 'thunderbird') else original
                    filename.write_text(json.dumps(payload))
                    files.append((str(filename), suffix))
                with patch.dict(BROWSERS, {handler: (flag, branch, tuple(files))}):
                    selected = view({settings: flags, branch: {'Change': 0}})
                    assert OriginalCapture(selected, store).capture() == {}, handler
                selected = RegistryProfileView(Dconf_registry)
                module = importlib.import_module('gpoa_lib.frontend.' + handler + '_applier')
                factory = getattr(module, handler + '_applier')
                applier = factory(selected, get_machine_name())
                prefix = '_' + factory.__name__
                if handler in ('firefox', 'thunderbird'):
                    setattr(applier, prefix + '__' + handler + '_policies', str(root))
                    target = root / 'policies.json'
                else:
                    managed = root / 'managed'; managed.mkdir()
                    recommended = root / 'recommended'; recommended.mkdir()
                    setattr(applier, prefix + '__managed_policies_path', str(managed))
                    setattr(applier, prefix + '__recommended_policies_path', str(recommended))
                    target = managed / 'policies.json'
                result = applier.apply()
                assert result.status == 'applied', (handler, result)
                actual = json.loads(target.read_text())
                if handler in ('firefox', 'thunderbird'): actual = actual['policies']
                expected = dict(original, Change=False)
                assert actual == expected, (handler, actual)
                selected = view({settings: flags})
                applier = factory(selected, get_machine_name())
                if handler in ('firefox', 'thunderbird'):
                    setattr(applier, prefix + '__' + handler + '_policies', str(root))
                else:
                    setattr(applier, prefix + '__managed_policies_path', str(managed))
                    setattr(applier, prefix + '__recommended_policies_path', str(recommended))
                assert applier.apply().status == 'applied'
                actual = json.loads(target.read_text())
                if handler in ('firefox', 'thunderbird'): actual = actual['policies']
                assert actual == original, (handler, actual)
        ''')

    def test_browser_upgrade_preserves_unrelated_settings_without_restoring_old_policy(self):
        self.run_program('''
            import json
            import importlib
            from gpoa_lib.util.util import get_machine_name

            for handler, (flag, branch, oldfiles) in BROWSERS.items():
                flags.update(dict.fromkeys(flags, 0))
                flags[flag] = 1
                root = Path('/tmp') / (handler + '-upgrade'); root.mkdir()
                files = []
                original = {'Local': '007', 'OldManaged': {'Enabled': True}}
                for filename, suffix in oldfiles:
                    directory = root / ('recommended' if suffix else 'managed')
                    directory.mkdir()
                    target = directory / 'policies.json'
                    payload = {'policies': original} if handler in ('firefox', 'thunderbird') else original
                    target.write_text(json.dumps(payload))
                    files.append((str(target), suffix))
                previous = {branch.upper() + '/OLDMANAGED/Enabled': GLib.Variant('b', True)}
                store.remember_previous(previous)
                module = importlib.import_module('gpoa_lib.frontend.' + handler + '_applier')
                factory = getattr(module, handler + '_applier')
                def apply():
                    applier = factory(RegistryProfileView(Dconf_registry), get_machine_name())
                    prefix = '_' + factory.__name__
                    if handler in ('firefox', 'thunderbird'):
                        setattr(applier, prefix + '__' + handler + '_policies', str(root / 'managed'))
                    else:
                        setattr(applier, prefix + '__managed_policies_path', str(root / 'managed'))
                        setattr(applier, prefix + '__recommended_policies_path', str(root / 'recommended'))
                    result = applier.apply()
                    assert result.status == 'applied', (handler, result)

                with patch.dict(BROWSERS, {handler: (flag, branch, tuple(files))}):
                    for pass_number, configured in enumerate((True, True, False)):
                        data = {settings: flags, branch: {'New': 1}} if configured else {settings: flags}
                        selected = view(data)
                        failures = OriginalCapture(selected, store, previous=previous).capture()
                        assert failures == {}, (handler, failures)
                        apply()
                        for filename, suffix in files:
                            actual = json.loads(Path(filename).read_text())
                            if handler in ('firefox', 'thunderbird'):
                                actual = actual['policies']
                            expected = dict(original) if suffix else {'Local': '007'}
                            if configured and not suffix:
                                expected['New'] = True
                            assert actual == expected, (handler, suffix, configured, actual)
                            if pass_number == 0:
                                changed = {'Local': 'later manual edit', 'Injected': True}
                                if handler in ('firefox', 'thunderbird'):
                                    changed = {'policies': changed}
                                Path(filename).write_text(json.dumps(changed))
        ''')

    def test_invalid_browser_original_can_be_repaired_before_capture(self):
        self.run_program('''
            flag, branch, _ = BROWSERS['firefox']
            flags[flag] = 1
            target = Path('/tmp/browser.json')
            resource = 'browser-file:' + str(target)
            selected = view({settings: flags, branch: {'CurrentPolicy': 1}})
            with patch.dict(BROWSERS, {'firefox': (flag, branch, ((str(target), ''),))}):
                for invalid in ('{broken', '{"unrelated": {}}',
                                '{"policies": {"Invalid/Key": true}}',
                                '{"policies": {"Local": NaN}}'):
                    target.write_text(invalid)
                    assert 'firefox' in OriginalCapture(selected, store).capture()
                    assert resource not in store.records()
                target.write_text('{"policies": {"Local": true}}')
                assert OriginalCapture(selected, store).capture() == {}
                assert store.records()[resource]['status'] == 'saved'
                assert branch + '/Local' in read_database('/etc/dconf/db/default')
        ''')

    def test_gsettings_user_absence_is_not_the_machine_effective_value(self):
        self.run_program('''
            import os, subprocess
            schemas = Path('/tmp/example-schemas'); schemas.mkdir()
            (schemas / 'org.example.Test.gschema.xml').write_text(
                '<schemalist><schema id="org.example.Test" path="/org/example/test/">'
                '<key name="key" type="s"><default>"original"</default></key>'
                '</schema></schemalist>')
            subprocess.run(['/usr/bin/glib-compile-schemas', str(schemas)], check=True)
            os.environ['GSETTINGS_SCHEMA_DIR'] = str(schemas)
            flags['GSettingsApplierUser'] = 1
            selected = view({settings: flags, GSETTINGS: {'org.example.Test.key': 'policy'}})
            user_store = OriginalStateStore(1001)
            with patch('gpoa_lib.frontend.original_state.read_gsetting', return_value=None) as reader:
                capture = OriginalCapture(selected, user_store, uid=1001)
                assert capture.capture() == {}
                reader.assert_called_once_with('org.example.Test', 'key', 1001)
            assert user_store.records()['gsettings:org.example.Test:key']['status'] == 'absent'
            assert capture.user_resets(selected) == []
            empty = view({settings: flags})
            assert capture.user_resets(empty) == [('org.example.Test', 'key')]
        ''')

    def test_windows_alias_obeys_native_priority_over_saved_direct_value(self):
        self.run_program('''
            from gpoa_lib.storage.original_state import OriginalRequest
            user_store = OriginalStateStore(1001)
            canonical = GSETTINGS + '/org.mate.screensaver.idle-activation-enabled'
            user_store.capture([OriginalRequest(canonical,
                'gsettings:org.mate.screensaver:idle-activation-enabled', lambda: GLib.Variant('b', False))])
            flags['GSettingsApplierUser'] = 1
            windows = 'Software/Policies/Microsoft/Windows/Control Panel/Desktop'
            view({settings: flags, windows: {'ScreenSaveActive': 1}})
            profile = Path('/etc/dconf/profile/system')
            profile.write_text('system-db:policy\\nsystem-db:default1001\\nsystem-db:default\\n')
            selected = RegistryProfileView(Dconf_registry, contextual=True)
            capture = OriginalCapture(selected, user_store, uid=1001)
            assert capture.user_alias_conflict(selected) is None
            assert selected.get_hkcu_entry(windows + '/ScreenSaveActive').data == 1
            assert selected.get_hkcu_entry(canonical) is None
            view({settings: flags})
            profile.write_text('system-db:policy\\nsystem-db:default1001\\nsystem-db:default\\n')
            assert capture.user_alias_conflict(RegistryProfileView(Dconf_registry, contextual=True)) is None
        ''')

    def test_disabled_windows_mapping_cannot_suppress_a_user_reset(self):
        self.run_program('''
            from gpoa_lib.storage.original_state import OriginalRequest
            store = OriginalStateStore(1001)
            windows = 'Software/Policies/Microsoft/Windows/Control Panel/Desktop'
            direct = GSETTINGS + '/org.mate.screensaver.idle-activation-enabled'
            resource = 'gsettings:org.mate.screensaver:idle-activation-enabled'
            store.capture([OriginalRequest(direct, resource, lambda: None,
                                           (windows + '/ScreenSaveActive',))])
            flags['GSettingsApplierUser'] = 1
            for enabled in (1, 0):
                flags['WindowsPoliciesMapping'] = enabled
                selected = view({settings: flags, windows: {'ScreenSaveActive': 1}})
                capture = OriginalCapture(selected, store, uid=1001)
                expected = [] if enabled else [('org.mate.screensaver', 'idle-activation-enabled')]
                assert capture.user_resets(selected) == expected
        ''')

    def test_user_reset_skips_missing_schemas_and_keys(self):
        self.run_program('''
            import os, subprocess
            from unittest.mock import Mock
            from gi.repository import Gio
            from gpoa_lib.frontend.gsettings_applier import gsettings_applier_user

            schemas = Path('/tmp/reset-schemas'); schemas.mkdir()
            (schemas / 'org.example.Reset.gschema.xml').write_text(
                '<schemalist><schema id="org.example.Reset" path="/org/example/reset/">'
                '<key name="current" type="s"><default>"original"</default></key>'
                '</schema></schemalist>')
            subprocess.run(['/usr/bin/glib-compile-schemas', str(schemas)], check=True)
            os.environ.update(GSETTINGS_SCHEMA_DIR=str(schemas), GSETTINGS_BACKEND='memory')
            settings = Gio.Settings(schema='org.example.Reset')
            assert settings.set_string('current', 'policy')
            applier = gsettings_applier_user.__new__(gsettings_applier_user)
            applier._gsettings_applier_user__windows_mapping_enabled = False
            applier.gsettings_keys, applier.gsettings = [], Mock()
            applier.original_resets = [('org.example.Removed', 'key'),
                                       ('org.example.Reset', 'removed-key'),
                                       ('org.example.Reset', 'current')]
            applier.run()
            assert settings.get_string('current') == 'original'
            applier.gsettings.apply.assert_called_once_with()
        ''')

    def test_uppercase_gsettings_alias_winner_reaches_the_applier(self):
        self.run_program('''
            from unittest.mock import Mock
            from gpoa_lib.frontend.gsettings_applier import gsettings_applier_user
            from gpoa_lib.storage.registry_profile import RegistryPolicyView

            flags.update(GSettingsApplierUser=1, WindowsPoliciesMapping=1)
            desktop = 'Software/Policies/Microsoft/Windows/Control Panel/Desktop'
            key = 'org.mate.screensaver.idle-activation-enabled'
            direct = GSETTINGS.replace('Software/', 'SOFTWARE/')
            view({settings: flags, desktop: {'ScreenSaveActive': 1}, direct: {key: 0}})
            selected = RegistryPolicyView(Dconf_registry, contextual=True)
            assert OriginalCapture(selected, store, uid=1001).prepare_aliases(selected) == {}
            applier = gsettings_applier_user(selected, Mock(), 'user')
            applier.gsettings = Mock()
            applier.run()
            calls = applier.gsettings.append.call_args_list
            assert len(calls) == 1, calls
            assert calls[0].args[:2] == ('org.mate.screensaver', 'idle-activation-enabled')
            assert calls[0].args[2].unpack() == 0
        ''')

    def test_machine_capture_ignores_unavailable_policy_keys_like_the_writer(self):
        self.run_program('''
            import os, subprocess
            from gpoa_lib.frontend.original_state import read_gsetting
            schemas = Path('/tmp/supported-schemas'); schemas.mkdir()
            (schemas / 'org.example.Supported.gschema.xml').write_text(
                '<schemalist><schema id="org.example.Supported" path="/org/example/supported/">'
                '<key name="flag" type="b"><default>false</default></key>'
                '</schema></schemalist>')
            subprocess.run(['/usr/bin/glib-compile-schemas', str(schemas)], check=True)
            os.environ['GSETTINGS_SCHEMA_DIR'] = str(schemas)
            flags['GSettingsApplier'] = 1
            selected = view({settings: flags, GSETTINGS: {
                'org.example.Supported.flag': 1, 'org.example.Supported.missing': 1,
                'org.example.Unavailable.flag': 1}})
            def paths(value):
                return Path('/tmp/absent.gschema.override') if str(value) == '/usr/share/glib-2.0/schemas/zzz_policy.gschema.override' else Path(value)
            with patch('gpoa_lib.frontend.original_state.Path', side_effect=paths), patch(
                    'gpoa_lib.frontend.original_state.read_gsetting', wraps=read_gsetting) as reader:
                failures = OriginalCapture(selected, store).capture()
                assert failures == {}, failures
                reader.assert_called_once_with('org.example.Supported', 'flag', None)
            originals = read_database('/etc/dconf/db/default')
            assert originals[GSETTINGS + '/org.example.Supported.flag'].equal(GLib.Variant('b', False))
            assert GSETTINGS + '/org.example.Supported.missing' not in originals
            assert GSETTINGS + '/org.example.Unavailable.flag' not in originals
        ''')

    def test_user_capture_ignores_unavailable_policy_keys_without_observation(self):
        self.run_program('''
            flags['GSettingsApplierUser'] = 1
            selected = view({settings: flags, GSETTINGS: {'org.example.Unavailable.flag': 1}})
            user_store = OriginalStateStore(1001)
            with patch('gpoa_lib.frontend.original_state.read_gsetting',
                       side_effect=AssertionError('Unsupported key must not be observed')):
                failures = OriginalCapture(selected, user_store, uid=1001).capture()
            assert failures == {}, failures
            assert user_store.records() == {}
        ''')

    def test_unavailable_gsettings_stay_pending_until_the_schema_is_installed(self):
        self.run_program('''
            from gi.repository import Gio
            import subprocess
            flags['GSettingsApplier'] = 1
            path = GSETTINGS + '/org.example.NewlyInstalled.flag'
            selected = view({settings: flags, GSETTINGS: {'org.example.NewlyInstalled.flag': 1}})
            def paths(value):
                return Path('/tmp/absent.gschema.override') if str(value) == '/usr/share/glib-2.0/schemas/zzz_policy.gschema.override' else Path(value)
            with patch('gpoa_lib.frontend.original_state.Path', side_effect=paths), patch(
                    'gpoa_lib.frontend.original_state.read_gsetting', return_value=GLib.Variant('b', False)) as reader:
                with patch.object(Gio.SettingsSchemaSource, 'get_default', return_value=None):
                    capture = OriginalCapture(selected, store)
                    assert capture.capture() == {}
                    assert capture.completed_pending([path.casefold()]) == set()
                    reader.assert_not_called()
                assert store.records() == {}
                schemas = Path('/tmp/new-schemas'); schemas.mkdir()
                (schemas / 'fixture.gschema.xml').write_text(
                    '<schemalist><schema id="org.example.NewlyInstalled" path="/fixture/">'
                    '<key name="flag" type="b"><default>false</default></key>'
                    '</schema></schemalist>')
                subprocess.run(['/usr/bin/glib-compile-schemas', '--strict', str(schemas)], check=True)
                source = Gio.SettingsSchemaSource.new_from_directory(str(schemas), None, False)
                with patch.object(Gio.SettingsSchemaSource, 'get_default', return_value=source):
                    capture = OriginalCapture(selected, store)
                    assert capture.capture() == {}
                    assert capture.completed_pending([path.casefold()]) == {path.casefold()}
                    reader.assert_called_once_with('org.example.NewlyInstalled', 'flag', None)
            assert read_database('/etc/dconf/db/default')[path].unpack() is False
        ''')

    def test_structural_source_diagnostics_are_preserved_but_arbitrary_backend_text_is_not(self):
        self.run_program('''
            from gpoa_lib.storage.original_state import OriginalRequest, OriginalStateError
            flags['GSettingsApplier'] = 1
            selected = view({settings: flags})
            capture = OriginalCapture(selected, store)
            request = OriginalRequest(GSETTINGS + '/org.example.Test.flag', 'gsettings:fixture', lambda: None)
            missing = 'Cannot extend a database without its INI sources'
            unverified = 'Cannot verify an empty database without its INI sources'
            errors = (OriginalStateError(missing), OriginalStateError(unverified),
                      OriginalStateError('private original value must not escape'),
                      OriginalStateError(missing + ': private original value'), ValueError(missing))
            for error in errors:
                with patch.object(capture, '_gsettings', return_value=[request]), patch.object(
                        store, 'capture', side_effect=error):
                    failures = capture.capture()
                assert set(failures) == {'gsettings'}, failures
                expected = 'Original-state capture failed: ' + type(error).__name__
                if isinstance(error, OriginalStateError) and str(error) in (missing, unverified):
                    assert failures['gsettings'] == expected + ': ' + str(error), failures
                else:
                    assert failures['gsettings'] == expected, failures
        ''')

    def test_unavailable_schema_in_existing_machine_override_still_fails_closed(self):
        self.run_program('''
            override = Path('/tmp/unavailable.gschema.override')
            override.write_text('[org.example.Unavailable]\\nflag=true\\n')
            before = override.read_bytes()
            flags['GSettingsApplier'] = 1
            selected = view({settings: flags})
            def paths(value):
                return override if str(value) == '/usr/share/glib-2.0/schemas/zzz_policy.gschema.override' else Path(value)
            with patch('gpoa_lib.frontend.original_state.Path', side_effect=paths):
                failures = OriginalCapture(selected, store).capture()
            assert set(failures) == {'gsettings'}, failures
            assert override.read_bytes() == before
            assert not read_database('/etc/dconf/db/default')
        ''')

    def test_native_gsettings_machine_reader_keeps_schema_types_and_ignores_root_user_value(self):
        self.run_program('''
            import os, subprocess
            from gpoa_lib.frontend.original_state import read_gsetting
            directory = Path('/tmp/schemas'); directory.mkdir()
            (directory / 'org.example.Test.gschema.xml').write_text(
                '<schemalist><schema id="org.example.Test" path="/org/example/test/">'
                '<key name="items" type="as"><default>[]</default></key>'
                '<key name="flag" type="b"><default>false</default></key>'
                '</schema></schemalist>')
            subprocess.run(['/usr/bin/glib-compile-schemas', str(directory)], check=True)
            os.environ['GSETTINGS_SCHEMA_DIR'] = str(directory)
            view({settings: flags})
            assert read_gsetting('org.example.Test', 'items').equal(GLib.Variant('as', []))
            assert read_gsetting('org.example.Test', 'flag').equal(GLib.Variant('b', False))
        ''')

    def test_gsettings_original_arrays_boxed_types_and_wallpaper_are_not_reinterpreted(self):
        self.run_program('''
            from unittest.mock import Mock
            from gpoa_lib.storage.original_state import OriginalRequest
            from gpoa_lib.frontend.gsettings_applier import gsettings_applier_user
            from gpoa_lib.frontend.appliers.gsettings import glib_map
            wallpaper = GSETTINGS + '/org.mate.background.picture-filename'
            vino = GSETTINGS + '/org.gnome.Vino.authentication-methods'
            values = {wallpaper: GLib.Variant('s', 'file:///missing-original.png'),
                      vino: GLib.Variant('as', ['vnc'])}
            store.capture([OriginalRequest(path, path, lambda value=value: value)
                           for path, value in values.items()])
            view({settings: flags})
            selected = RegistryProfileView(Dconf_registry, contextual=True)
            selected._original_values = {key.casefold(): value for key, value in
                                          read_database('/etc/dconf/db/default').items()}
            applier = gsettings_applier_user.__new__(gsettings_applier_user)
            applier.gsettings_keys = selected.filter_hklm_entries(GSETTINGS)
            applier.gsettings = Mock()
            applier._gsettings_applier_user__windows_mapping_enabled = False
            applier.run()
            calls = {call.args[1]: call.args for call in applier.gsettings.append.call_args_list}
            assert calls['authentication-methods'][2].equal(values[vino])
            assert calls['picture-filename'][2].equal(values[wallpaper])
            assert calls['picture-filename'][3] is None, 'original URI was sent through a cache transform'
            applier.storage = selected
            applier.file_cache = Mock()
            applier.admin_context_apply()
            applier.file_cache.store.assert_not_called()
            boxed = GLib.Variant('a{sv}', {'count': GLib.Variant('u', 7), 'flag': GLib.Variant('b', False)})
            assert glib_map(boxed, 'a{sv}').equal(boxed)
        ''')

    @unittest.skipUnless(os.geteuid() == 0, 'another UID requires real root')
    def test_native_gsettings_user_reader_uses_own_value_and_preserves_unset(self):
        self.run_program('''
            import os, pwd, subprocess
            from types import SimpleNamespace
            from gpoa_lib.frontend.original_state import read_gsetting
            account = pwd.getpwnam('nobody')
            directory = Path('/tmp/schemas'); directory.mkdir()
            (directory / 'org.example.Test.gschema.xml').write_text(
                '<schemalist><schema id="org.example.Test" path="/org/example/test/">'
                '<key name="items" type="as"><default>["machine"]</default></key>'
                '<key name="flag" type="b"><default>false</default></key>'
                '</schema></schemalist>')
            subprocess.run(['/usr/bin/glib-compile-schemas', str(directory)], check=True)
            os.environ['GSETTINGS_SCHEMA_DIR'] = str(directory)
            home = Path('/tmp/target-home')
            dbdir = home / '.config/dconf'; dbdir.mkdir(parents=True)
            inputs = Path('/tmp/user.d'); inputs.mkdir()
            (inputs / 'settings').write_text('[org/example/test]\\nflag=true\\n')
            subprocess.run(['/usr/bin/dconf', 'compile', str(dbdir / 'user'), str(inputs)], check=True)
            for path in (home, home / '.config', dbdir, dbdir / 'user'):
                os.chown(path, account.pw_uid, account.pw_gid)
                path.chmod(0o644 if path.is_file() else 0o755)
            view({settings: flags})
            profile = Path('/run/dconf/user') / str(account.pw_uid)
            profile.parent.mkdir(parents=True)
            profile.write_text('user-db:user\\nsystem-db:policy\\nsystem-db:default\\n')
            selected = SimpleNamespace(pw_uid=account.pw_uid, pw_gid=account.pw_gid,
                                       pw_name=account.pw_name, pw_dir=str(home))
            with patch('gpoa_lib.storage.registry_profile.pwd.getpwuid', return_value=selected):
                assert read_gsetting('org.example.Test', 'flag', account.pw_uid).equal(GLib.Variant('b', True))
                assert read_gsetting('org.example.Test', 'items', account.pw_uid) is None
        ''')
