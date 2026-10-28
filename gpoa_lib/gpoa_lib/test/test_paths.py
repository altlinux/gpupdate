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

import unittest

from gpoa_lib.util.exceptions import NotUNCPathError
from gpoa_lib.util.paths import UNCPath


class UNCPathTests(unittest.TestCase):
    def test_windows_unc_normalizes_every_separator(self):
        path = UNCPath(r'\\server\share\folder\файл с пробелом.txt')
        self.assertEqual(path.get_uri(), 'smb://server/share/folder/файл с пробелом.txt')
        self.assertEqual(str(path), 'smb://server/share/folder/файл с пробелом.txt')
        self.assertEqual(path.get_unc(), r'\\server\share\folder\файл с пробелом.txt')
        self.assertEqual(path.get_domain(), 'server')
        self.assertEqual(path.get_path(), '/share/folder/файл с пробелом.txt')

    def test_smb_uri_and_forward_slash_unc_have_the_same_conversions(self):
        for source in ('smb://server/share/folder/file', '//server/share/folder/file'):
            with self.subTest(source=source):
                path = UNCPath(source)
                self.assertEqual(path.get_uri(), 'smb://server/share/folder/file')
                self.assertEqual(path.get_unc(), r'\\server\share\folder\file')
                self.assertEqual(path.get_domain(), 'server')
                self.assertEqual(path.get_path(), '/share/folder/file')

    def test_only_the_leading_unc_prefix_becomes_the_uri_scheme(self):
        path = UNCPath(r'\\server\share\part//file')
        self.assertEqual(path.get_uri(), 'smb://server/share/part//file')

    def test_non_network_paths_are_rejected(self):
        for source in ('/local/file', 'relative/file', r'C:\local\file', 'https://server/file'):
            with self.subTest(source=source), self.assertRaises(NotUNCPathError):
                UNCPath(source)
