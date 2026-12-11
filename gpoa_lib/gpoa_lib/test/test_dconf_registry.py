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

import shutil
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from gpoa_lib.storage.dconf_registry import (
    Dconf_registry,
    PregDconf,
    gplist,
    filter_dict_keys,
    find_preg_type,
    update_dict,
    convert_string_dconf,
    remove_empty_values,
    flatten_dictionary,
    encode_dconf_segment,
    decode_dconf_segment,
)


class PregDconfTestCase(unittest.TestCase):

    def test_attributes(self):
        p = PregDconf('Software/Key', 'valuename', 1, 'data')
        self.assertEqual(p.keyname, 'Software/Key')
        self.assertEqual(p.valuename, 'valuename')
        self.assertEqual(p.hive_key, 'Software/Key/valuename')
        self.assertEqual(p.type, 1)
        self.assertEqual(p.data, 'data')


class GplistTestCase(unittest.TestCase):

    def test_first_returns_element(self):
        gl = gplist([1, 2, 3])
        self.assertEqual(gl.first(), 1)

    def test_first_empty_list(self):
        gl = gplist()
        self.assertIsNone(gl.first())

    def test_count(self):
        gl = gplist([1, 2, 3])
        self.assertEqual(gl.count(), 3)

    def test_count_empty(self):
        gl = gplist()
        self.assertEqual(gl.count(), 0)


class LiteralRegistryNameEncodingTests(unittest.TestCase):
    def test_brackets_are_encoded_without_colliding_with_literal_escape_names(self):
        names = ('Name', 'Name[ru]', 'Name[de]', '1Name[ru]', '[Группа]',
                 'gpupdate-escseg-hex-4e616d655b72755d', 'gpupdate-escseg-Name[ru]')
        encoded = [encode_dconf_segment(name) for name in names]
        self.assertEqual(len(set(encoded)), len(names))
        for name, value in zip(names, encoded):
            with self.subTest(name=name):
                self.assertNotIn('[', value)
                self.assertNotIn(']', value)
                self.assertEqual(decode_dconf_segment(value), name)

    def test_malformed_literal_escapes_remain_literal(self):
        for suffix in ('', 'ff', '5', 'gg', '4e616d65', '5B72755D'):
            name = 'gpupdate-escseg-hex-' + suffix
            with self.subTest(name=name):
                self.assertEqual(decode_dconf_segment(name), name)


