# GPOA - GPO Applier for Linux
# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gi.repository import GLib

from gpoa_lib.storage.original_state import OriginalRequest, OriginalStateStore
from gpoa_lib.storage.registry_profile import RegistryProfileView
from gpoa_lib.storage.storage_adapter import StorageAdapter
from gpoa_lib.frontend.original_state import OriginalCapture, CONTROL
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
