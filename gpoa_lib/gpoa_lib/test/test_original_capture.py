# GPOA - GPO Applier for Linux
# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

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