class SingleRegistryEntryTests(unittest.TestCase):
    path = '/Software/Example/Enabled'

    def setUp(self):
        self.enterContext(patch.multiple(
            Dconf_registry, _gpt_read_flag=False, _dconf_db={},
            _Dconf_registry__dconf_dict_flag=False,
            _Dconf_registry__dconf_dict={}, list_keys=[],
            _envprofile='system', _username=None,
            global_registry_dict={Dconf_registry._GpoPriority: {}},
        ))

    @staticmethod
    def process(output, error='', returncode=0):
        process = MagicMock(returncode=returncode)
        process.__enter__.return_value = process
        process.communicate.return_value = output, error
        process.poll.return_value = returncode
        return process

    def test_single_entry_retains_legacy_string_conversion(self):
        for output, expected in (
                ('1\n', '1'), ("'1'\n", '1'), ('0\n', '0'),
                ('true\n', 'true\n'), ('True\n', 'True'), ("''\n", ''),
                ("'None'\n", 'None'),
                ("['one', 'two']\n", "['one', 'two']")):
            with self.subTest(output=output), \
                    patch('subprocess.Popen', return_value=self.process(output)) as spawn:
                entry = Dconf_registry.get_single_entry(self.path)
                self.assertEqual(entry.data, expected)
                self.assertEqual(entry.keyname, 'Software/Example')
                self.assertEqual(entry.valuename, 'Enabled')
                self.assertEqual(entry.type, 1)
                self.assertEqual(spawn.call_count, 1)

    def test_loaded_profile_is_used_even_when_the_key_is_absent(self):
        Dconf_registry._Dconf_registry__dconf_dict_flag = True
        Dconf_registry._Dconf_registry__dconf_dict = {
            'Software/Example': {'Enabled': '0'},
        }
        with patch('subprocess.Popen', return_value=self.process('1\n')) as spawn:
            self.assertEqual(Dconf_registry.get_single_entry(self.path).data, '0')
            self.assertIsNone(Dconf_registry.get_single_entry('/Software/Example/Missing').data)
            self.assertIsNone(Dconf_registry.get_single_entry('/Software/Other/Missing'))
        self.assertEqual(spawn.call_count, 0)

    def test_single_entry_encodes_the_path_without_changing_the_registry_name(self):
        with patch('subprocess.Popen', return_value=self.process('1\n')) as spawn:
            entry = Dconf_registry.get_single_entry(r'\Software\Example\1Enabled')
        self.assertEqual(spawn.call_args.args[0], [
            'dconf', 'read', '/Software/Example/gpupdate-numseg-1Enabled',
        ])
        self.assertEqual(entry.keyname, 'Software/Example')
        self.assertEqual(entry.valuename, '1Enabled')

    def test_single_read_failure_retains_the_legacy_database_fallback(self):
        for output, error, returncode in (('1\n', 'read failed', 0), ('1\n', '', 1)):
            for cached, expected in ((None, None), (0, '0'), (1, '1')):
                with self.subTest(error=error, returncode=returncode, cached=cached):
                    Dconf_registry._dconf_db = {'Software/Example': {'Enabled': cached}}
                    process = self.process(output, error, returncode)
                    with patch('subprocess.Popen', return_value=process):
                        entry = Dconf_registry.get_single_entry(self.path)
                    if expected is None:
                        self.assertIsNone(entry)
                    else:
                        self.assertEqual(entry.data, expected)

    def test_unavailable_dconf_does_not_enable_an_absent_entry(self):
        with patch('subprocess.Popen', side_effect=FileNotFoundError('dconf')), \
                self.assertLogs(level='ERROR'):
            self.assertIsNone(Dconf_registry.get_single_entry(self.path))

    def test_absent_single_entry_does_not_restore_a_cached_value(self):
        Dconf_registry._dconf_db = {'Software/Example': {'Enabled': 1}}
        process = MagicMock(returncode=0)
        process.__enter__.return_value = process
        process.communicate.return_value = '', ''
        process.poll.return_value = 0
        with patch('subprocess.Popen', return_value=process):
            self.assertIsNone(Dconf_registry.get_single_entry(self.path))

    def test_timed_out_single_read_is_terminated_and_reaped(self):
        command = ['dconf', 'read', self.path]
        process = MagicMock(args=command, returncode=-9)
        process.__enter__.return_value = process
        process.communicate.side_effect = [
            subprocess.TimeoutExpired(command, 10), ('', ''),
        ]
        with patch('subprocess.Popen', return_value=process), \
                self.assertLogs(level='ERROR'):
            self.assertIsNone(Dconf_registry.get_single_entry(self.path))

        self.assertEqual(process.kill.call_count, 1)
        self.assertEqual(process.wait.call_count, 1)


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required for native single-entry tests')
class SingleRegistryEntryNativeTests(unittest.TestCase):
    def run_program(self, program):
        from gpoa_lib.test.test_storage_writer_native import StorageWriterNativeTests
        StorageWriterNativeTests.run_program(self, program)

    def test_single_entry_honors_locks_and_repeated_profile_layers_at_any_size(self):
        self.run_program('''
            import subprocess
            from pathlib import Path
            from unittest.mock import patch
            from gpoa_lib.storage import registry_factory
            branch = 'Software/Example'
            StorageWriter('local').write({branch: {'Enabled': 1},
                'Locks/' + branch: {'Enabled': 1}}).compile()
            Path('/etc/dconf/profile/system').write_text(
                'system-db:policy\\nsystem-db:local\\nsystem-db:policy\\n')
            for size in (0, 100, 3000):
                values = {'Enabled': 0, **{f'other{i}': i for i in range(size)}}
                StorageWriter('policy').clear().write({branch: values}).compile()
                storage = registry_factory()
                with patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spawn:
                    entry = storage.get_single_entry('/' + branch + '/Enabled')
                assert entry.data == '1', entry.data
                assert spawn.call_count == 1, spawn.call_count
        ''')

    def test_single_entry_does_not_populate_or_replace_the_full_profile_snapshot(self):
        self.run_program('''
            import subprocess
            from pathlib import Path
            from unittest.mock import patch
            from gpoa_lib.storage import registry_factory
            branch = 'Software/Example'
            Path('/etc/dconf/profile/system').write_text('system-db:policy\\n')
            writer = StorageWriter('policy').write({branch: {'Enabled': 0}})
            writer.compile()
            storage = registry_factory()
            assert storage.get_single_entry('/' + branch + '/Enabled').data == '0'
            writer.write({branch: {'Enabled': 1, 'Other': 42}}).compile()
            assert storage.get_hklm_entry('/' + branch + '/Other').data == '42'
            writer.write({branch: {'Enabled': 0}}).compile()
            with patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spawn:
                entry = storage.get_single_entry('/' + branch + '/Enabled')
            assert entry.data == '1', entry.data
            assert spawn.call_count == 0, spawn.call_count
        ''')


