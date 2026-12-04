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

"""Batch application truthiness never upgrades partial or uncovered results."""

import unittest

from gpoa_lib.applier_result import ApplierResult, ItemStatus
from gpoa_lib.batch_result import BatchApplyResult, HandlerApplyResult
from gpoa_lib.result import Result


class BatchResultTests(unittest.TestCase):
    def group(self, name, key, status='applied'):
        report = ApplierResult(name, status)
        return HandlerApplyResult(name, (key,),
                                  Result(status == 'applied', data=report))

    def test_only_complete_positive_coverage_is_truthy(self):
        group = self.group('first', 'Software/First/Flag')
        report = BatchApplyResult(group.keys, {group.keys[0]: group.name},
                                  (group,))
        self.assertTrue(report)
        report.routes.clear()
        self.assertFalse(report)

    def test_partial_and_negative_reports_keep_their_original_diagnostics(self):
        first = self.group('first', 'Software/First/Flag')
        second = self.group('second', 'Software/Second/Flag', 'partial')
        second.result.data.items = [ItemStatus('file', 'set', 'failed',
                                               'fixture failure')]
        report = BatchApplyResult(
            first.keys + second.keys,
            {first.keys[0]: first.name, second.keys[0]: second.name},
            (first, second))
        self.assertFalse(report)
        self.assertEqual(report.status, 'partial')
        self.assertEqual(report.to_dict()['results'][1]['report']['items'][0]
                         ['detail'], 'fixture failure')

    def test_empty_preflight_and_unsupported_batches_are_not_success(self):
        self.assertFalse(BatchApplyResult(()))
        group = self.group('first', 'Software/First/Flag', 'not_implemented')
        report = BatchApplyResult(group.keys, {group.keys[0]: group.name},
                                  (group,))
        self.assertEqual(report.status, 'not_implemented')
        self.assertFalse(report)
        report.errors['selection'] = 'fixture preflight error'
        self.assertEqual(report.status, 'failed')
