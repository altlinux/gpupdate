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

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gi.repository import GLib

from gpoa_lib.storage.original_state import OriginalRequest, OriginalStateStore
from gpoa_lib.storage.registry_profile import RegistryProfileView
from gpoa_lib.storage.storage_adapter import StorageAdapter
from gpoa_lib.storage.managed_scope import with_assignment_manifest
from gpoa_lib.frontend.original_state import OriginalCapture, CONTROL, GSETTINGS
from gpoa_lib.applier_result import ApplierResult, ItemStatus
from gpoa_lib.test import test_storage_writer_native as native


class ManagedStateTests(unittest.TestCase):
    def test_originals_are_private_and_not_active_dconf_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            store = OriginalStateStore(directory=directory)
            request = OriginalRequest('Software/BaseALT/Policies/Control/example',
                                      'control:example', lambda: GLib.Variant('s', 'disabled'))
            store.capture([request])
            self.assertFalse((Path(directory) / 'default.d').exists())
            self.assertFalse((Path(directory) / 'dirty_gpoa.d').exists())
            self.assertEqual(store.value(store.records()['control:example']).unpack(), 'disabled')

    def test_successful_restoration_ends_ownership_and_next_assignment_recaptures(self):
        with tempfile.TemporaryDirectory() as directory:
            store = OriginalStateStore(directory=directory)
            path, resource = 'Software/Example/Key', 'control:example'
            original = store.capture([OriginalRequest(path, resource, lambda: GLib.Variant('i', 10))])[0]
            repeated = store.capture([OriginalRequest(path, resource, lambda: self.fail('recaptured'))])[0]
            self.assertEqual(original, repeated)
            store.forget({resource: original['capture_id']})
            self.assertEqual(store.records(), {})
            fresh = store.capture([OriginalRequest(path, resource, lambda: GLib.Variant('i', 40))])[0]
            self.assertNotEqual(fresh['capture_id'], original['capture_id'])
            self.assertEqual(store.value(fresh).unpack(), 40)