class DconfRegistryStateTestCase(unittest.TestCase):

    def setUp(self):
        Dconf_registry._info = {}
        Dconf_registry.global_registry_dict = {Dconf_registry._GpoPriority: {}}
        Dconf_registry.shortcuts = []
        Dconf_registry.folders = []
        Dconf_registry.files = []
        Dconf_registry.drives = []
        Dconf_registry.environmentvariables = []
        Dconf_registry.inifiles = []
        Dconf_registry.scripts = []
        Dconf_registry.printers = []
        Dconf_registry.networkshares = []

    def test_set_get_info(self):
        Dconf_registry.set_info('key1', 'value1')
        self.assertEqual(Dconf_registry.get_info('key1'), 'value1')

    def test_get_info_missing(self):
        self.assertIsNone(Dconf_registry.get_info('nonexistent'))

    def test_wipe_hklm(self):
        Dconf_registry.global_registry_dict['test'] = 'data'
        Dconf_registry.wipe_hklm()
        keys = list(Dconf_registry.global_registry_dict.keys())
        self.assertEqual(len(keys), 1)
        self.assertIn(Dconf_registry._GpoPriority, keys)

    def test_wipe_user_delegates(self):
        Dconf_registry.global_registry_dict['test'] = 'data'
        Dconf_registry.wipe_user()
        keys = list(Dconf_registry.global_registry_dict.keys())
        self.assertEqual(len(keys), 1)


class DconfRegistryFilterTestCase(unittest.TestCase):

    def setUp(self):
        Dconf_registry.global_registry_dict = {
            Dconf_registry._GpoPriority: {},
            'Software/BaseALT/Policies/Control': {
                'sshd-gssapi-auth': '1',
                'writeable': '0',
            },
            'Software/BaseALT/Policies/KDE': {
                'wallpaper': '/usr/share/wallpapers/test',
            },
        }

    def test_filter_entries_prefix(self):
        result = Dconf_registry.filter_entries('Software/BaseALT/Policies/Control')
        self.assertTrue(len(result) > 0)

    def test_filter_hklm_returns_gplist(self):
        result = Dconf_registry.filter_hklm_entries('Software/BaseALT/Policies/Control')
        self.assertIsInstance(result, gplist)

    def test_filter_hklm_returns_pregdconf(self):
        result = Dconf_registry.filter_hklm_entries('Software/BaseALT/Policies/Control')
        if result:
            self.assertIsInstance(result[0], PregDconf)

    def test_filter_entries_no_match(self):
        result = Dconf_registry.filter_entries('Software/Nonexistent')
        self.assertEqual(len(result), 0)

    def test_get_entry_found(self):
        Dconf_registry._gpt_read_flag = True
        result = Dconf_registry.get_entry('Software/BaseALT/Policies/Control/sshd-gssapi-auth')
        self.assertIsNotNone(result)

    def test_get_entry_not_found(self):
        Dconf_registry._gpt_read_flag = True
        result = Dconf_registry.get_entry('Software/Nonexistent/key')
        self.assertIsNone(result)

    def test_check_enable_key_true(self):
        Dconf_registry._gpt_read_flag = True
        Dconf_registry.global_registry_dict['Software/Test'] = {'enabled': '1'}
        self.assertTrue(Dconf_registry.check_enable_key('Software/Test/enabled'))

    def test_check_enable_key_false(self):
        Dconf_registry._gpt_read_flag = True
        Dconf_registry.global_registry_dict['Software/Test'] = {'enabled': '0'}
        self.assertFalse(Dconf_registry.check_enable_key('Software/Test/enabled'))

    def tearDown(self):
        Dconf_registry._gpt_read_flag = False


