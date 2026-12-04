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

"""Profile sources are explicit, lazy and scoped to one execution."""

import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gpoa_lib import ApplierPluginRunner, ApplierRunner
from gpoa_lib.storage.policy_source import read_policy_data


BRANCH = 'Software/Example/Profile'
KEY = BRANCH + '/Flag'
PLUGIN = '''
from gpoa_lib import FrontendPlugin, ApplierResult, ItemStatus
registry_branches = ('Software/Example/Profile',)
selection_mode = 'exact'
class Probe(FrontendPlugin):
    def run(self):
        return ApplierResult.applied('probe', [
            ItemStatus(section + '/' + leaf, 'set', 'success', repr(value))
            for section, values in self.dict_dconf_db.items()
            for leaf, value in values.items()])
def create_machine_applier(data, username=None, fs_file_cache=None):
    return Probe(data, username, fs_file_cache)
'''


class ProfileSourceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        install = patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', self.directory)
        install.start()
        self.addCleanup(install.stop)
        (self.directory / 'probe.py').write_text(PLUGIN)

    def reader(self, **kwargs):
        return patch('gpoa_lib.storage.registry_profile.read_registry_profile',
                     create=True, **kwargs)

    def test_source_conflicts_include_empty_values_and_flags_are_booleans(self):
        for factory in (ApplierPluginRunner, ApplierRunner):
            for values in ({'data': {}}, {'db_name': ''}, {'db_name': 'local'},
                           {'db_path': '/tmp/database'}):
                with self.subTest(factory=factory.__name__, values=values):
                    with self.assertRaises(ValueError):
                        factory(registry_profile=True, **values)
            for value in (None, 0, 1, 'system', '/etc/dconf/profile/system'):
                with self.subTest(factory=factory.__name__, value=value):
                    with self.assertRaises(ValueError):
                        factory(registry_profile=value)

    def test_constructor_catalog_check_and_unsupported_status_do_not_read(self):
        with self.reader(side_effect=AssertionError('must not read')) as read:
            runner = ApplierPluginRunner(registry_profile=True)
            self.assertEqual(runner.resolve(KEY), 'probe')
            self.assertIn('probe', runner.list_handlers())
            self.assertTrue(runner.check('probe', keys=[KEY]))
            self.assertEqual(runner.status('probe', keys=[KEY]).status,
                             'not_implemented')
            self.assertEqual(runner.status(keys=[KEY]).status, 'not_implemented')
            self.assertEqual(runner.status(keys=['Software/Unknown/Flag']).status,
                             'error')
            ApplierRunner(registry_profile=True)
            read.assert_not_called()

    def test_named_calls_read_fresh_values_and_keep_native_types(self):
        snapshots = [{BRANCH: {'Flag': 0, 'Hidden': 'not selected'}},
                     {BRANCH: {'Flag': {'names': ['one', 'два'], 'enabled': False}}}]
        original = copy.deepcopy(snapshots)
        with self.reader(side_effect=snapshots) as read:
            runner = ApplierPluginRunner(registry_profile=True)
            first = runner.create('probe', keys=[KEY])
            self.assertTrue(first, first.error)
            self.assertEqual(first.data.dict_dconf_db, {BRANCH: {'Flag': 0}})
            first.data.dict_dconf_db[BRANCH]['Flag'] = 'mutated'
            second = runner.create('probe', keys=[KEY])
            self.assertTrue(second, second.error)
            self.assertEqual(second.data.dict_dconf_db, snapshots[1])
            self.assertEqual(read.call_count, 2)
        self.assertEqual(snapshots, original)

    def test_batch_prepares_all_handlers_from_one_snapshot(self):
        second = 'Software/Example/SecondProfile'
        (self.directory / 'second.py').write_text(PLUGIN.replace(BRANCH, second))
        source = {BRANCH: {'Flag': 'first'}, second: {'Flag': 'second'}}
        with self.reader(return_value=source) as read:
            result = ApplierPluginRunner(registry_profile=True).run(
                keys=[KEY, second + '/Flag'])
        self.assertTrue(result, result.error)
        self.assertEqual(len(result.data.results), 2)
        self.assertEqual([group.result.data.items[0].detail
                          for group in result.data.results], ["'first'", "'second'"])
        read.assert_called_once()

    def test_profile_is_not_truncated_before_whole_branch_validation(self):
        path = self.directory / 'probe.py'
        path.write_text(PLUGIN.replace("selection_mode = 'exact'",
                                       "selection_mode = 'branch'"))
        with self.reader(return_value={BRANCH: {'Flag': 'own', 'Other': 'higher'}}), \
                patch('gpoa_lib.applier_plugin_runner.ApplierPluginRunner.create') as create:
            result = ApplierPluginRunner(registry_profile=True).run(keys=[KEY])
        self.assertFalse(result)
        self.assertIn('all configured', result.data.errors[KEY])
        create.assert_not_called()

    def test_source_failure_never_falls_back_or_constructs_an_applier(self):
        with self.reader(side_effect=OSError('profile unavailable')), \
                patch('gpoa_lib.applier_plugin_runner.ApplierPluginRunner._load_module') as load:
            runner = ApplierPluginRunner(registry_profile=True)
            result = runner.run(keys=[KEY])
        self.assertFalse(result)
        self.assertIn('profile unavailable', result.data.errors[KEY])
        self.assertEqual(result.data.results, ())
        load.assert_not_called()

    def test_invalid_user_context_is_rejected_before_profile_read(self):
        with self.reader(side_effect=AssertionError('must not read')) as read:
            for uid in (True, 0, -1, '1000', 1000):
                result = ApplierPluginRunner(registry_profile=True, uid=uid).run(
                    keys=[KEY])
                self.assertFalse(result)
            read.assert_not_called()

    def test_legacy_policy_runner_filters_the_profile_without_changing_activation(self):
        data = {BRANCH: {'Flag': 2, 'Other': 'hidden'}}
        with self.reader(return_value=data) as read:
            runner = ApplierRunner(registry_profile=True)
            self.assertEqual(runner.activation, 'policy')
            storage = runner._get_storage(keys=[KEY])
            self.assertEqual(storage.get_dict(), {BRANCH: {'Flag': 2}})
            self.assertEqual(read.call_count, 1)

    def test_old_dictionary_precedence_is_unchanged(self):
        data = {BRANCH: {'Flag': 'dictionary'}}
        with self.reader(side_effect=AssertionError('must not read')) as read:
            self.assertEqual(read_policy_data(data, 'missing'), data)
            runner = ApplierPluginRunner(data=data, db_name='missing',
                                         registry_profile=False)
            self.assertTrue(runner.run('probe', keys=[KEY]))
            read.assert_not_called()
