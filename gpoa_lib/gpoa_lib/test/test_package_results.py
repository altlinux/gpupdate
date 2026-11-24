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

"""Packages reports observed synchronous failure, never asynchronous completion."""

import subprocess
import unittest
from unittest.mock import patch

from gpoa_lib import Dconf_registry, StorageAdapter
from gpoa_lib.frontend._package_plan import PackagePlan
from gpoa_lib.frontend.package_applier import package_applier, package_applier_user


class PackageResultTests(unittest.TestCase):
    def test_legacy_user_dispatch_uses_only_the_trusted_uid_database(self):
        trusted = StorageAdapter.from_dict({'Software/BaseALT/Policies/Packages': {
            'Install': ['trusted'], 'Sync': True}})

        def run_helper(_command, *, stdin, timeout):
            self.assertEqual(PackagePlan.read(stdin).install, ('trusted',))

        with patch('gpoa_lib.frontend.package_applier.check_enabled', return_value=True), \
                patch.object(Dconf_registry, 'get_key_value') as session, \
                patch('gpoa_lib.frontend.package_applier.get_policy_uid', return_value=1007) as uid, \
                patch.object(StorageAdapter, 'from_dconf_path', return_value=trusted) as read, \
                patch('gpoa_lib.frontend.package_applier.subprocess.check_call', side_effect=run_helper):
            result = package_applier_user(Dconf_registry, 'fixture').apply()
        self.assertEqual(result.status, 'applied', result.to_dict())
        uid.assert_called_once_with('fixture', False)
        read.assert_called_once_with('/etc/dconf/db/policy1007')
        session.assert_not_called()

    def test_both_contexts_send_only_the_resolved_plan(self):
        storage = StorageAdapter.from_dict({'Software/BaseALT/Policies/Packages': {
            'Install': ['sample', 'sample', 'other'], 'Remove': "['older']", 'Sync': 'true'}})

        def run_helper(_command, *, stdin, timeout):
            self.assertEqual(PackagePlan.read(stdin), PackagePlan(('sample', 'other'), ('older',)))
            self.assertEqual(timeout, 300)

        with patch('gpoa_lib.frontend.package_applier.subprocess.check_call', side_effect=run_helper) as run:
            for applier in (package_applier(storage), package_applier_user(storage, 'fixture')):
                self.assertEqual(applier.apply().status, 'applied')
            self.assertEqual(run.call_count, 2)

    def test_invalid_policy_never_dispatches_a_partial_plan(self):
        storage = StorageAdapter.from_dict({'Software/BaseALT/Policies/Packages': {
            'Install': ['example'], 'Remove': [42], 'Sync': True}})
        with patch('gpoa_lib.frontend.package_applier.subprocess') as process:
            self.assertEqual(package_applier(storage).apply().status, 'failed')
            process.check_call.assert_not_called()
            process.Popen.assert_not_called()

    def test_synchronous_helper_failure_reaches_machine_and_user_results(self):
        storage = StorageAdapter.from_dict({'Software/BaseALT/Policies/Packages': {
            'Install': ['example'], 'Sync': 1}})
        with patch('gpoa_lib.frontend.package_applier.subprocess.check_call',
                   side_effect=subprocess.CalledProcessError(1, ['pkcon_runner'])):
            for applier in (package_applier(storage), package_applier_user(storage, 'fixture')):
                result = applier.apply()
                self.assertEqual(result.status, 'failed', result.to_dict())

    def test_async_launch_does_not_claim_package_completion(self):
        storage = StorageAdapter.from_dict({'Software/BaseALT/Policies/Packages': {'Install': ['example']}})
        with patch('gpoa_lib.frontend.package_applier.subprocess.Popen'):
            for applier in (package_applier(storage), package_applier_user(storage, 'fixture')):
                result = applier.apply()
                self.assertEqual(result.status, 'not_implemented', result.to_dict())
                self.assertTrue(result.metadata['asynchronous'])