class DconfRegistryAddGetTestCase(unittest.TestCase):

    def setUp(self):
        Dconf_registry.shortcuts = []
        Dconf_registry.folders = []
        Dconf_registry.files = []
        Dconf_registry.environmentvariables = []

    def test_add_and_get_shortcut(self):
        obj = type('Obj', (), {'path': '/test', 'disabled': False, 'filters': []})()
        Dconf_registry.add_shortcut(obj, 'TestPolicy')
        result = Dconf_registry.get_shortcuts()
        self.assertEqual(len(result), 1)

    def test_add_and_get_folder(self):
        obj = type('Obj', (), {'path': '/tmp/test', 'disabled': False, 'filters': []})()
        Dconf_registry.add_folder(obj, 'TestPolicy')
        result = Dconf_registry.get_folders()
        self.assertEqual(len(result), 1)

    def test_add_and_get_files(self):
        obj = type('Obj', (), {'path': '/tmp/file', 'disabled': False, 'filters': []})()
        Dconf_registry.add_file(obj, 'TestPolicy')
        result = Dconf_registry.get_files()
        self.assertEqual(len(result), 1)

    def test_add_and_get_envvars(self):
        obj = type('Obj', (), {'name': 'TEST', 'disabled': False, 'filters': []})()
        Dconf_registry.add_envvar(obj, 'TestPolicy')
        result = Dconf_registry.get_envvars()
        self.assertEqual(len(result), 1)

    def test_get_scripts_by_action(self):
        obj_startup = type('Obj', (), {'action': 'STARTUP', 'path': '/test'})()
        obj_logon = type('Obj', (), {'action': 'LOGON', 'path': '/test'})()
        Dconf_registry.add_script(obj_startup, 'TestPolicy')
        Dconf_registry.add_script(obj_logon, 'TestPolicy')
        startup = Dconf_registry.get_scripts('STARTUP')
        logon = Dconf_registry.get_scripts('LOGON')
        self.assertEqual(len(startup), 1)
        self.assertEqual(len(logon), 1)


class FilterDictKeysTestCase(unittest.TestCase):

    def test_exact_prefix(self):
        data = {
            'Software/BaseALT/Policies/Control/key1': 'val1',
            'Software/Other/key2': 'val2',
        }
        result = filter_dict_keys('Software/BaseALT/Policies/Control', data)
        self.assertEqual(len(result), 1)
        self.assertIn('Software/BaseALT/Policies/Control/key1', result)

    def test_no_match(self):
        data = {'Software/Other/key': 'val'}
        result = filter_dict_keys('Software/BaseALT', data)
        self.assertEqual(len(result), 0)

    def test_backslash_path(self):
        data = {r'SOFTWARE\BaseALT\Policies\Control\key': 'val'}
        result = filter_dict_keys(r'SOFTWARE\BaseALT\Policies\Control', data)
        self.assertEqual(len(result), 1)


class FindPregTypeTestCase(unittest.TestCase):

    def test_int_returns_4(self):
        self.assertEqual(find_preg_type(42), 4)

    def test_str_returns_1(self):
        self.assertEqual(find_preg_type('hello'), 1)


class UpdateDictTestCase(unittest.TestCase):

    def test_merge_nested(self):
        d1 = {'a': {'b': 1}}
        d2 = {'a': {'c': 2}}
        update_dict(d1, d2)
        self.assertEqual(d1, {'a': {'b': 1, 'c': 2}})

    def test_overwrite_value(self):
        d1 = {'a': 1}
        d2 = {'a': 2}
        update_dict(d1, d2)
        self.assertEqual(d1['a'], 2)

    def test_new_key(self):
        d1 = {'a': 1}
        d2 = {'b': 2}
        update_dict(d1, d2)
        self.assertEqual(d1['b'], 2)

    def test_merge_lists(self):
        d1 = {'a': [1, 2]}
        d2 = {'a': [2, 3]}
        update_dict(d1, d2)
        self.assertIn(3, d1['a'])


class ConvertStringDconfTestCase(unittest.TestCase):

    def test_sharp(self):
        self.assertIn('%sharp%', convert_string_dconf('test#value'))

    def test_semicolon(self):
        self.assertIn('%semicolon%', convert_string_dconf('test;value'))

    def test_double_slash(self):
        result = convert_string_dconf('test//value')
        self.assertNotIn('//', result)

    def test_single_slash(self):
        self.assertIn('%oneslash%', convert_string_dconf('test/value'))

    def test_reverse_sharp(self):
        self.assertEqual(convert_string_dconf('test%sharp%value'), 'test#value')

    def test_no_change(self):
        self.assertEqual(convert_string_dconf('plain'), 'plain')


class RemoveEmptyValuesTestCase(unittest.TestCase):

    def test_removes_empty_strings(self):
        self.assertEqual(remove_empty_values(['a', '', 'b', '']), ['a', 'b'])

    def test_removes_none(self):
        self.assertEqual(remove_empty_values([1, None, 2]), [1, 2])

    def test_empty_input(self):
        self.assertEqual(remove_empty_values([]), [])


class FlattenDictionaryTestCase(unittest.TestCase):

    def test_flat(self):
        data = {'a': {'b': {'c': 1}}, 'd': 2}
        result = flatten_dictionary(data)
        self.assertEqual(result, {'a/b/c': 1, 'd': 2})

    def test_empty(self):
        self.assertEqual(flatten_dictionary({}), {})

    def test_single_level(self):
        data = {'key': 'value'}
        self.assertEqual(flatten_dictionary(data), {'key': 'value'})
