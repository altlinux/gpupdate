"""Packages reports observed synchronous failure, never asynchronous completion."""

import subprocess
import unittest
from unittest.mock import patch

from gpoa_lib import StorageAdapter
from gpoa_lib.frontend.package_applier import package_applier, package_applier_user


class PackageResultTests(unittest.TestCase):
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
