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

"""SecurityService's static resolve/db-name/run protocol covers all routes."""

import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gpoa_lib import ApplierPluginRunner, ApplierResult, PluginRegistration
from gpoa_lib.test.test_applier_plugin_runner import PLUGIN


CONTROL = 'Software/BaseALT/Policies/Control'


class UnifiedRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        install = patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR',
                        self.directory)
        install.start()
        self.addCleanup(install.stop)

    def install_plugin(self):
        (self.directory / 'example_applier.py').write_text(
            "registry_branches = ('Software/Example',)\n"
            "selection_mode = 'exact'\n" + PLUGIN)

    def test_static_and_instance_resolve_need_no_caller_registration(self):
        self.install_plugin()
        for resolve in (ApplierPluginRunner.resolve,
                        ApplierPluginRunner().resolve):
            self.assertEqual(resolve(CONTROL + '/sshd-gssapi-auth'), 'control')
            self.assertEqual(resolve('Software/Example/x'), 'example')
            self.assertIsNone(resolve(CONTROL + '-other/x'))

    def test_public_detailed_catalog_identifies_plugin_entities(self):
        self.install_plugin()
        runner = ApplierPluginRunner()
        info = next(item for item in runner.list_handlers(detailed=True)
                    if item['name'] == 'example')
        self.assertEqual(info['kind'], 'plugin')
        self.assertEqual(info['entities']['machine'], ['Probe'])
        self.assertEqual(info['branches'], ['Software/Example'])
        self.assertEqual(runner.discovery_errors(), [])

    def test_security_service_resolve_then_run_from_its_literal_database(self):
        self.install_plugin()
        data = {CONTROL: {'first': '1'}, 'Software/Example': {'x': '1'}}
        names = list(dict.fromkeys(ApplierPluginRunner.resolve(key)
                     for key in (CONTROL + '/first', 'Software/Example/x')))
        runner = ApplierPluginRunner(db_name='local')
        with patch.object(runner, '_read_data', return_value=data), patch(
                'gpoa_lib.frontend.control_applier.control_applier.run',
                return_value=[]) as apply:
            results = [runner.run(name) for name in names]
        self.assertTrue(all(results), [result.error for result in results])
        self.assertTrue(all(isinstance(result.data, ApplierResult)
                            for result in results))
        self.assertEqual(runner.db_name, 'local')
        apply.assert_called_once_with()

    def test_explicit_catalog_is_isolated_from_default_and_other_runners(self):
        entry = PluginRegistration('custom', 'example', ('Software/Custom',))
        runner = ApplierPluginRunner(registrations=[entry])
        self.assertIsNone(runner.resolve(CONTROL + '/x'))
        self.assertEqual(runner.resolve('Software/Custom/x'), 'custom')
        self.assertEqual(ApplierPluginRunner.resolve(CONTROL + '/x'), 'control')
        self.assertNotIn('custom', ApplierPluginRunner().list_handlers())

    def test_named_calls_read_a_real_compiled_local_database(self):
        self.install_plugin()
        ini = self.directory / 'local.d'
        ini.mkdir()
        (ini / 'input').write_text(
            '[' + CONTROL + "]\nfirst='1'\n"
            "[Software/Example]\nx='secure'\n")
        subprocess.run(['dconf', 'compile', str(self.directory / 'local'),
                        str(ini)], check=True, capture_output=True)
        with patch('gpoa_lib.applier_plugin_runner.DCONF_DB_DIR',
                   self.directory), \
                patch('gpoa_lib.frontend.control_applier.control_applier.run',
                      return_value=[]):
            runner = ApplierPluginRunner(db_name='local')
            self.assertTrue(runner.run('control'))
            self.assertTrue(runner.run('example'))
            self.assertFalse(ApplierPluginRunner(
                db_name='absent').run('control'))

    def test_whole_branch_writers_reject_silently_truncated_input(self):
        branch = 'Software/Policies/Mozilla/Firefox'
        runner = ApplierPluginRunner(data={branch: {'First': 1, 'Other': 2}})
        with patch('gpoa_lib.builtin_execution.BuiltinPlugin') as create:
            result = runner.run('firefox', keys=[branch + '/First'])
        self.assertFalse(result)
        self.assertIn('all configured', result.error)
        create.assert_not_called()

    def test_unsupported_user_and_package_requests_never_construct(self):
        runner = ApplierPluginRunner(uid=1234, data={CONTROL: {'x': '1'}})
        with patch('gpoa_lib.builtin_execution.BuiltinPlugin') as create:
            self.assertFalse(runner.run('control'))
            result = ApplierPluginRunner(data={}).run('package')
        create.assert_not_called()
        self.assertEqual(result.data.status, 'not_implemented')

    def test_builtin_check_is_import_free_and_does_not_read_source(self):
        runner = ApplierPluginRunner(db_name='missing')
        with patch.object(runner, '_read_data', side_effect=AssertionError), \
                patch('importlib.import_module', side_effect=AssertionError):
            self.assertTrue(runner.check('control', keys=[CONTROL + '/x']))
            self.assertFalse(runner.check('control', keys=[]))
            self.assertFalse(runner.check('control', keys=['Software/Other/x']))