class ManagedProfileTests(unittest.TestCase):
    def test_shortcut_merge_selects_user_handler_without_user_shortcut_rows(self):
        branch = 'Software/BaseALT/Policies/GPUpdate'
        for uid, enabled, expected in ((1234, 1, True), (1234, 0, False), (None, 1, False)):
            with self.subTest(uid=uid, enabled=enabled):
                data = {branch: {'ShortcutsMerge': enabled}}
                class Profile(RegistryProfileView):
                    @staticmethod
                    def _read(uid, **options):
                        return data
                accepted = with_assignment_manifest(data)
                view = Profile(StorageAdapter(data=accepted), uid, managed=accepted)
                self.assertEqual(view.handler_required('shortcuts'), expected)

    def test_cifs_names_select_the_handler_without_creating_work_for_empty_inputs(self):
        branch = 'Software/BaseALT/Policies/GPUpdate'
        for field in ('DriveMapsName', 'DriveMapsNameUser', None):
            data = {branch: {'CIFSApplier': 1}}
            if field:
                data[branch][field] = 'assigned-name'
            class Profile(RegistryProfileView):
                @staticmethod
                def _read(uid, **options):
                    return data
            accepted = with_assignment_manifest(data)
            view = Profile(StorageAdapter(data=accepted), managed=accepted)
            self.assertEqual(view.handler_required('cifs'), field is not None)

    def test_disabled_alias_assignments_promote_the_recorded_logical_resource(self):
        uid = os.geteuid() or 65534
        canonical = GSETTINGS + '/org.mate.background.picture-filename'
        cases = (
            (None, CONTROL + '/dvd_rw-format', CONTROL + '/dvd+rw-format', 'control:dvd+rw-format'),
            (uid, canonical, canonical, 'gsettings:org.mate.background:picture-filename'),
            (uid, 'Software/Microsoft/Windows/CurrentVersion/Policies/System/Wallpaper',
             canonical, 'gsettings:org.mate.background:picture-filename'),
        )
        flags = dict.fromkeys(('ControlApplier', 'GSettingsApplier', 'GSettingsApplierUser',
                              'FirefoxApplier', 'ThunderbirdApplier', 'ChromiumApplier',
                              'YandexBrowserApplier'), 0)
        for uid, assignment, saved, resource in cases:
            with self.subTest(assignment=assignment), tempfile.TemporaryDirectory() as directory:
                section, _, key = assignment.rpartition('/')
                data = {'Software/BaseALT/Policies/GPUpdate': flags, section: {key: 'managed'}}
                class Profile(RegistryProfileView):
                    @staticmethod
                    def _read(uid, **options):
                        return data
                managed = with_assignment_manifest(data)
                view = Profile(StorageAdapter(data=managed), uid, managed=managed)
                store = OriginalStateStore(uid, directory=directory)
                first = store.capture([OriginalRequest(saved, resource,
                    lambda: GLib.Variant('s', 'original'))], source='local')[0]
                capture = OriginalCapture(view, store, uid=uid)
                self.assertEqual(capture.capture(), {})
                self.assertEqual(store.records()[resource], dict(first, source='domain'))

    def test_failed_ownership_promotion_blocks_only_its_handler(self):
        flags = dict.fromkeys(('ControlApplier', 'GSettingsApplier', 'FirefoxApplier',
                               'ThunderbirdApplier', 'ChromiumApplier', 'YandexBrowserApplier'), 0)
        flags['ControlApplier'] = 1
        data = {'Software/BaseALT/Policies/GPUpdate': flags, CONTROL: {'example': 'managed'}}
        class Profile(RegistryProfileView):
            @staticmethod
            def _read(uid, **options):
                return data
        managed = with_assignment_manifest(data)
        view = Profile(StorageAdapter(data=managed), managed=managed)
        with tempfile.TemporaryDirectory() as directory:
            store = OriginalStateStore(directory=directory)
            first = store.capture([OriginalRequest(CONTROL + '/example', 'control:example',
                lambda: GLib.Variant('s', 'original'))], source='local')[0]
            with patch('os.access', return_value=False):
                capture = OriginalCapture(view, store)
                failures = capture.capture()
                self.assertEqual(set(failures), {'control'})
                self.assertIn('administrator', failures['control'])
            self.assertEqual(store.records()['control:example'], first)
            self.assertEqual(capture.restorations, {})

    def test_complete_domain_assignment_promotes_ownership_with_disabled_handlers(self):
        flags = dict.fromkeys(('ControlApplier', 'GSettingsApplier', 'FirefoxApplier',
                               'ThunderbirdApplier', 'ChromiumApplier', 'YandexBrowserApplier'), 0)
        configuration = {'Software/BaseALT/Policies/GPUpdate': flags}
        class Profile(RegistryProfileView):
            @staticmethod
            def _read(uid, **options):
                return Profile.data
        def view(data, *, source, complete):
            Profile.data = data
            managed = with_assignment_manifest(data, source=source, complete=complete)
            return Profile(StorageAdapter(data=managed), managed=managed)
        with tempfile.TemporaryDirectory() as directory:
            store = OriginalStateStore(directory=directory)
            original = store.capture([OriginalRequest(CONTROL + '/example', 'control:example',
                lambda: GLib.Variant('s', 'disabled'))], source='local')[0]
            current = view({**configuration, CONTROL: {'example': 'enabled'}},
                           source='domain', complete=True)
            self.assertEqual(OriginalCapture(current, store).capture(), {})
            self.assertEqual(store.records()['control:example'], dict(original, source='domain'))
            removed = view(configuration, source='local', complete=False)
            partial = OriginalCapture(removed, store, source='local', complete=False)
            self.assertEqual(partial.capture(), {})
            self.assertEqual(partial.plan.restore, frozenset())
            self.assertEqual(store.records()['control:example'], dict(original, source='domain'))

    def test_laps_routing_accepts_windows_and_basealt_assignments_only(self):
        configuration = {'Software/BaseALT/Policies/GPUpdate': {'LapsApplier': 1}}
        for branch in ('SOFTWARE/Microsoft/Windows/CurrentVersion/Policies/LAPS',
                       'Software/BaseALT/Policies/Laps', None):
            with self.subTest(branch=branch):
                data = dict(configuration)
                if branch is not None:
                    data[branch] = {'BackupDirectory': 2}
                class Profile(RegistryProfileView):
                    @staticmethod
                    def _read(uid, **options):
                        return data
                managed = with_assignment_manifest(data)
                view = Profile(StorageAdapter(data=managed), managed=managed)
                self.assertEqual(view.handler_required('laps_applier'), branch is not None)
                if branch is not None:
                    self.assertEqual(view.get_key_value(branch + '/BackupDirectory'), 2)

    def test_profile_supplies_values_but_not_unrelated_application_targets(self):
        branch = 'Software/Example'
        class Profile(RegistryProfileView):
            @staticmethod
            def _read(uid, **options):
                return {branch: {'Owned': 'effective', 'Unrelated': 'foreign'}}
        managed = {branch: {'Owned': 'gpo'}, 'Previous/' + branch: {'Retired': 'old'}}
        view = Profile(StorageAdapter(data=managed), managed=managed)
        self.assertEqual(view.get_key_value(branch + '/Owned'), 'effective')
        self.assertIsNone(view.get_key_value(branch + '/Unrelated'))
        self.assertEqual(view.get_policy_data(), {branch: {'Owned': 'effective'},
                                                'Previous/' + branch: {'Retired': 'old'}})

    def test_one_assignment_can_be_restored_without_previous_and_is_not_repeated(self):
        flags = {'ControlApplier': 1, 'GSettingsApplier': 0, 'FirefoxApplier': 0,
                 'ThunderbirdApplier': 0, 'ChromiumApplier': 0, 'YandexBrowserApplier': 0}
        class Profile(RegistryProfileView):
            @staticmethod
            def _read(uid, **options):
                return Profile.data
        def view(data):
            Profile.data = data
            return Profile(StorageAdapter(data=data), managed=data)
        configuration = {'Software/BaseALT/Policies/GPUpdate': flags}
        with tempfile.TemporaryDirectory() as directory:
            store = OriginalStateStore(directory=directory)
            current = view({**configuration, CONTROL: {'example': 'enabled'}})
            first = OriginalCapture(current, store)
            with patch('gpoa_lib.frontend.original_state.read_control',
                       return_value=GLib.Variant('s', 'disabled')):
                self.assertEqual(first.capture(), {})
            self.assertIn('control:example', store.records())
            removed = view(configuration)
            restore = OriginalCapture(removed, store)
            self.assertEqual(restore.capture(), {})
            self.assertEqual(removed.get_key_value(CONTROL + '/example'), 'disabled')
            restore.finish([ApplierResult.applied('control', [ItemStatus('control:example', 'restore', 'success')])])
            self.assertEqual(store.records(), {})
            stale = view({**configuration, 'Previous/' + CONTROL: {'example': 'enabled'}})
            self.assertEqual(OriginalCapture(stale, store).capture(), {})
            self.assertIsNone(stale.get_key_value(CONTROL + '/example'))


