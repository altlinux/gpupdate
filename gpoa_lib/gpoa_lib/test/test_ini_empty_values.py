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

"""Opt-in empty INI serialization through the real file and policy appliers."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.frontend.appliers.ini_file import Ini_file
from gpoa_lib.frontend.ini_applier import ini_applier, ini_applier_user
from gpoa_lib.storage.dynamic_attributes import DynamicAttributes
from gpoa_lib.util.gpoa_ini_parsing import GpoaConfigObj


REGISTRY_PATH = '/Software/BaseALT/Policies/GPUpdate/'
WRITE_EMPTY_PATH = REGISTRY_PATH + 'IniFilesWriteEmptyValues'


class _IniTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'test.ini'
        logger = patch('gpoa_lib.frontend.appliers.ini_file.log')
        logger.start()
        self.addCleanup(logger.stop)

    def item(self, **kwargs):
        attributes = dict(path=str(self.path), action='U', section='global',
                          property='param', value='', uid='ini-empty-value',
                          disabled=False, apply_once=False, bypass_errors=False)
        attributes.update(kwargs)
        return DynamicAttributes(**attributes)


class IniEmptyValuesTestCase(_IniTestCase):
    def test_default_preserves_quoted_empty_values(self):
        result = Ini_file(self.item(), secure_permissions=False)
        self.assertTrue(result.modified)
        self.assertEqual(self.path.read_bytes(), b'[global]\nparam = ""\n')

    def test_explicitly_disabled_preserves_quoted_empty_values(self):
        Ini_file(self.item(), secure_permissions=False, write_empty_values=False)
        self.assertEqual(self.path.read_bytes(), b'[global]\nparam = ""\n')

    def test_enabled_writes_empty_values_without_quotes(self):
        for action in ('C', 'U', 'R'):
            with self.subTest(action=action):
                self.path.unlink(missing_ok=True)
                result = Ini_file(self.item(action=action),
                                  secure_permissions=False,
                                  write_empty_values=True)
                self.assertTrue(result.modified)
                self.assertEqual(self.path.read_bytes(), b'[global]\nparam=\n')
                self.assertEqual(GpoaConfigObj(str(self.path))['global']['param'], '')

    def test_update_nonempty_value_to_empty(self):
        self.path.write_text('[global]\nparam=old\n')
        Ini_file(self.item(), secure_permissions=False, write_empty_values=True)
        self.assertEqual(self.path.read_bytes(), b'[global]\nparam=\n')

    def test_neighbor_update_preserves_empty_values_and_other_syntax(self):
        self.path.write_text('[global]\nparam= # empty\n'
                             'quoted="value # comment"\n'
                             'list="", item\nother=old\n')
        Ini_file(self.item(property='other', value='new'),
                 secure_permissions=False, write_empty_values=True)
        content = self.path.read_text()
        self.assertIn('param= # empty', content)
        self.assertIn('list = "", item', content)
        restored = GpoaConfigObj(str(self.path))['global']
        self.assertEqual(restored['param'], '')
        self.assertEqual(restored['quoted'], 'value # comment')
        self.assertEqual(restored['list'], ['', 'item'])
        self.assertEqual(restored['other'], 'new')

    def test_enabled_keeps_empty_root_level_key(self):
        Ini_file(self.item(section=''), allow_empty_sections=True,
                 secure_permissions=False, write_empty_values=True)
        self.assertEqual(self.path.read_bytes(), b'param=\n')

    def test_delete_uses_empty_value_setting_for_remaining_keys(self):
        self.path.write_text('[global]\nparam=\nother=old\n')
        Ini_file(self.item(action='D', property='other'),
                 secure_permissions=False, write_empty_values=True)
        self.assertEqual(self.path.read_bytes(), b'[global]\nparam=\n')

    def test_repeated_application_keeps_empty_value_unquoted(self):
        Ini_file(self.item(), secure_permissions=False, write_empty_values=True)
        before = self.path.read_bytes()
        result = Ini_file(self.item(), skip_if_matches=True,
                          secure_permissions=False, write_empty_values=True)
        self.assertFalse(result.modified)
        self.assertEqual(self.path.read_bytes(), before)

    def test_matching_legacy_empty_value_is_normalized_only_once(self):
        for section in ('global', ''):
            for action in ('C', 'U'):
                for old, new in (('param = ', 'param='),
                                 ('param= ', 'param='),
                                 ('param =', 'param='),
                                 ('param\t=\t', 'param='),
                                 ('param=""', 'param='),
                                 ('param = # empty', 'param= # empty')):
                    with self.subTest(section=section, action=action, source=old):
                        prefix = '[global]\n' if section else ''
                        self.path.write_text(prefix + old + '\n')
                        item = self.item(section=section, action=action)
                        result = Ini_file(item, allow_empty_sections=True,
                                          skip_if_matches=True,
                                          secure_permissions=False,
                                          write_empty_values=True)
                        self.assertTrue(result.modified)
                        expected = (prefix + new + '\n').encode()
                        self.assertEqual(self.path.read_bytes(), expected)
                        timestamp = self.path.stat().st_mtime_ns
                        repeated = Ini_file(item, allow_empty_sections=True,
                                            skip_if_matches=True,
                                            secure_permissions=False,
                                            write_empty_values=True)
                        self.assertFalse(repeated.modified)
                        self.assertEqual(self.path.read_bytes(), expected)
                        self.assertEqual(self.path.stat().st_mtime_ns, timestamp)

    def test_matching_value_does_not_normalize_unrelated_entries(self):
        for value, line in (('', 'param='), ('value', 'param=value')):
            with self.subTest(value=value):
                before = ('[global]\n' + line + '\nother = \n'
                          '[neighbor]\nparam = \n').encode()
                self.path.write_bytes(before)
                result = Ini_file(self.item(value=value), skip_if_matches=True,
                                  secure_permissions=False, write_empty_values=True)
                self.assertFalse(result.modified)
                self.assertEqual(self.path.read_bytes(), before)

    def test_normalization_preserves_quoted_keys_and_comments(self):
        self.path.write_text('; heading\n[global]\n"a=b" = # empty\n')
        item = self.item(property='a=b')
        result = Ini_file(item, skip_if_matches=True,
                          secure_permissions=False, write_empty_values=True)
        self.assertTrue(result.modified)
        expected = b'; heading\n[global]\n"a=b"= # empty\n'
        self.assertEqual(self.path.read_bytes(), expected)
        repeated = Ini_file(item, skip_if_matches=True,
                            secure_permissions=False, write_empty_values=True)
        self.assertFalse(repeated.modified)
        self.assertEqual(self.path.read_bytes(), expected)

    def test_normalization_preserves_bom_and_crlf(self):
        before = (b'\xef\xbb\xbf[global]\r\nparam = \r\n'
                  b'other = " keep = spaces "\r\n')
        self.path.write_bytes(before)
        result = Ini_file(self.item(), skip_if_matches=True,
                          secure_permissions=False, write_empty_values=True)
        self.assertTrue(result.modified)
        expected = (b'\xef\xbb\xbf[global]\r\nparam=\r\n'
                    b'other = " keep = spaces "\r\n')
        self.assertEqual(self.path.read_bytes(), expected)
        repeated = Ini_file(self.item(), skip_if_matches=True,
                            secure_permissions=False, write_empty_values=True)
        self.assertFalse(repeated.modified)
        self.assertEqual(self.path.read_bytes(), expected)

    def test_shared_parser_default_is_unchanged(self):
        config = GpoaConfigObj(['[global]', 'param='])
        self.assertEqual(config.write(), ['[global]', 'param = ""'])


class IniEmptyValuesSerializationTestCase(unittest.TestCase):
    def test_only_empty_scalars_use_the_compact_delimiter(self):
        config = GpoaConfigObj({'global': {
            'empty': '', 'space': ' ', 'value': 'left = right',
            'list': ['', 'item'], 'emptylist': [], 'semi': 'a;b',
        }}, indent_type='', write_empty_values=True)
        self.assertEqual(config.write(), [
            '[global]', 'empty=', 'space = " "', 'value = "left = right"',
            'list = "", item', 'emptylist = ,', 'semi = "a;b"',
        ])

    def test_nested_sections_keep_indentation_and_key_quoting(self):
        config = GpoaConfigObj([
            '; heading', '[outer]', '    [[inner]]',
            '        "g = key" = ', '        plain = value with spaces',
        ], write_empty_values=True)
        expected = ['; heading', '[outer]', '    [[inner]]',
                    '        "g = key"=', '        plain = value with spaces']
        self.assertEqual(config.write(), expected)
        restored = GpoaConfigObj(expected)
        self.assertEqual(restored['outer']['inner']['g = key'], '')
        self.assertEqual(restored['outer']['inner']['plain'], 'value with spaces')

    def test_unrepr_keeps_python_empty_string_syntax(self):
        config = GpoaConfigObj(['param = ""'], unrepr=True, write_empty_values=True)
        self.assertEqual(config.write(), ["param = ''"])
        self.assertEqual(GpoaConfigObj(config.write(), unrepr=True)['param'], '')


class IniEmptyValuesPolicyTestCase(_IniTestCase):
    def setUp(self):
        super().setUp()
        self.state = Mock()
        self.state.should_skip.return_value = False
        for target, kwargs in (
                ('GppStateManager', {'return_value': self.state}),
                ('check_enabled', {'return_value': True}),
                ('is_secure_permissions_enabled', {'return_value': False}),
                ('log', {})):
            mock = patch('gpoa_lib.frontend.ini_applier.' + target, **kwargs)
            mock.start()
            self.addCleanup(mock.stop)
        # Keep user-path expansion independent of domain and account services.
        expander = patch('gpoa_lib.frontend.appliers.ini_file.expand_windows_var',
                         side_effect=lambda path, username: path)
        expander.start()
        self.addCleanup(expander.stop)

    def applier(self, enabled, previous, username=None, **item_kwargs):
        flags = {}
        for name in ('IniFilesAllowUnquotedCommas', 'IniFilesAllowSpecialChars'):
            flags[REGISTRY_PATH + name] = '0'
            flags['/Previous' + REGISTRY_PATH + name] = '0'
        if enabled is not None:
            flags[WRITE_EMPTY_PATH] = enabled
        if previous is not None:
            flags['/Previous' + WRITE_EMPTY_PATH] = previous
        storage = Mock()
        storage.get_key_value.side_effect = flags.get
        storage.get_ini.return_value = [self.item(**item_kwargs)]
        if username is None:
            return ini_applier(storage)
        return ini_applier_user(storage, username)

    def test_disabled_or_unconfigured_preserves_old_behavior(self):
        for username in (None, 'alice'):
            for flag in (None, 0, '0', 2, 'true'):
                with self.subTest(username=username, flag=flag):
                    self.path.unlink(missing_ok=True)
                    self.applier(flag, flag, username).run()
                    self.assertEqual(self.path.read_bytes(), b'[global]\nparam = ""\n')

    def test_enabled_in_machine_and_user_contexts(self):
        for username in (None, 'alice'):
            for flag in (1, '1'):
                with self.subTest(username=username, flag=flag):
                    self.path.unlink(missing_ok=True)
                    self.applier(flag, flag, username).run()
                    self.assertEqual(self.path.read_bytes(), b'[global]\nparam=\n')

    def test_enabling_policy_rewrites_matching_quoted_value(self):
        for username in (None, 'alice'):
            for previous in (None, '0'):
                with self.subTest(username=username, previous=previous):
                    self.path.write_text('[global]\nparam = ""\n')
                    self.applier('1', previous, username).run()
                    self.assertEqual(self.path.read_bytes(), b'[global]\nparam=\n')

    def test_disabling_or_removing_policy_restores_quoted_value(self):
        for username in (None, 'alice'):
            for flag in ('0', None):
                with self.subTest(username=username, flag=flag):
                    self.path.write_text('[global]\nparam = \n')
                    self.applier(flag, '1', username).run()
                    self.assertEqual(self.path.read_bytes(), b'[global]\nparam = ""\n')

    def test_unchanged_policy_does_not_rewrite_matching_value(self):
        for username in (None, 'alice'):
            for flag, line in ((None, 'param = ""'), ('0', 'param = ""'),
                               ('1', 'param=')):
                with self.subTest(username=username, flag=flag):
                    before = '[global]\n' + line + '\n'
                    self.path.write_text(before)
                    with patch.object(GpoaConfigObj, 'write') as write:
                        self.applier(flag, flag, username).run()
                    write.assert_not_called()
                    self.assertEqual(self.path.read_text(), before)

    def test_unchanged_enabled_policy_normalizes_legacy_spelling_only_once(self):
        for username in (None, 'alice'):
            with self.subTest(username=username):
                self.path.write_text('[global]\nparam = \n')
                self.applier('1', '1', username).run()
                expected = b'[global]\nparam=\n'
                self.assertEqual(self.path.read_bytes(), expected)
                timestamp = self.path.stat().st_mtime_ns
                self.applier('1', '1', username).run()
                self.assertEqual(self.path.read_bytes(), expected)
                self.assertEqual(self.path.stat().st_mtime_ns, timestamp)

    def test_completed_once_only_item_keeps_legacy_spelling(self):
        self.state.should_skip.return_value = True
        for username in (None, 'alice'):
            with self.subTest(username=username):
                before = b'[global]\nparam = \n'
                self.path.write_bytes(before)
                self.applier('1', '1', username, apply_once=True).run()
                self.assertEqual(self.path.read_bytes(), before)
        self.state.mark_applied.assert_not_called()

    def test_formatting_change_does_not_reapply_completed_once_only_item(self):
        self.state.should_skip.return_value = True
        for username in (None, 'alice'):
            with self.subTest(username=username):
                before = '[global]\nparam = ""\n'
                self.path.write_text(before)
                self.applier('1', '0', username, apply_once=True).run()
                self.assertEqual(self.path.read_text(), before)
        self.state.mark_applied.assert_not_called()

    def test_first_once_only_application_uses_new_setting(self):
        for username in (None, 'alice'):
            with self.subTest(username=username):
                self.path.unlink(missing_ok=True)
                self.applier('1', '1', username, apply_once=True).run()
                self.assertEqual(self.path.read_bytes(), b'[global]\nparam=\n')
        self.assertEqual(self.state.mark_applied.call_count, 2)


class IniEmptyValuesWithdrawalTestCase(_IniTestCase):
    def test_withdrawal_uses_current_formatting_for_remaining_empty_values(self):
        for username in (None, 'alice'):
            for active in (False, True):
                with self.subTest(username=username, active=active):
                    self.path.write_text('[global]\nparam = \nother = old\n')
                    current = self.item(policy_guid='fixture-policy')
                    removed = self.item(uid='removed-neighbor', property='other',
                                        value='old', remove_policy=True,
                                        policy_guid='fixture-policy')
                    flags = {WRITE_EMPTY_PATH: 1, '/Previous' + WRITE_EMPTY_PATH: 1}
                    storage = Mock()
                    storage.get_key_value.side_effect = flags.get
                    storage.get_ini.return_value = [current] if active else []
                    with patch('gpoa_lib.frontend.ini_applier.check_enabled', return_value=True), \
                            patch('gpoa_lib.frontend.ini_applier.is_secure_permissions_enabled', return_value=False), \
                            patch('gpoa_lib.storage.gpp_state.get_current_gpo_guids', return_value={'fixture-policy'}), \
                            patch('gpoa_lib.storage.gpp_state.get_previous_elements', return_value=[dict(removed)]), \
                            patch('gpoa_lib.frontend.appliers.ini_file.expand_windows_var', side_effect=lambda path, user: path), \
                            patch('gpoa_lib.storage.gpp_state.expand_windows_var', side_effect=lambda path, user: path):
                        applier = (ini_applier(storage) if username is None else
                                   ini_applier_user(storage, username))
                        applier.run()
                    self.assertEqual(self.path.read_text(), '[global]\nparam=\n')

    def test_withdrawal_keeps_quoted_empty_values_when_disabled(self):
        self.path.write_text('[global]\nparam = \nother = old\n')
        removed = self.item(uid='removed-neighbor', property='other', value='old',
                            remove_policy=True, policy_guid='fixture-policy')
        storage = Mock()
        storage.get_key_value.return_value = None
        storage.get_ini.return_value = []
        with patch('gpoa_lib.frontend.ini_applier.check_enabled', return_value=True), \
                patch('gpoa_lib.frontend.ini_applier.is_secure_permissions_enabled', return_value=False), \
                patch('gpoa_lib.storage.gpp_state.get_current_gpo_guids', return_value={'fixture-policy'}), \
                patch('gpoa_lib.storage.gpp_state.get_previous_elements', return_value=[dict(removed)]), \
                patch('gpoa_lib.storage.gpp_state.expand_windows_var', side_effect=lambda path, user: path):
            ini_applier(storage).run()
        self.assertEqual(self.path.read_text(), '[global]\nparam = ""\n')
