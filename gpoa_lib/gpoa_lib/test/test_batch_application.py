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

"""Mixed batches never dispatch by keys[0] or drop negative handler reports."""

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gpoa_lib import ApplierPluginRunner, BatchApplyResult, ItemStatus
from gpoa_lib.test.test_unified_runner import CONTROL


BRANCH = 'Software/Example/Batch'
PLUGIN = '''
from gpoa_lib import FrontendPlugin, ApplierResult, ItemStatus
registry_branches = ('Software/Example/Batch',)
selection_mode = 'exact'
class Probe(FrontendPlugin):
    def run(self):
        return ApplierResult.applied('probe', [
            ItemStatus(section + '/' + leaf, 'set', 'success')
            for section, values in self.dict_dconf_db.items()
            for leaf in values])
def create_machine_applier(data, username=None, fs_file_cache=None):
    return Probe(data, username, fs_file_cache)
'''


class BatchApplicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        install = patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR',
                        self.directory)
        install.start()
        self.addCleanup(install.stop)
        self.module = self.directory / 'probe.py'
        self.module.write_text(PLUGIN)
        self.data = {CONTROL: {'first': '1', 'second': '0'},
                     BRANCH: {'One': {'structured': [True, 0]}, 'Two': '2'},
                     'Software/Unrelated': {'Secret': 'hidden'}}
        self.keys = [CONTROL + '/first', BRANCH + '/One', CONTROL + '/second']

    def test_mixed_handlers_run_once_and_keep_detached_selected_values(self):
        before = copy.deepcopy(self.data)
        runner = ApplierPluginRunner(db_name='local')
        items = [ItemStatus('first', 'set', 'success'),
                 ItemStatus('second', 'set', 'success')]
        with patch.object(runner, '_read_data',
                          return_value=self.data) as read, patch(
                'gpoa_lib.frontend.control_applier.control_applier.run',
                return_value=items) as run:
            result = runner.run(keys=self.keys)
        self.assertTrue(result, result.error)
        self.assertIsInstance(result.data, BatchApplyResult)
        self.assertEqual(result.data.keys, tuple(self.keys))
        self.assertEqual([group.name for group in result.data.results],
                         ['control', 'probe'])
        self.assertEqual(result.data.results[1].result.data.items[0].key,
                         BRANCH + '/One')
        self.assertEqual(len(result.data.results[1].result.data.items), 1)
        self.assertEqual(self.data, before)
        self.assertNotIn('hidden', json.dumps(result.data.to_dict()))
        read.assert_called_once_with()
        run.assert_called_once_with()

    def test_unknown_missing_duplicate_and_empty_batches_never_apply(self):
        for keys in ([], self.keys + ['Software/Unknown/Flag'],
                     self.keys + [BRANCH + '/Missing'],
                     self.keys + [self.keys[0].lower()], 'not-a-list'):
            with self.subTest(keys=keys), patch(
                    'gpoa_lib.applier_plugin_runner.ApplierPluginRunner.create',
                    side_effect=AssertionError('must not construct')) as create:
                result = ApplierPluginRunner(data=self.data).run(keys=keys)
            self.assertFalse(result)
            self.assertEqual(result.data.results, ())
            self.assertTrue(result.data.errors)
            create.assert_not_called()

    def test_partial_failure_keeps_reports_and_attempts_other_handlers(self):
        self.module.write_text(PLUGIN.replace("'set', 'success'",
                                             "'set', 'failed'"))
        with patch('gpoa_lib.frontend.control_applier.control_applier.run',
                   return_value=[]):
            result = ApplierPluginRunner(data=self.data).run(keys=self.keys)
        self.assertFalse(result)
        self.assertEqual(result.data.status, 'partial')
        self.assertEqual(len(result.data.results), 2)
        self.assertEqual(result.data.results[1].result.data.failed_count, 1)

    def test_whole_branch_selection_is_checked_before_any_factory(self):
        self.module.write_text(PLUGIN.replace("selection_mode = 'exact'",
                                             "selection_mode = 'branch'"))
        with patch('gpoa_lib.applier_plugin_runner.'
                   'ApplierPluginRunner.create') as create:
            result = ApplierPluginRunner(data=self.data).run(keys=self.keys)
        self.assertFalse(result)
        self.assertIn('all configured', result.data.errors[BRANCH + '/One'])
        create.assert_not_called()

    def test_ambiguous_route_is_not_resolved_by_catalog_order(self):
        self.module.write_text(PLUGIN.replace(
            "registry_branches = ('Software/Example/Batch',)",
            "registry_branches = ('Software/Example/Batch', " +
            repr(CONTROL) + ')'))
        result = ApplierPluginRunner(data=self.data).run(keys=self.keys)
        self.assertFalse(result)
        self.assertIn('Ambiguous', result.data.errors[self.keys[0]])

    def test_declared_dependencies_are_not_silently_added_to_selection(self):
        self.module.write_text(PLUGIN + '\nrequired_keys = (' +
                               repr(BRANCH + '/Two') + ',)\n')
        runner = ApplierPluginRunner(data=self.data)
        with patch('gpoa_lib.applier_plugin_runner.'
                   'ApplierPluginRunner.create') as create:
            result = runner.run(keys=self.keys)
        self.assertFalse(result)
        self.assertIn('required application key',
                      result.data.errors[BRANCH + '/One'])
        create.assert_not_called()

    def test_runtime_exception_is_not_retried_and_does_not_abort_the_rest(self):
        self.module.write_text(PLUGIN.replace(
            "return ApplierResult.applied('probe', [",
            "raise RuntimeError('deliberate failure')\n"
            "        return ApplierResult.applied('probe', ["))
        with patch('gpoa_lib.frontend.control_applier.control_applier.run',
                   return_value=[]) as run:
            result = ApplierPluginRunner(data=self.data).run(
                keys=[BRANCH + '/One', CONTROL + '/first'])
        self.assertFalse(result)
        self.assertEqual(result.data.results[0].result.data.status, 'failed')
        self.assertTrue(result.data.results[1].result)
        run.assert_called_once_with()
