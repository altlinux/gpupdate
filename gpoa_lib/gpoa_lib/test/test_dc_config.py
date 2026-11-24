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

from pathlib import Path
import tempfile
import unittest

from gpoa_lib.util.config import GPConfig


class ControllerConfigTests(unittest.TestCase):
    def config(self, text):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / 'gpupdate.ini'
        path.write_text(text)
        return GPConfig(str(path))

    def test_automatic_discovery_is_the_default(self):
        config = self.config('[gpoa]\nbackend = samba\n')
        self.assertEqual(config.get_dc_list(), ())
        self.assertEqual(config.get_dc_fallback(), 'auto')

    def test_ordered_list_is_normalized_and_deduplicated(self):
        config = self.config('''[samba]
dc-list =
    DC01.example.test.
    dc02.example.test, dc01.EXAMPLE.TEST
''')
        self.assertEqual(config.get_dc_list(),
                         ('dc01.example.test', 'dc02.example.test'))
        self.assertEqual(config.get_dc_fallback(), 'auto')

    def test_fallback_can_be_disabled(self):
        config = self.config('[samba]\ndc-list = dc01.example.test\ndc-fallback = none\n')
        self.assertEqual(config.get_dc_fallback(), 'none')

    def test_invalid_lists_do_not_silently_enable_discovery(self):
        for value in ('', ', ,', 'ldap://dc.example.test', r'\\dc\share',
                      'dc:389', 'bad..example.test', '-bad.example.test',
                      'dc.example.test..', 'a' * 64 + '.example.test'):
            with self.subTest(value=value):
                config = self.config('[samba]\ndc-list = ' + value + '\n')
                with self.assertRaises(ValueError):
                    config.get_dc_list()

    def test_conflicting_servers_and_unknown_fallback_are_rejected(self):
        config = self.config('[samba]\ndc = old.example.test\ndc-list = new.example.test\n')
        with self.assertRaises(ValueError):
            config.get_dc_list()
        config = self.config('[samba]\ndc-fallback = silently\n')
        with self.assertRaises(ValueError):
            config.get_dc_fallback()

    def test_disabling_discovery_requires_a_server(self):
        config = self.config('[samba]\ndc-fallback = none\n')
        with self.assertRaises(ValueError):
            config.get_dc_fallback()

    def test_old_single_server_remains_readable(self):
        config = self.config('[samba]\ndc = dc01.example.test\n')
        self.assertEqual(config.get_dc(), 'dc01.example.test')
        self.assertEqual(config.get_dc_list(), ())
        self.assertEqual(config.get_dc_fallback(), 'auto')
