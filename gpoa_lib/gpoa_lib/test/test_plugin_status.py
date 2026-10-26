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

from dataclasses import FrozenInstanceError
import json
import unittest

from gpoa_lib.plugin_status import PluginStatusItem, PluginStatusResult


class PluginStatusModelsTests(unittest.TestCase):
    def test_consumer_can_import_and_aggregate_status_from_the_package(self):
        from gpoa_lib import PluginStatusItem, PluginStatusResult, aggregate_status

        key = 'Software/Example/Flag'
        report = aggregate_status('example', [key], [PluginStatusItem(key, 'compliant')])
        self.assertIsInstance(report, PluginStatusResult)
        self.assertTrue(report.is_compliant)
        self.assertEqual(PluginStatusResult.from_dict(report.to_dict()), report)

    def item(self, **kwargs):
        fields = {'key': 'Software/Example/Flag', 'status': 'compliant'}
        fields.update(kwargs)
        return PluginStatusItem(**fields)

    def report(self, **kwargs):
        fields = {'name': 'example', 'status': 'compliant', 'items': [self.item()]}
        fields.update(kwargs)
        return PluginStatusResult(**fields)

    def test_typed_report_round_trips_through_json(self):
        report = PluginStatusResult(
            name='example', status='partial', detail='One setting differs',
            items=[
                PluginStatusItem(r'\Software\Example//First', 'compliant',
                                 data={'enabled': False, 'count': 0,
                                       'names': ['значение'], 'object': {'value': None}}),
                PluginStatusItem('Software/Example/Second', 'non_compliant',
                                 detail='Mode differs', data={'expected': 384, 'observed': 420}),
            ],
            metadata={'scope': 'machine'},
        )
        expected = {
            'schema_version': 1, 'name': 'example', 'status': 'partial',
            'detail': 'One setting differs', 'metadata': {'scope': 'machine'},
            'items': [
                {'key': 'Software/Example/First', 'status': 'compliant', 'detail': '',
                 'data': {'enabled': False, 'count': 0,
                          'names': ['значение'], 'object': {'value': None}}},
                {'key': 'Software/Example/Second', 'status': 'non_compliant',
                 'detail': 'Mode differs', 'data': {'expected': 384, 'observed': 420}},
            ],
        }
        self.assertEqual(report.to_dict(), expected)
        payload = json.loads(json.dumps(report.to_dict(), ensure_ascii=False, allow_nan=False))
        self.assertEqual(PluginStatusResult.from_dict(payload), report)
        self.assertEqual(PluginStatusItem.from_dict(expected['items'][0]), report.items[0])

    def test_only_compliance_status_tokens_are_accepted(self):
        for status in ('compliant', 'non_compliant', 'partial', 'error', 'not_implemented'):
            with self.subTest(status=status):
                item = PluginStatusItem('Software/Example/Flag', status, detail='Reason')
                self.assertEqual(PluginStatusResult('example', status, [item],
                                                    detail='Reason').status, status)
        for status in ('applied', 'failed', 'unknown', '', None, True, 1):
            with self.subTest(status=status):
                with self.assertRaises(ValueError):
                    PluginStatusItem('Software/Example/Flag', status, detail='Reason')
                with self.assertRaises(ValueError):
                    PluginStatusResult('example', status, detail='Reason')

    def test_non_compliant_verdicts_require_nonempty_text_reasons(self):
        for status in ('non_compliant', 'partial', 'error', 'not_implemented'):
            for detail in ('', ' \t\n', None, False, 1, []):
                with self.subTest(status=status, detail=detail):
                    with self.assertRaises(ValueError):
                        self.item(status=status, detail=detail)
                    with self.assertRaises(ValueError):
                        self.report(status=status, detail=detail)
        for detail in (None, False, 1, []):
            with self.subTest(detail=detail), self.assertRaises(ValueError):
                self.item(detail=detail)

    def test_model_headers_and_container_types_are_validated(self):
        bad_items = [
            {'key': ''}, {'key': 'Flag'}, {'key': '../Flag'}, {'key': 'Software/./Flag'},
            {'key': 'Software/Example/Flag\x00'}, {'key': None}, {'key': 1},
            {'data': None}, {'data': []}, {'data': ('value',)},
        ]
        for fields in bad_items:
            with self.subTest(item_fields=fields), self.assertRaises(ValueError):
                self.item(**fields)
        bad_reports = [
            {'name': ''}, {'name': ' \t'}, {'name': None}, {'name': 1}, {'name': 'bad\nname'},
            {'schema_version': True}, {'schema_version': 0}, {'schema_version': 2},
            {'schema_version': 1.0}, {'schema_version': '1'},
            {'items': None}, {'items': {}}, {'items': [None]}, {'items': ['compliant']},
            {'metadata': None}, {'metadata': []}, {'detail': None},
        ]
        for fields in bad_reports:
            with self.subTest(report_fields=fields), self.assertRaises(ValueError):
                self.report(**fields)

    def test_wire_payloads_require_exact_fields_and_json_container_shapes(self):
        for cls, payload in ((PluginStatusItem, self.item().to_dict()),
                             (PluginStatusResult, self.report().to_dict())):
            for field in payload:
                incomplete = dict(payload)
                del incomplete[field]
                with self.subTest(model=cls.__name__, missing=field), self.assertRaises(ValueError):
                    cls.from_dict(incomplete)
            extra = dict(payload, unknown='not part of the schema')
            with self.subTest(model=cls.__name__, extra=True), self.assertRaises(ValueError):
                cls.from_dict(extra)
            for invalid in (None, False, [], (), 'compliant'):
                with self.subTest(model=cls.__name__, payload_type=type(invalid)), \
                        self.assertRaises(ValueError):
                    cls.from_dict(invalid)
        payload = self.report().to_dict()
        payload['items'] = tuple(payload['items'])
        with self.assertRaises(ValueError):
            PluginStatusResult.from_dict(payload)

    def test_inputs_and_serialized_output_are_detached_recursively(self):
        facts = {'nested': {'values': [False, 0]}}
        metadata = {'notes': ['initial']}
        item = self.item(data=facts)
        items = [item]
        report = self.report(items=items, metadata=metadata)
        facts['nested']['values'].append('input changed')
        metadata['notes'].append('input changed')
        items.clear()
        self.assertEqual(item.data, {'nested': {'values': [False, 0]}})
        self.assertEqual(report.metadata, {'notes': ['initial']})
        self.assertEqual(len(report.items), 1)
        item.data['nested']['values'].append('item changed')
        self.assertEqual(report.items[0].data, {'nested': {'values': [False, 0]}})

        payload = report.to_dict()
        restored = PluginStatusResult.from_dict(payload)
        payload['items'][0]['data']['nested']['values'].append('output changed')
        payload['metadata']['notes'].append('output changed')
        self.assertEqual(restored.to_dict(), report.to_dict())
        self.assertEqual(report.items[0].data, {'nested': {'values': [False, 0]}})

    def test_default_fact_containers_are_not_shared(self):
        first, second = self.item(), self.item()
        first.data['value'] = 1
        self.assertEqual(second.data, {})
        left = PluginStatusResult('left', 'error', detail='No input')
        right = PluginStatusResult('right', 'error', detail='No input')
        left.metadata['value'] = 1
        self.assertEqual(right.metadata, {})

    def test_non_json_and_nonfinite_facts_are_rejected_without_coercion(self):
        class DictSubclass(dict):
            pass

        class IntSubclass(int):
            pass

        invalid_values = [b'bytes', bytearray(b'bytes'), {1}, (1, 2), object(),
                          float('nan'), float('inf'), float('-inf'),
                          {1: 'numeric key'}, DictSubclass(value=1), IntSubclass(1)]
        for value in invalid_values:
            with self.subTest(value_type=type(value).__name__):
                with self.assertRaises(ValueError):
                    self.item(data={'value': value})
                with self.assertRaises(ValueError):
                    self.report(metadata={'value': value})

    def test_cycles_are_rejected_but_shared_values_are_copied(self):
        cyclic_list = []
        cyclic_list.append(cyclic_list)
        cyclic_dict = {}
        cyclic_dict['self'] = cyclic_dict
        for value in (cyclic_list, cyclic_dict):
            with self.subTest(container_type=type(value).__name__), self.assertRaises(ValueError):
                self.item(data={'value': value})
        shared = ['value']
        item = self.item(data={'first': shared, 'second': shared})
        item.data['first'].append('changed')
        self.assertEqual(item.data['second'], ['value'])

    def test_one_mib_limit_counts_utf8_and_json_escaping(self):
        limit = 1024 * 1024
        empty = self.item(data={'text': ''}).to_dict()
        overhead = len(json.dumps(empty, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
        for char, encoded_size in (('x', 1), ('я', 2), ('\x00', 6), ('\\', 2)):
            count, padding = divmod(limit - overhead, encoded_size)
            text = char * count + 'x' * padding
            with self.subTest(encoded_size=encoded_size, char=repr(char)):
                item = self.item(data={'text': text})
                wire = json.dumps(item.to_dict(), ensure_ascii=False, separators=(',', ':'))
                self.assertEqual(len(wire.encode('utf-8')), limit)
                with self.assertRaises(ValueError):
                    self.item(data={'text': text + 'x'})

    def test_report_byte_limit_is_shared_by_items_and_metadata(self):
        item = self.item(data={'text': 'x' * (512 * 1024)})
        with self.assertRaises(ValueError):
            self.report(items=[item, item])
        with self.assertRaises(ValueError):
            self.report(items=[item], metadata={'text': 'x' * (512 * 1024)})

    def test_depth_limit_includes_the_complete_report_envelope(self):
        def nested(count):
            value = 0
            for _ in range(count):
                value = {'child': value}
            return value

        item = self.item(data=nested(31))
        self.assertIsInstance(item.to_dict(), dict)
        self.assertIsInstance(self.report(metadata=nested(31)).to_dict(), dict)
        for create in (lambda: self.item(data=nested(32)),
                       lambda: self.report(metadata=nested(32)),
                       lambda: self.report(items=[item])):
            with self.subTest(create=create), self.assertRaises(ValueError):
                create()

    def test_non_utf8_text_is_not_a_serializable_report(self):
        for create in (lambda: self.item(key='Software/Example/\ud800'),
                       lambda: self.item(detail='\ud800'),
                       lambda: self.item(data={'text': '\ud800'}),
                       lambda: self.item(data={'\ud800': 'value'}),
                       lambda: self.report(name='\ud800'),
                       lambda: self.report(metadata={'text': '\ud800'})):
            with self.subTest(create=create), self.assertRaises(ValueError):
                create()

    def test_truthiness_means_only_a_nonempty_compliant_report(self):
        for status in ('compliant', 'non_compliant', 'partial', 'error', 'not_implemented'):
            with self.subTest(status=status):
                item = self.item(status=status, detail='Reason')
                report = self.report(status=status, items=[item], detail='Reason')
                self.assertEqual(report.is_compliant, status == 'compliant')
                self.assertEqual(bool(report), status == 'compliant')
        for status in ('error', 'not_implemented'):
            with self.subTest(status=status):
                report = self.report(status=status, items=[], detail='No observation')
                self.assertFalse(report.is_compliant)
                self.assertFalse(report)

    def test_empty_and_contradictory_positive_verdicts_are_rejected(self):
        for status in ('compliant', 'non_compliant', 'partial'):
            with self.subTest(status=status), self.assertRaises(ValueError):
                self.report(status=status, items=[], detail='No observation')
        for status in ('non_compliant', 'partial', 'error', 'not_implemented'):
            item = self.item(status=status, detail='Reason')
            with self.subTest(item_status=status), self.assertRaises(ValueError):
                self.report(items=[item])

    def test_mutated_facts_are_revalidated_and_cannot_stay_truthy(self):
        report = self.report()
        report.items[0].data['bad'] = object()
        with self.assertRaises(ValueError):
            report.to_dict()
        self.assertFalse(report.is_compliant)
        self.assertFalse(report)
        report = self.report()
        report.metadata['self'] = report.metadata
        with self.assertRaises(ValueError):
            report.to_dict()
        self.assertFalse(report)

    def test_complete_report_round_trips_at_the_exact_byte_limit(self):
        limit = 1024 * 1024
        payload = self.report(metadata={'text': ''}).to_dict()
        overhead = len(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
        report = self.report(metadata={'text': 'x' * (limit - overhead)})
        wire = json.dumps(report.to_dict(), ensure_ascii=False, separators=(',', ':'))
        self.assertEqual(len(wire.encode('utf-8')), limit)
        self.assertEqual(PluginStatusResult.from_dict(json.loads(wire)), report)
        report.metadata['text'] += 'x'
        with self.assertRaises(ValueError):
            report.to_dict()
        self.assertFalse(report)

    def test_from_dict_revalidates_payload_contents(self):
        for field, value in (('schema_version', True), ('status', 'applied'),
                             ('detail', None), ('metadata', {'value': float('nan')})):
            payload = self.report().to_dict()
            payload[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                PluginStatusResult.from_dict(payload)
        payload = self.report().to_dict()
        payload['items'][0]['data']['self'] = payload
        with self.assertRaises(ValueError):
            PluginStatusResult.from_dict(payload)

    def test_json_numeric_values_keep_their_types(self):
        facts = {'unsigned': 2 ** 64 - 1, 'signed': -(2 ** 63),
                 'fraction': 1.25, 'negative_zero': -0.0, 'flag': False}
        item = PluginStatusItem.from_dict(json.loads(json.dumps(self.item(data=facts).to_dict())))
        self.assertEqual(item.data, facts)
        for key in ('unsigned', 'signed'):
            self.assertIs(type(item.data[key]), int)
        self.assertIs(type(item.data['fraction']), float)
        self.assertIs(type(item.data['flag']), bool)
        self.assertEqual(json.dumps(item.data['negative_zero']), '-0.0')

    def test_verdict_headers_and_item_membership_are_immutable(self):
        report = self.report()
        for model, field, value in ((report, 'status', 'error'), (report, 'items', ()),
                                    (report.items[0], 'status', 'error'),
                                    (report.items[0], 'key', 'Software/Other/Flag')):
            with self.subTest(field=field), self.assertRaises(FrozenInstanceError):
                setattr(model, field, value)
        self.assertIsInstance(report.items, tuple)

    def test_diagnostics_do_not_stringify_rejected_values_or_echo_facts(self):
        marker = 'private-value-must-not-appear'

        class RejectedValue:
            def __repr__(self):
                raise AssertionError('Value must not be represented')

            def __deepcopy__(self, memo):
                raise AssertionError('Value must not execute a copy hook')

        for create in (lambda: self.item(data={'secret': RejectedValue()}),
                       lambda: self.report(metadata={'secret': RejectedValue()}),
                       lambda: self.item(data={marker: object()}),
                       lambda: PluginStatusResult.from_dict({marker: object()})):
            with self.subTest(create=create), self.assertRaises(ValueError) as caught:
                create()
            self.assertNotIn(marker, str(caught.exception))
        item = self.item(detail=marker, data={'secret': marker})
        report = self.report(items=[item], detail=marker, metadata={'secret': marker})
        self.assertNotIn(marker, repr(item))
        self.assertNotIn(marker, repr(report))

    def test_clearly_oversized_containers_and_integers_are_rejected(self):
        for value in ([None] * (1024 * 1024), 1 << (4 * 1024 * 1024 + 1)):
            with self.subTest(value_type=type(value).__name__), self.assertRaises(ValueError):
                self.item(data={'value': value})
