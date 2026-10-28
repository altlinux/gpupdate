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

import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gpoa_lib.util.util import get_user_info, mk_homedir_path

from gpoa_lib.storage.dconf_registry import (
    filter_dict_keys,
    flatten_dictionary,
    remove_empty_values,
    convert_string_dconf,
    update_dict,
    find_preg_type,
    get_keys_dconf_locks,
)


class FilterDictKeysAdvancedTestCase(unittest.TestCase):

    def test_empty_input(self):
        self.assertEqual(filter_dict_keys('Software/Test', {}), {})

    def test_multiple_matches(self):
        data = {
            'Software/BaseALT/a': '1',
            'Software/BaseALT/b': '2',
            'Software/Other/c': '3',
        }
        result = filter_dict_keys('Software/BaseALT', data)
        self.assertEqual(len(result), 2)

    def test_backslash_normalization(self):
        data = {r'SOFTWARE\Test\Key': 'val'}
        result = filter_dict_keys(r'SOFTWARE\Test', data)
        self.assertEqual(len(result), 1)


class FlattenDictionaryAdvancedTestCase(unittest.TestCase):

    def test_deeply_nested(self):
        data = {'a': {'b': {'c': {'d': 1}}}}
        result = flatten_dictionary(data)
        self.assertEqual(result, {'a/b/c/d': 1})

    def test_preserves_types(self):
        data = {'a': 42, 'b': 'str', 'c': True}
        result = flatten_dictionary(data)
        self.assertEqual(result['a'], 42)
        self.assertEqual(result['b'], 'str')
        self.assertEqual(result['c'], True)


class ConvertStringDconfRoundTripTestCase(unittest.TestCase):

    def test_roundtrip_sharp(self):
        original = 'test#value'
        encoded = convert_string_dconf(original)
        decoded = convert_string_dconf(encoded)
        self.assertIn('#', decoded)

    def test_roundtrip_semicolon(self):
        original = 'test;value'
        encoded = convert_string_dconf(original)
        decoded = convert_string_dconf(encoded)
        self.assertIn(';', decoded)


class UpdateDictEdgeTestCase(unittest.TestCase):

    def test_deep_merge(self):
        d1 = {'a': {'b': {'c': 1}}}
        d2 = {'a': {'b': {'d': 2}}}
        update_dict(d1, d2)
        self.assertEqual(d1['a']['b']['c'], 1)
        self.assertEqual(d1['a']['b']['d'], 2)

    def test_empty_source(self):
        d1 = {'a': 1}
        update_dict(d1, {})
        self.assertEqual(d1, {'a': 1})


class FindPregTypeEdgeTestCase(unittest.TestCase):

    def test_bool_is_int(self):
        self.assertEqual(find_preg_type(True), 4)

    def test_float_is_not_int(self):
        self.assertEqual(find_preg_type(3.14), 1)


class GetKeysDconfLocksTestCase(unittest.TestCase):

    def test_locks_filtered(self):
        data = {'Locks/Software/Test/key': 1, 'Software/Other': 0}
        result = get_keys_dconf_locks(data)
        self.assertEqual(len(result), 1)
        self.assertIn('/Software/Test/key', result[0])

    def test_nested_locks(self):
        data = {'Locks': {'Software/Test': {'key1': 1, 'key2': 1}}}
        result = get_keys_dconf_locks(data)
        self.assertEqual(len(result), 2)

    def test_no_locks(self):
        data = {'Software/Test/key': 'value'}
        result = get_keys_dconf_locks(data)
        self.assertEqual(result, [])


class HomeDirectoryPathTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gpoa-home-test-')
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        account = SimpleNamespace(pw_dir=str(self.home), pw_uid=os.getuid(), pw_gid=os.getgid())
        get_user_info.cache_clear()
        self.addCleanup(get_user_info.cache_clear)
        lookup = patch('gpoa_lib.util.util.pwd.getpwnam', return_value=account)
        lookup.start()
        self.addCleanup(lookup.stop)

    def test_creates_the_complete_subdirectory_and_preserves_existing_paths(self):
        existing = self.home / '.config'
        existing.mkdir(mode=0o700)
        before = existing.stat()
        self.assertIsNone(mk_homedir_path('fixture-user', '.config/application/nested'))
        self.assertTrue((existing / 'application/nested').is_dir())
        mk_homedir_path('fixture-user', '.config/application/nested')
        after = existing.stat()
        self.assertEqual((after.st_ino, after.st_uid, after.st_gid, after.st_mode),
                         (before.st_ino, before.st_uid, before.st_gid, before.st_mode))

    def test_rejects_absolute_paths_and_parent_traversal_before_creating_anything(self):
        for path in ('/outside', '../outside', 'new/../../outside', 'new/../inside', 'new/\0bad'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                mk_homedir_path('fixture-user', path)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_does_not_follow_symlinks_or_replace_files(self):
        outside = self.home / 'outside'
        outside.mkdir()
        (self.home / 'link').symlink_to(outside, target_is_directory=True)
        (self.home / 'file').write_text('preserved')
        for path in ('link/nested', 'link', 'file/nested'):
            with self.subTest(path=path), self.assertRaises(OSError):
                mk_homedir_path('fixture-user', path)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual((self.home / 'file').read_text(), 'preserved')

    def test_empty_and_dot_paths_do_not_modify_the_home(self):
        before = self.home.stat()
        for path in ('', '.', './', '//'):
            if path.startswith('/'):
                with self.assertRaises(ValueError):
                    mk_homedir_path('fixture-user', path)
            else:
                mk_homedir_path('fixture-user', path)
        after = self.home.stat()
        self.assertEqual((after.st_ino, after.st_uid, after.st_gid, after.st_mode),
                         (before.st_ino, before.st_uid, before.st_gid, before.st_mode))
