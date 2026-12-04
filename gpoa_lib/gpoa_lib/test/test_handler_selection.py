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

"""Selection preserves complete inputs and declared dependencies."""

import unittest

from gpoa_lib import PluginRegistration
from gpoa_lib.storage.policy_source import select_handler_data


BRANCH = 'Software/Example'


class HandlerSelectionTests(unittest.TestCase):
    def setUp(self):
        self.data = {BRANCH: {'Enabled': 1, 'Setting': {'nested': [True, 0]}}}

    def test_branch_mode_requires_the_complete_configured_input(self):
        with self.assertRaises(ValueError):
            select_handler_data(self.data, (BRANCH,), [BRANCH + '/Setting'],
                                selection_mode='branch')
        result = select_handler_data(
            self.data, (BRANCH,), [BRANCH + '/Enabled', BRANCH + '/Setting'],
            selection_mode='branch')
        self.assertEqual(result, self.data)

    def test_exact_selection_preserves_and_detaches_structured_values(self):
        result = select_handler_data(self.data, (BRANCH,),
                                     [BRANCH + '/Setting'])
        self.assertEqual(result, {BRANCH: {'Setting': {'nested': [True, 0]}}})
        result[BRANCH]['Setting']['nested'].append('changed')
        self.assertEqual(self.data[BRANCH]['Setting']['nested'], [True, 0])

    def test_selection_modes_are_explicit_not_arbitrary_truthy_values(self):
        self.assertEqual(PluginRegistration('example', 'entry', (BRANCH,))
                         .selection_mode, 'branch')
        with self.assertRaises(ValueError):
            PluginRegistration('example', 'entry', (BRANCH,),
                               selection_mode='guess')

    def test_dependencies_must_be_selected_not_only_present_in_source(self):
        with self.assertRaises(ValueError):
            select_handler_data(self.data, (BRANCH,), [BRANCH + '/Setting'],
                                required_keys=(BRANCH + '/Enabled',))
        self.assertEqual(select_handler_data(
            self.data, (BRANCH,), required_keys=(BRANCH + '/Enabled',)),
            self.data)

    def test_dependency_declarations_are_detached_and_branch_bounded(self):
        required = [BRANCH + '/Enabled']
        entry = PluginRegistration('example', 'entry', (BRANCH,),
                                   required_keys=required)
        required.clear()
        self.assertEqual(entry.required_keys, (BRANCH + '/Enabled',))
        for keys in ([BRANCH + '/Enabled', BRANCH.lower() + '/enabled'],
                     ['Software/Other/Flag']):
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                PluginRegistration('example', 'entry', (BRANCH,),
                                   required_keys=keys)
