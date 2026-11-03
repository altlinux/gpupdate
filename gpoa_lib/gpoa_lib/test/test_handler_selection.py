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
