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

import json
import unittest

from gpoa_lib.plugin_status import PluginStatusItem, aggregate_status


class PluginStatusAggregationTests(unittest.TestCase):
    FIRST = 'Software/Example/First'
    SECOND = 'Software/Example/Second'

    def item(self, key, status='compliant', **kwargs):
        fields = {'key': key, 'status': status,
                  'detail': '' if status == 'compliant' else 'Observation reason'}
        fields.update(kwargs)
        return PluginStatusItem(**fields)

    def test_complete_compliant_observations_produce_a_truthy_report(self):
        report = aggregate_status('example', [self.FIRST, self.SECOND],
                                  [self.item(self.FIRST), self.item(self.SECOND)])
        self.assertEqual(report.status, 'compliant')
        self.assertEqual([item.key for item in report.items], [self.FIRST, self.SECOND])
        self.assertTrue(report.is_compliant)
        self.assertTrue(report)

    def test_all_verdict_pairs_follow_the_precedence_table(self):
        statuses = ('compliant', 'non_compliant', 'partial', 'error', 'not_implemented')
        expected = (
            ('compliant', 'partial', 'partial', 'error', 'not_implemented'),
            ('partial', 'non_compliant', 'partial', 'error', 'not_implemented'),
            ('partial', 'partial', 'partial', 'error', 'not_implemented'),
            ('error', 'error', 'error', 'error', 'error'),
            ('not_implemented', 'not_implemented', 'not_implemented', 'error', 'not_implemented'),
        )
        for row, first in enumerate(statuses):
            for column, second in enumerate(statuses):
                with self.subTest(first=first, second=second):
                    items = [self.item(self.FIRST, first), self.item(self.SECOND, second)]
                    report = aggregate_status('example', [self.FIRST, self.SECOND], items)
                    self.assertEqual(report.status, expected[row][column])
                    self.assertEqual(report.items, tuple(items))
                    self.assertEqual(bool(report), expected[row][column] == 'compliant')
                    if report.status != 'compliant':
                        self.assertTrue(report.detail.strip())

    def test_selection_controls_item_order_and_canonical_key_spelling(self):
        keys = [r'\Software\Example//First', 'SOFTWARE/Example/Second']
        items = [self.item('software/example/second'), self.item('software/example/first')]
        report = aggregate_status('example', keys, items)
        self.assertEqual([item.key for item in report.items],
                         [self.FIRST, 'SOFTWARE/Example/Second'])
        self.assertEqual(keys, [r'\Software\Example//First', 'SOFTWARE/Example/Second'])
        self.assertEqual(items[0].key, 'software/example/second')

    def test_invalid_or_empty_selections_return_error_without_items(self):
        invalid = [None, [], (), self.FIRST, {}, {self.FIRST}, [None], [True],
                   ['Flag'], ['../Flag'], ['Software/./Flag'], ['Software/Flag\x00'],
                   ['Software/Flag\ud800'], [self.FIRST, self.FIRST.lower()]]
        for keys in invalid:
            with self.subTest(keys=keys):
                report = aggregate_status('example', keys, [self.item(self.FIRST)])
                self.assertEqual(report.status, 'error')
                self.assertEqual(report.items, ())
                self.assertTrue(report.detail.strip())
                self.assertFalse(report)

    def test_contract_error_reasons_identify_the_failed_check(self):
        known = self.item(self.FIRST)
        cases = (
            ([self.FIRST, self.SECOND], [known], {}, 'missing'),
            ([self.FIRST], [known, known], {}, 'duplicate'),
            ([self.FIRST], [known, self.item(self.SECOND)], {}, 'unselected'),
            ([self.FIRST], [known, None], {}, 'invalid'),
            ([self.FIRST], [known], {'detail': None}, 'detail'),
        )
        for keys, items, fields, reason in cases:
            with self.subTest(reason=reason):
                report = aggregate_status('example', keys, items, **fields)
                self.assertEqual(report.status, 'error')
                self.assertIn(reason, report.detail.lower())

    def test_missing_results_are_errors_and_keep_known_violations(self):
        known = self.item(self.FIRST, 'non_compliant', detail='Mode differs',
                          data={'expected': 384, 'observed': 420})
        report = aggregate_status('example', [self.FIRST, self.SECOND], [known])
        self.assertEqual(report.status, 'error')
        self.assertEqual(report.items[0], known)
        self.assertEqual(report.items[1].key, self.SECOND)
        self.assertEqual(report.items[1].status, 'error')
        self.assertTrue(report.items[1].detail.strip())
        self.assertEqual(report.items[1].data, {})
        self.assertFalse(report)

    def test_empty_failure_reports_explicitly_cover_each_known_key(self):
        for status in ('error', 'not_implemented'):
            with self.subTest(status=status):
                report = aggregate_status('example', [self.FIRST, self.SECOND], (),
                                          status=status, detail='Checker unavailable')
                self.assertEqual(report.status, status)
                self.assertEqual([item.key for item in report.items], [self.FIRST, self.SECOND])
                self.assertEqual([item.status for item in report.items], [status, status])
                self.assertEqual([item.detail for item in report.items],
                                 ['Checker unavailable', 'Checker unavailable'])
                self.assertEqual(report.detail, 'Checker unavailable')
                self.assertFalse(report)

    def test_duplicate_results_are_not_resolved_by_first_or_last_wins(self):
        known = self.item(self.SECOND, 'not_implemented')
        duplicates = [self.item(self.FIRST, data={'secret': 'duplicate-one'}),
                      self.item(self.FIRST.lower(), 'non_compliant',
                                data={'secret': 'duplicate-two'})]
        for items in (duplicates + [known], list(reversed(duplicates)) + [known]):
            with self.subTest(first_status=items[0].status):
                report = aggregate_status('example', [self.FIRST, self.SECOND], items)
                self.assertEqual(report.status, 'error')
                self.assertEqual(report.items[0].status, 'error')
                self.assertIn('Duplicate', report.items[0].detail)
                self.assertEqual(report.items[0].data, {})
                self.assertEqual(report.items[1], known)
                self.assertNotIn('duplicate-one', str(report.to_dict()))
                self.assertNotIn('duplicate-two', str(report.to_dict()))

    def test_foreign_results_cannot_be_silently_ignored_or_disclosed(self):
        marker = 'foreign-private-observation'
        known = self.item(self.FIRST)
        foreign = self.item('Software/Other/' + marker, detail=marker,
                            data={'secret': marker})
        report = aggregate_status('example', [self.FIRST], [known, foreign])
        self.assertEqual(report.status, 'error')
        self.assertEqual(report.items, (known,))
        self.assertNotIn(marker, str(report.to_dict()))
        self.assertFalse(report)

    def test_claimed_overall_verdict_is_checked_against_the_items(self):
        statuses = ('compliant', 'non_compliant', 'partial', 'error', 'not_implemented')
        for observed in statuses:
            known = self.item(self.FIRST, observed)
            for claimed in statuses:
                with self.subTest(observed=observed, claimed=claimed):
                    report = aggregate_status('example', [self.FIRST], [known], status=claimed)
                    self.assertEqual(report.status, observed if observed == claimed else 'error')
                    self.assertEqual(report.items, (known,))
        for claimed in ('applied', '', True, 1, [], {}):
            with self.subTest(invalid_claim=claimed):
                report = aggregate_status('example', [self.FIRST], [self.item(self.FIRST)],
                                          status=claimed)
                self.assertEqual(report.status, 'error')
                self.assertFalse(report)

    def test_malformed_item_shapes_return_error_without_executing_object_hooks(self):
        class InvalidItem:
            @property
            def key(self):
                raise AssertionError('An untyped item must not be inspected')

            def __repr__(self):
                raise AssertionError('An untyped item must not be represented')

        for items in (None, False, self.FIRST, {}, {self.FIRST},
                      [None], [True], [{'key': self.FIRST}], [InvalidItem()]):
            with self.subTest(container_type=type(items).__name__):
                report = aggregate_status('example', [self.FIRST, self.SECOND], items)
                self.assertEqual(report.status, 'error')
                self.assertEqual([item.key for item in report.items], [self.FIRST, self.SECOND])
                self.assertEqual([item.status for item in report.items], ['error', 'error'])
                self.assertFalse(report)
        known = self.item(self.FIRST, 'non_compliant')
        report = aggregate_status('example', [self.FIRST, self.SECOND], [known, InvalidItem()])
        self.assertEqual(report.status, 'error')
        self.assertEqual(report.items[0], known)

    def test_report_facts_and_metadata_are_typed_and_detached(self):
        known = self.item(self.FIRST, data={'enabled': False, 'count': 0,
                                           'nested': {'names': ['значение']}})
        metadata = {'layer': 'runtime', 'notes': ['observed']}
        report = aggregate_status('example', (self.FIRST,), (known,),
                                  detail='Observation complete', metadata=metadata)
        self.assertEqual(report.detail, 'Observation complete')
        self.assertEqual(report.metadata, {'layer': 'runtime', 'notes': ['observed']})
        self.assertIs(type(report.items[0].data['enabled']), bool)
        self.assertIs(type(report.items[0].data['count']), int)
        known.data['nested']['names'].append('input changed')
        metadata['notes'].append('input changed')
        self.assertEqual(report.items[0].data['nested'], {'names': ['значение']})
        self.assertEqual(report.metadata['notes'], ['observed'])
        report.to_dict()['metadata']['notes'].append('wire changed')
        self.assertEqual(report.metadata['notes'], ['observed'])

    def test_corrupted_item_facts_become_key_errors_without_losing_other_results(self):
        cycle = []
        cycle.append(cycle)
        for bad in (object(), float('nan'), cycle, 'x' * (1024 * 1024)):
            with self.subTest(value_type=type(bad).__name__):
                known = self.item(self.FIRST, 'non_compliant')
                broken = self.item(self.SECOND)
                broken.data['private-observation'] = bad
                report = aggregate_status('example', [self.FIRST, self.SECOND], [known, broken])
                self.assertEqual(report.status, 'error')
                self.assertEqual(report.items[0], known)
                self.assertEqual(report.items[1].status, 'error')
                self.assertEqual(report.items[1].data, {})
                self.assertNotIn('private-observation', str(report.to_dict()))

    def test_invalid_report_fields_fail_closed_and_keep_valid_observations(self):
        cycle = {}
        cycle['self'] = cycle
        invalid_fields = ({'detail': None}, {'detail': False}, {'detail': []},
                          {'detail': 'private-observation\ud800'}, {'metadata': []},
                          {'metadata': {'private-observation': float('nan')}},
                          {'metadata': cycle})
        known = self.item(self.FIRST, 'non_compliant')
        for fields in invalid_fields:
            with self.subTest(field=next(iter(fields))):
                report = aggregate_status('example', [self.FIRST], [known], **fields)
                self.assertEqual(report.status, 'error')
                self.assertEqual(report.items, (known,))
                self.assertEqual(report.metadata, {})
                self.assertNotIn('private-observation', str(report.to_dict()))
                self.assertFalse(report)

    def test_contract_errors_discard_untrusted_report_level_details(self):
        marker = 'private-report-observation'
        known = self.item(self.FIRST)
        cases = (
            ([self.FIRST, self.SECOND], [known], None),
            ([self.FIRST], [known, known], None),
            ([self.FIRST], [known, self.item(self.SECOND)], None),
            ([self.FIRST], [known], 'non_compliant'),
            ([self.FIRST], [known], True),
        )
        for keys, items, status in cases:
            with self.subTest(item_count=len(items), status=status):
                report = aggregate_status('example', keys, items, status=status,
                                          detail=marker, metadata={'private': marker})
                self.assertEqual(report.status, 'error')
                self.assertEqual(report.metadata, {})
                self.assertNotIn(marker, str(report.to_dict()))

    def test_empty_observations_never_produce_vacuous_compliance(self):
        report = aggregate_status('example', [self.FIRST, self.SECOND], [])
        self.assertEqual(report.status, 'error')
        self.assertEqual([item.status for item in report.items], ['error', 'error'])
        self.assertFalse(report)

    def test_key_prefixes_are_not_exact_selected_keys(self):
        report = aggregate_status('example', [self.FIRST],
                                  [self.item(self.FIRST + '/Child', data={'foreign': True})])
        self.assertEqual(report.status, 'error')
        self.assertEqual([item.key for item in report.items], [self.FIRST])
        self.assertEqual(report.items[0].status, 'error')
        self.assertEqual(report.items[0].data, {})

    def test_one_key_can_describe_a_fully_checked_mixed_object_set(self):
        facts = {'counts': {'checked': 4, 'compliant': 3, 'non_compliant': 1},
                 'samples': [], 'details_truncated': True}
        report = aggregate_status('example', [self.FIRST],
                                  [self.item(self.FIRST, 'partial', data=facts)])
        self.assertEqual(report.status, 'partial')
        self.assertEqual(report.items[0].data, facts)
        self.assertFalse(report)

    def test_complete_report_size_limit_includes_metadata(self):
        known = self.item(self.FIRST)
        empty = aggregate_status('example', [self.FIRST], [known], metadata={'text': ''})
        overhead = len(json.dumps(empty.to_dict(), ensure_ascii=False,
                                  separators=(',', ':')).encode('utf-8'))
        text = 'x' * (1024 * 1024 - overhead)
        report = aggregate_status('example', [self.FIRST], [known], metadata={'text': text})
        wire = json.dumps(report.to_dict(), ensure_ascii=False, separators=(',', ':'))
        self.assertEqual(len(wire.encode('utf-8')), 1024 * 1024)
        self.assertEqual(report.status, 'compliant')
        oversized = aggregate_status('example', [self.FIRST], [known],
                                     metadata={'text': text + 'x'})
        self.assertEqual(oversized.status, 'error')
        self.assertEqual(oversized.items, (known,))
        self.assertEqual(oversized.metadata, {})

    def test_depth_limits_include_items_and_the_complete_report_envelope(self):
        def nested(count):
            value = 0
            for _ in range(count):
                value = {'child': value}
            return value

        allowed = self.item(self.FIRST, data=nested(29))
        report = aggregate_status('example', [self.FIRST], [allowed], metadata=nested(31))
        self.assertEqual(report.status, 'compliant')
        deep_metadata = aggregate_status('example', [self.FIRST], [allowed], metadata=nested(32))
        self.assertEqual(deep_metadata.status, 'error')
        self.assertEqual(deep_metadata.items, (allowed,))
        deep_item = aggregate_status('example', [self.FIRST],
                                     [self.item(self.FIRST, data=nested(30))])
        self.assertEqual(deep_item.status, 'error')
        self.assertEqual(deep_item.items[0].status, 'error')
        self.assertEqual(deep_item.items[0].data, {})

    def test_unrepresentable_input_returns_a_bounded_overall_error(self):
        limit = 1024 * 1024
        long_key = 'Software/' + 'x' * (limit - 4 - len('Software/'))
        cases = (([long_key], []), ([self.FIRST], [self.item(self.FIRST)] * limit))
        for keys, items in cases:
            with self.subTest(item_count=len(items)):
                report = aggregate_status('example', keys, items)
                self.assertEqual(report.status, 'error')
                self.assertEqual(report.items, ())
                self.assertTrue(report.detail.strip())
                self.assertFalse(report)
