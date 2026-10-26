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

import dataclasses
import unittest
from unittest.mock import Mock

from gpoa_lib.execution_context import ExecutionContext
from gpoa_lib.frontend.applier_frontend import check_enabled
from gpoa_lib.storage.storage_adapter import StorageAdapter


class ExecutionContextTests(unittest.TestCase):
    def test_policy_is_the_default_and_context_is_immutable(self):
        context = ExecutionContext()
        self.assertEqual(context.activation, 'policy')
        self.assertFalse(context.is_explicit)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            context.activation = 'explicit'
        for mode in (None, True, 'force', 'EXPLICIT', {}):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                ExecutionContext(mode)

    def test_policy_enablement_matrix_is_unchanged(self):
        branch = 'Software/BaseALT/Policies/GPUpdate'
        cases = [({}, True, False), ({}, False, True),
                 ({'GlobalExperimental': 1}, True, True),
                 ({'NTPApplier': 0, 'GlobalExperimental': 1}, True, False),
                 ({'NTPApplier': 1, 'GlobalExperimental': 0}, True, True)]
        for flags, experimental, expected in cases:
            storage = StorageAdapter.from_dict({branch: flags})
            with self.subTest(flags=flags, experimental=experimental):
                self.assertEqual(check_enabled(storage, 'NTPApplier', experimental), expected)
                self.assertEqual(check_enabled(storage, 'NTPApplier', experimental,
                                               execution_context=ExecutionContext()), expected)

    def test_explicit_activation_does_not_read_or_modify_policy_flags(self):
        storage = Mock()
        storage.get_key_value.side_effect = AssertionError('Policy flags must not be read')
        self.assertTrue(check_enabled(storage, 'NTPApplier', True,
                                      execution_context=ExecutionContext('explicit')))
        storage.get_key_value.assert_not_called()

    def test_policy_data_cannot_supply_an_execution_context(self):
        with self.assertRaises(TypeError):
            check_enabled(Mock(), 'NTPApplier', True,
                          execution_context={'activation': 'explicit'})
