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

"""Public SDK compliance calls, independent of application and GPO activation."""

import json
import copy
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gpoa_lib import ApplierPluginRunner, PluginRegistration
from gpoa_lib.plugin_status import PluginStatusResult
from gpoa_lib.test.test_status_execution import BRANCH, KEY, CHECKER

ECHO = '''
from gpoa_lib import FrontendPlugin
from gpoa_lib.plugin_status import PluginStatusItem, PluginStatusResult
class Probe(FrontendPlugin):
    def run(self):
        raise AssertionError('apply must not run')
    def status(self):
        return PluginStatusResult('Probe', 'compliant', [
            PluginStatusItem(section + '/' + leaf, 'compliant', data={'received': value})
            for section, values in self.dict_dconf_db.items() for leaf, value in values.items()])
def create_status_checker(data, *, username=None, registry_path=None, execution_context=None):
    return Probe(data, username, None, registry_path, execution_context=execution_context)
'''


class ApplierPluginStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / 'observed'
        self.path.write_text('secure')
        self.module = self.directory / 'fixture.py'
        self.module.write_text(CHECKER)
        install_path = patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', self.directory)
        install_path.start()
        self.addCleanup(install_path.stop)
        self.registration = PluginRegistration('example', 'fixture', (BRANCH,),
                                               status_factory='create_status_checker')
        self.data = {BRANCH: {'Flag': {'path': str(self.path), 'expected': 'secure'}}}

    def runner(self, **kwargs):
        kwargs.setdefault('data', self.data)
        kwargs.setdefault('registrations', [self.registration])
        return ApplierPluginRunner(**kwargs)

    def test_public_status_returns_a_compliance_report_not_a_transport_result(self):
        runner = self.runner(force=True)
        report = runner.status('EXAMPLE', keys=[KEY])
        self.assertIsInstance(report, PluginStatusResult)
        self.assertTrue(report.is_compliant, report.detail)
        self.path.write_text('drift')
        self.assertEqual(runner.status('example').status, 'non_compliant')
        self.assertEqual(self.path.read_text(), 'drift')

    def test_exact_detached_typed_selection_hides_unrelated_values(self):
        self.module.write_text(ECHO)
        self.data = {BRANCH: {'Flag': {'enabled': False, 'count': 0, 'names': ['one', 'два'], 'empty': None},
                              'Other': 'not-selected'}, 'Software/Unrelated': {'secret': 'not-for-checker'}}
        before = copy.deepcopy(self.data)
        report = self.runner().status('example', keys=[KEY.lower()])
        self.assertTrue(report.is_compliant, report.detail)
        self.assertEqual(len(report.items), 1)
        self.assertEqual(report.items[0].data['received'],
                         {'enabled': False, 'count': 0, 'names': ['one', 'два'], 'empty': None})
        self.assertIs(type(report.items[0].data['received']['count']), int)
        self.assertNotIn('not-for-checker', json.dumps(report.to_dict()))
        self.assertEqual(self.data, before)

    def test_missing_empty_duplicate_or_foreign_inputs_fail_before_plugin_import(self):
        marker = self.directory / 'imported'
        self.module.write_text('from pathlib import Path\nPath(' + repr(str(marker)) + ').touch()')
        for keys in ([], [KEY + '-missing'], [KEY, KEY.lower()], ['Software/Other/Flag'], KEY):
            with self.subTest(keys=keys):
                self.assertEqual(self.runner().status('example', keys=keys).status, 'error')
        self.assertFalse(marker.exists())
        for name in (None, True, 1, 'unknown'):
            self.assertEqual(self.runner().status(name).status, 'error')

    def test_missing_capability_never_constructs_legacy_plugins_or_file_caches(self):
        self.module.write_text('raise AssertionError("must not import")')
        registration = PluginRegistration('example', 'fixture', (BRANCH,), file_cache=True)
        report = self.runner(data=object(), registrations=[registration]).status('example')
        self.assertEqual(report.status, 'not_implemented')
        self.assertEqual(report.items, ())

    def test_default_status_and_invalid_overrides_are_not_compliance(self):
        self.module.write_text(CHECKER.replace(
            'def status(self):', 'def unused_status(self):'))
        report = self.runner().status('example')
        self.assertEqual(report.status, 'not_implemented')
        self.assertEqual([item.status for item in report.items], ['not_implemented'])
        for value in ('None', 'True', 'False', "__import__('gpoa_lib').ApplierResult.applied('example')"):
            source = ECHO.replace('    def status(self):',
                                  '    def unused_status(self):')
            source = source.replace('class Probe(FrontendPlugin):',
                                     'class Probe(FrontendPlugin):\n    def status(self):\n        return ' + value)
            self.module.write_text(source)
            report = self.runner().status('example')
            self.assertEqual(report.status, 'error')

    def test_worker_revalidates_mutated_public_status_reports(self):
        self.module.write_text(ECHO.replace(
            "return PluginStatusResult('Probe', 'compliant', [",
            "report = PluginStatusResult('Probe', 'compliant', [").replace(
            'def create_status_checker(',
            "    report.metadata['invalid'] = object()\n"
            "    return report\ndef create_status_checker("))
        report = self.runner().status('example', keys=[KEY])
        self.assertEqual(report.status, 'error')
        self.assertEqual([item.key for item in report.items], [KEY])

    def test_native_dconf_input_and_literal_user_database_names_have_no_fallback(self):
        self.module.write_text(ECHO)
        directory = self.directory / 'db.d'
        directory.mkdir()
        (directory / 'policy').write_text('[' + BRANCH + ']\n'
            "Flag=@a{sv} {'enabled': <false>, 'count': <0>, 'names': <['one', 'два']>}\nOther='hidden'\n")
        subprocess.run(['dconf', 'compile', str(self.directory / 'local'), str(directory)],
                       check=True, capture_output=True)
        before = (self.directory / 'local').read_bytes()
        with patch('gpoa_lib.applier_plugin_runner.DCONF_DB_DIR', self.directory):
            report = self.runner(data=None, db_name='local').status('example', keys=[KEY])
            self.assertTrue(report.is_compliant, report.detail)
            self.assertEqual(report.items[0].data['received'],
                             {'enabled': False, 'count': 0, 'names': ['one', 'два']})
            self.assertEqual((self.directory / 'local').read_bytes(), before)
            for source in (None, 'missing', '../local'):
                self.assertEqual(self.runner(data=None, db_name=source).status('example').status, 'error')
            self.assertEqual(self.runner(data={}, db_name='local').status('example').status, 'error')

    def test_status_does_not_reuse_an_application_module_imported_by_check(self):
        source = CHECKER.replace('class Probe(FrontendPlugin):',
                                 'at_import = Path(' + repr(str(self.path)) + ').read_text()\nclass Probe(FrontendPlugin):')
        self.module.write_text(source.replace("observed = Path(desired['path']).read_text()", 'observed = at_import'))
        runner = self.runner()
        self.assertTrue(runner.check('example'))
        self.path.write_text('drift')
        self.assertEqual(runner.status('example').status, 'non_compliant')

    def test_wrong_scope_or_uid_is_rejected_without_plugin_import(self):
        self.module.write_text('raise AssertionError("must not import")')
        for uid in (0, -1, True, '1234', 1234):
            with self.subTest(uid=uid):
                report = self.runner(uid=uid).status('example')
                self.assertEqual(report.status, 'error')

    def test_checker_cannot_confirm_only_a_subset_of_the_selected_keys(self):
        self.data[BRANCH]['Other'] = True
        source = ECHO.replace('for leaf, value in values.items()])',
                              "for leaf, value in values.items() if leaf == 'Flag'])")
        self.module.write_text(source)
        report = self.runner().status('example')
        self.assertEqual(report.status, 'error')
        self.assertEqual({item.key: item.status for item in report.items},
                         {KEY: 'compliant', BRANCH + '/Other': 'error'})

    def test_foreign_checker_facts_are_not_returned(self):
        self.module.write_text(ECHO.replace("section + '/' + leaf", "'Software/Foreign/secret'")
                               .replace("data={'received': value}", "data={'received': 'foreign-secret'}"))
        report = self.runner().status('example')
        self.assertEqual(report.status, 'error')
        self.assertEqual([item.key for item in report.items], [KEY])
        self.assertNotIn('foreign-secret', json.dumps(report.to_dict()))
