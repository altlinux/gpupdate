# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import jinja2

from gpoa_lib.frontend.polkit_applier import polkit_applier
from gpoa_lib.frontend.appliers.polkit import polkit
from gpoa_lib.storage.managed_scope import with_assignment_manifest
from gpoa_lib.storage.registry_profile import RegistryProfileView
from gpoa_lib.storage.resource_state import ResourceStateStore
from gpoa_lib.storage.storage_adapter import StorageAdapter


class PolkitOwnershipTests(unittest.TestCase):
    def test_published_domain_membership_protects_local_rules_before_partial_refresh(self):
        from gpoa_lib.test.test_storage_writer_native import StorageWriterNativeTests
        StorageWriterNativeTests.run_program(self, '''
from gpoa_lib.storage.resource_state import ResourceStateStore
from gpoa_lib.storage.managed_scope import with_assignment_manifest
from gpoa_lib.frontend.polkit_state import has_local_polkit, recover_polkit_ownership
store = ResourceStateStore()
namespace, resource = 'polkit-machine', '49-alt_group_policy_permissions'
record = {'digest': 'a' * 64, 'source': 'local'}
store.put(namespace, resource, record)
assert has_local_polkit(None)
recover_polkit_ownership(with_assignment_manifest({
    'Software/BaseALT/Policies/GPUpdate': {'PolkitApplier': 0},
    'Software/BaseALT/Policies/Polkit': {'org.example.action': 'Yes'}}), None)
assert store.records(namespace)[resource] == dict(record, source='domain')
assert not has_local_polkit(None)
''', private_state=True, as_root=True)

    def test_withdrawal_survives_history_loss_and_preserves_partial_or_manual_outputs(self):
        branch = 'Software/BaseALT/Policies/Polkit'
        flags = {'Software/BaseALT/Policies/GPUpdate': {'PolkitApplier': 1}}
        class Profile(RegistryProfileView):
            @staticmethod
            def _read(uid, **options):
                return Profile.data
        def view(rows, source='domain', complete=True):
            Profile.data = flags | ({branch: rows} if rows else {})
            managed = with_assignment_manifest(Profile.data, source=source, complete=complete)
            return Profile(StorageAdapter(data=managed), managed=managed)
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            rules = root / 'rules'; rules.mkdir()
            state = ResourceStateStore(root / 'state')
            environment = jinja2.Environment(loader=jinja2.DictLoader({
                name + '.rules.j2': '{{ Yes | join(",") }}' for name in (
                    '49-alt_group_policy_permissions', '47-alt_group_policy_permissions',
                    '49-gpoa_disk_permissions')}))
            with patch.object(polkit, '_polkit__policy_dir', str(rules)), \
                    patch.object(polkit, '_polkit__template_environment', environment), \
                    patch('gpoa_lib.frontend.polkit_state.ResourceStateStore', return_value=state):
                current = view({'org.example.action': 'Yes'})
                self.assertEqual(polkit_applier(current).apply().failed_count, 0)
                target = rules / '49-alt_group_policy_permissions.rules'
                self.assertEqual(target.read_text(), 'org.example.action')
                partial = view({}, source='local', complete=False)
                self.assertTrue(partial.handler_required('polkit'))
                polkit_applier(partial).apply()
                self.assertTrue(target.exists())
                removed = view({})
                self.assertTrue(removed.handler_required('polkit'))
                target.write_text('administrator edit')
                self.assertGreater(polkit_applier(removed).apply().failed_count, 0)
                self.assertEqual(target.read_text(), 'administrator edit')
                target.write_text('org.example.action')
                put = state.put
                def interrupt_ack(namespace, resource, record):
                    if resource == '49-alt_group_policy_permissions' and 'pending' not in record:
                        raise OSError('interrupted acknowledgement')
                    return put(namespace, resource, record)
                with patch.object(state, 'put', side_effect=interrupt_ack):
                    self.assertGreater(polkit_applier(removed).apply().failed_count, 0)
                self.assertFalse(target.exists())
                self.assertTrue(view({}).handler_required('polkit'))
                self.assertEqual(polkit_applier(view({})).apply().failed_count, 0)
                self.assertFalse(view({}).handler_required('polkit'))
                target.write_text('unknown legacy file')
                self.assertEqual(polkit_applier(view({})).apply().failed_count, 0)
                self.assertEqual(target.read_text(), 'unknown legacy file')