class ManagedUserSettingsTests(unittest.TestCase):
    def test_only_own_nonregistry_locks_can_advance_a_policy_publication_receipt(self):
        native.StorageWriterNativeTests.run_program(self, '''
from pathlib import Path
from gpoa_lib.storage.policy_snapshot import PolicySnapshot
from gpoa_lib.storage.managed_scope import with_assignment_manifest
data = with_assignment_manifest({'Software/Example': {'URL': 'accepted'}})
StorageWriter('policy').write(data).compile()
snapshot = PolicySnapshot.read()
locks = Path('/etc/dconf/db/policy.d/locks'); locks.mkdir(exist_ok=True)
(locks / 'fixture').write_text('/fixture/text\\n')
StorageWriter('policy').compile()
receipt = snapshot.with_gsettings_locks(Path('/etc/dconf/db/policy').read_bytes())
receipt.validate()
(locks / 'fixture').write_text('/Software/Example/URL\\n')
StorageWriter('policy').compile()
try:
    receipt.with_gsettings_locks(Path('/etc/dconf/db/policy').read_bytes())
except ValueError:
    pass
else:
    raise AssertionError('Registry lock replacement was accepted as a GSettings receipt')
StorageWriter('policy').write_keys({'Software/Example/URL': 'replaced'}).compile()
try:
    receipt.with_gsettings_locks(Path('/etc/dconf/db/policy').read_bytes())
except ValueError:
    pass
else:
    raise AssertionError('Changed registry values were accepted as a GSettings receipt')
''', private_state=True)

    def test_scoped_capture_rejects_replaced_policy_and_freezes_machine_dependencies(self):
        native.StorageWriterNativeTests.run_program(self, '''
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.managed_scope import with_assignment_manifest
from gpoa_lib.storage.registry_profile import RegistryProfileView
branch = 'Software/Example'
accepted = with_assignment_manifest({branch: {'Owned': 'old'}})
StorageWriter('policy', uid=1001).write(accepted).compile()
StorageWriter('policy').write(accepted).compile()
class Profile(RegistryProfileView):
    @staticmethod
    def _read(uid, **options):
        if Profile.replace:
            StorageWriter('policy', uid=1001).clear().write(with_assignment_manifest(
                {}, source='local', complete=False)).compile()
        return {branch: {'Owned': 'old'}}
Profile.replace = True
try:
    Profile(Dconf_registry, 1001, contextual=True, managed=accepted)
except ValueError:
    pass
else:
    raise AssertionError('Mixed two generations of accepted User policy')
Profile.replace = False
StorageWriter('policy', uid=1001).clear().write(accepted).compile()
view = Profile(Dconf_registry, 1001, contextual=True, managed=accepted)
StorageWriter('policy').clear().write(with_assignment_manifest({branch: {'Owned': 'new'}})).compile()
assert view.get_policy_data()[branch]['Owned'] == 'old'
try:
    view.validate_machine_snapshot()
except ValueError:
    pass
else:
    raise AssertionError('A stale Machine prerequisite was accepted')
''', private_state=True)

    def test_machine_dependency_without_manifest_cannot_expand_a_scoped_user_view(self):
        native.StorageWriterNativeTests.run_program(self, '''
from gpoa_lib.storage.registry_profile import RegistryProfileView
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.managed_scope import with_assignment_manifest
StorageWriter('policy').write({'Software/Example': {'Foreign': 'not a GPO assignment'}}).compile()
StorageWriter('policy', uid=1001).write(with_assignment_manifest({})).compile()
class Profile(RegistryProfileView):
    @staticmethod
    def _read(uid, **options):
        return {'Software/Example': {'Foreign': 'not a GPO assignment'}}
view = Profile(Dconf_registry, 1001, contextual=True, managed={})
try:
    view.get_policy_data()
except ValueError:
    pass
else:
    raise AssertionError('Machine membership was inferred from arbitrary policy fragments')
''', private_state=True)

    def test_user_settings_restore_typed_values_and_absence_with_resource_receipts(self):
        native.StorageWriterNativeTests.run_program(self, '''
import os, subprocess
from pathlib import Path
schemas = Path('/tmp/user-schemas'); schemas.mkdir()
(schemas / 'fixture.gschema.xml').write_text(
    '<schemalist><schema id="org.example.Test" path="/fixture/">'
    '<key name="saved" type="as"><default>[]</default></key>'
    '<key name="absent" type="s"><default>"factory"</default></key>'
    '</schema></schemalist>')
subprocess.run(['/usr/bin/glib-compile-schemas', str(schemas)], check=True)
os.environ.update(GSETTINGS_SCHEMA_DIR=str(schemas), GSETTINGS_BACKEND='memory')
from gi.repository import GLib, Gio
from gpoa_lib.storage.original_state import OriginalStateStore, OriginalRequest
from gpoa_lib.storage.registry_profile import RegistryProfileView
from gpoa_lib.frontend.original_state import OriginalCapture, GSETTINGS
from gpoa_lib.frontend.gsettings_applier import gsettings_applier_user
class Profile(RegistryProfileView):
    @staticmethod
    def _read(uid, **options):
        return {'Software/BaseALT/Policies/GPUpdate': {'GSettingsApplierUser': 1}}
uid = os.geteuid() or 65534
store = OriginalStateStore(uid)
store.capture([OriginalRequest(GSETTINGS + '/org.example.Test.' + key,
    'gsettings:org.example.test:' + key, lambda value=value: value)
    for key, value in [('saved', GLib.Variant('as', ['007'])), ('absent', None)]])
settings = Gio.Settings(schema='org.example.Test')
assert settings.set_strv('saved', ['managed'])
assert settings.set_string('absent', 'managed')
view = Profile(StorageAdapter(data={}), managed={})
capture = OriginalCapture(view, store, uid=uid)
assert capture.capture() == {}, capture.failures
applier = gsettings_applier_user(view, None, 'fixture')
applier.original_resets = capture.user_resets()
result = applier.user_context_apply()
assert result.status == 'applied', result
assert settings.get_user_value('saved').equal(GLib.Variant('as', ['007']))
assert settings.get_user_value('absent') is None
assert {item.key for item in result.items if item.action == 'restore' and item.result == 'success'} == {
    'gsettings:org.example.test:saved', 'gsettings:org.example.test:absent'}, result.items
capture.finish([result])
assert store.records() == {}
''', private_state=True)

    def test_handler_exit_without_resource_confirmation_cannot_forget_an_original(self):
        flags = dict.fromkeys(('ControlApplier', 'GSettingsApplier', 'FirefoxApplier',
                               'ThunderbirdApplier', 'ChromiumApplier', 'YandexBrowserApplier'), 0)
        flags['ControlApplier'] = 1
        class Profile(RegistryProfileView):
            @staticmethod
            def _read(uid, **options):
                return {'Software/BaseALT/Policies/GPUpdate': flags}
        with tempfile.TemporaryDirectory() as directory:
            store = OriginalStateStore(directory=directory)
            store.capture([OriginalRequest(CONTROL + '/example', 'control:example',
                                           lambda: GLib.Variant('s', 'disabled'))])
            view = Profile(StorageAdapter(data={}), managed={})
            restore = OriginalCapture(view, store)
            self.assertEqual(restore.capture(), {})
            restore.finish([ApplierResult.applied('control')])
            self.assertIn('control:example', store.records())
