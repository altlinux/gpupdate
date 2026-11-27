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

"""Optional dictionary probes must not report ordinary registry values as errors."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gpoa_lib.frontend.firefox_applier import create_dict, firefox_applier
from gpoa_lib.frontend.thunderbird_applier import thunderbird_applier
from gpoa_lib.storage.dconf_registry import Dconf_registry, get_mod_previous_value
from gpoa_lib.util.util import try_dict_to_literal_eval


class OptionalDictionaryTests(unittest.TestCase):
    def test_typed_values_do_not_enter_the_literal_parser_or_log_errors(self):
        for value in (0, 1, False, True, None, [], ['first', 'second'], {}, {'key': 1}, b'0'):
            with self.subTest(value=value), \
                    patch('gpoa_lib.util.util.ast.literal_eval') as parse, \
                    patch('gpoa_lib.util.util.log') as log:
                self.assertIsNone(try_dict_to_literal_eval(value))
                parse.assert_not_called()
                log.assert_not_called()

    def test_optional_non_dictionary_strings_are_quiet(self):
        for value in ('', '0', 'True', 'None', "['first', 'second']", 'https://example.test',
                      '{broken}', "{'private': NEVER_LOG_THIS}"):
            with self.subTest(value=value), patch('gpoa_lib.util.util.log') as log:
                self.assertIsNone(try_dict_to_literal_eval(value))
                log.assert_not_called()

    def test_dictionary_literals_keep_legacy_syntax_and_empty_objects(self):
        for value, expected in (("{'enabled': True}", {'enabled': True}),
                                ('  ({"enabled": False})  ', {'enabled': False}),
                                ('{\n"nested": {"value": 0}\n}', {'nested': {'value': 0}}),
                                ('{}', {})):
            with self.subTest(value=value):
                self.assertEqual(try_dict_to_literal_eval(value), expected)


class SourceMetadataDictionaryTests(unittest.TestCase):
    source = 'Source/Software/Policies/Mozilla/Firefox'
    key = 'DisableAppUpdate'

    def setUp(self):
        self.data = {}
        self.enterContext(patch.object(Dconf_registry, '_dconf_db', self.data))
        self.optional_log = self.enterContext(patch('gpoa_lib.util.util.log'))
        self.metadata_log = self.enterContext(patch('gpoa_lib.storage.dconf_registry.log'))

    def test_missing_metadata_is_not_an_error(self):
        for data in ({}, {self.source: {}}):
            with self.subTest(data=data):
                self.data.clear()
                self.data.update(data)
                self.assertIsNone(get_mod_previous_value(self.source, self.key))
                self.optional_log.assert_not_called()
                self.metadata_log.assert_not_called()

    def test_valid_metadata_preserves_original_values_including_false_and_empty(self):
        for original in (0, False, '', [], {}, None, {'nested': [False, 0]}):
            with self.subTest(original=original):
                self.data[self.source] = {self.key: repr({'mod_previous_value': original})}
                result = get_mod_previous_value(self.source, self.key)
                self.assertEqual(result, original)
                self.assertIs(type(result), type(original))
                self.optional_log.assert_not_called()
                self.metadata_log.assert_not_called()

    def test_empty_dictionary_is_valid_metadata_without_a_previous_value(self):
        self.data[self.source] = {self.key: '{}'}
        self.assertIsNone(get_mod_previous_value(self.source, self.key))
        self.optional_log.assert_not_called()
        self.metadata_log.assert_not_called()

    def test_bad_metadata_logs_the_key_but_never_the_value_or_parser_exception(self):
        for value in (0, None, {}, [], '0', '[]', "{'private': NEVER_LOG_THIS}"):
            with self.subTest(value=value):
                self.optional_log.reset_mock()
                self.metadata_log.reset_mock()
                self.data[self.source] = {self.key: value}
                self.assertIsNone(get_mod_previous_value(self.source, self.key))
                self.optional_log.assert_not_called()
                self.metadata_log.assert_called_once()
                code, details = self.metadata_log.call_args.args
                self.assertEqual(code, 'D274')
                self.assertEqual(details['key'], self.source + '/' + self.key)
                self.assertEqual(details['exc'], 'Expected a serialized dictionary')
                self.assertEqual(set(details), {'key', 'exc'})


class MozillaDictionaryProbeTests(unittest.TestCase):
    def test_native_zero_keeps_its_policy_value_without_a_dictionary_error(self):
        for browser in ('Firefox', 'Thunderbird'):
            with self.subTest(browser=browser):
                branch = 'Software/Policies/Mozilla/' + browser
                entry = SimpleNamespace(hive_key=branch + '/DisableAppUpdate',
                                        keyname=branch, valuename='DisableAppUpdate',
                                        data=0, type=4)
                with patch('gpoa_lib.util.util.log') as log:
                    result = create_dict([entry], branch)
                self.assertEqual(result, {'policies': {'DisableAppUpdate': False}})
                log.assert_not_called()

    def test_both_appliers_preserve_their_json_without_optional_parse_errors(self):
        values = [
            ('NativeFalse', 0, 4, False),
            ('NativeTrue', 1, 4, True),
            ('StringFalse', '0', 4, False),
            ('StringTrue', '1', 4, True),
            ('HomepageURL', 'https://example.test/start', 1, 'https://example.test/start'),
            ('ListPolicy', ['first', 'second'], 7, ['first', 'second']),
            ('NestedPolicy', " ({'enabled': True}) ", 1, {'enabled': True}),
            ('ExtensionSettings', '{\n"*": {"installation_mode": "blocked"}\n}', 7,
             {'*': {'installation_mode': 'blocked'}}),
            ('EmptyObjectText', '{}', 1, '{}'),
            ('MalformedObjectText', "{'text': incomplete}", 1, '{"text": incomplete}'),
        ]
        for cls, browser, keys, destination in (
                (firefox_applier, 'Firefox', 'firefox_keys', 'firefox'),
                (thunderbird_applier, 'Thunderbird', 'thunderbird_keys', 'thunderbird')):
            with self.subTest(browser=browser), TemporaryDirectory() as directory:
                branch = 'Software/Policies/Mozilla/' + browser
                applier = cls.__new__(cls)
                setattr(applier, '_' + cls.__name__ + '__module_enabled', True)
                setattr(applier, '_' + cls.__name__ + '__' + destination + '_policies', directory)
                setattr(applier, keys, [SimpleNamespace(
                    hive_key=branch + '/' + name, keyname=branch,
                    valuename=name, data=value, type=kind) for name, value, kind, expected in values])
                with patch('gpoa_lib.util.util.log') as log:
                    result = applier.apply()
                self.assertEqual(result.status, 'applied')
                self.assertEqual(result.failed_count, 0)
                self.assertEqual(json.loads(Path(directory, 'policies.json').read_text()),
                                 {'policies': {name: expected for name, value, kind, expected in values}})
                log.assert_not_called()
