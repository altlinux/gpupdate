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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

"""Status capability must not alter application, routing or OS privileges."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gpoa_lib import ApplierPluginRunner, PluginRegistration
from gpoa_lib.test.test_status_execution import BRANCH, CHECKER, KEY


class StatusCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.module = self.directory / 'fixture.py'
        self.path = self.directory / 'observed'
        self.path.write_text('secure')
        self.data = {BRANCH: {'Flag': {'path': str(self.path), 'expected': 'secure'}},
                     'Software/BaseALT/Policies/GPUpdate': {'Plugins': False, 'PluginsList': []}}
        for name in ('PLUGIN_DIR', 'DCONF_DB_DIR'):
            replacement = patch('gpoa_lib.applier_plugin_runner.' + name, self.directory)
            replacement.start()
            self.addCleanup(replacement.stop)

    def runner(self, **kwargs):
        kwargs.setdefault('data', self.data)
        kwargs.setdefault('registrations', [PluginRegistration('example', 'fixture', (BRANCH,),
                                                               status_factory='create_status_checker')])
        return ApplierPluginRunner(**kwargs)

    def test_legacy_factory_signatures_and_application_remain_usable(self):
        for parameters in ('data, username, fs_file_cache',
                           'data, username=None, fs_file_cache=None, registry_path=None',
                           'data, username=None, fs_file_cache=None, **kwargs'):
            source = '''
from gpoa_lib import FrontendPlugin, ApplierResult
class Legacy(FrontendPlugin):
    def run(self):
        return ApplierResult.applied('legacy')
def create_machine_applier(%s):
    return Legacy(data, username, fs_file_cache)
''' % parameters
            with self.subTest(parameters=parameters):
                self.module.write_text(source)
                registration = PluginRegistration('example', 'fixture', (BRANCH,))
                runner = self.runner(registrations=[registration])
                self.assertEqual(runner.status('example').status, 'not_implemented')
                self.assertTrue(runner.check('example'))
                result = runner.run('example', keys=[KEY])
                self.assertTrue(result, result.error)
                self.assertEqual(result.data.status, 'applied')

    def test_status_factory_is_independent_of_application_factory_and_gpo_gates(self):
        self.module.write_text(CHECKER + '''
from gpoa_lib import ApplierResult
def create_machine_applier(data, username=None, fs_file_cache=None, registry_path=None):
    class Legacy(FrontendPlugin):
        def run(self):
            return ApplierResult.applied('legacy')
    return Legacy(data, username, fs_file_cache, registry_path)
''')
        runner = self.runner(force=True)
        self.assertTrue(runner.run('example'))
        self.assertTrue(runner.status('example').is_compliant)
        self.assertTrue(runner.run('example'))
        self.assertEqual(ApplierPluginRunner().list_plugins(), [])

    def test_loader_permissions_symlinks_and_missing_factory_remain_strict(self):
        self.module.write_text(CHECKER)
        self.module.chmod(0o666)
        self.assertEqual(self.runner().status('example').status, 'error')
        self.module.chmod(0o644)
        renamed = self.directory / 'real.py'
        self.module.rename(renamed)
        self.module.symlink_to(renamed)
        self.assertEqual(self.runner().status('example').status, 'error')
        self.module.unlink()
        renamed.rename(self.module)
        self.module.write_text('def create_machine_applier(*args):\n    raise AssertionError("no fallback")\n')
        self.assertEqual(self.runner().status('example').status, 'error')

    def test_mixed_user_ids_are_rejected_before_nss_or_plugin_import(self):
        self.module.write_text('raise AssertionError("must not import")')
        registration = PluginRegistration('example', 'fixture', (BRANCH,), ('user',),
                                          status_factory='create_status_checker')
        for real, effective in ((1234, 0), (0, 1234), (1234, 5678), (5678, 5678)):
            with self.subTest(real=real, effective=effective), \
                    patch('os.getuid', return_value=real), patch('os.geteuid', return_value=effective), \
                    patch('pwd.getpwuid', side_effect=AssertionError('NSS outside worker')) as nss:
                self.assertEqual(self.runner(uid=1234, registrations=[registration]).status('example').status, 'error')
                nss.assert_not_called()

    def test_same_runner_can_check_concurrently_without_shared_plugin_instances(self):
        self.module.write_text(CHECKER)
        runner = self.runner()
        with ThreadPoolExecutor(max_workers=3) as pool:
            reports = list(pool.map(lambda _: runner.status('example', timeout=5), range(3)))
        self.assertTrue(all(report.is_compliant for report in reports), [report.detail for report in reports])
        self.assertEqual(self.path.read_text(), 'secure')
        self.assertFalse((self.directory / '__pycache__').exists())
