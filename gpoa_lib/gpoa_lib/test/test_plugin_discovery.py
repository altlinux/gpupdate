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

"""Filesystem discovery bounds input and never executes installed Python."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gpoa_lib.plugin_discovery import scan_plugins
from gpoa_lib.test.test_plugin_inspection import LEGACY


class PluginDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.module = self.directory / 'custom_applier.py'
        self.module.write_text(LEGACY)

    def test_source_is_inspected_without_import_or_construction(self):
        result = scan_plugins(self.directory)
        self.assertEqual(result.errors, ())
        self.assertEqual(len(result.descriptions), 1)
        self.assertEqual(result.descriptions[0].registration.name, 'custom')
        self.assertEqual(set(self.directory.iterdir()), {self.module})

    def test_helper_modules_are_ignored_and_broken_sources_are_diagnosed(self):
        (self.directory / 'helper.py').write_text('raise SystemExit(9)')
        (self.directory / 'broken.py').write_text('this is not Python !')
        result = scan_plugins(self.directory)
        self.assertEqual(len(result.descriptions), 1)
        self.assertEqual([item['module'] for item in result.errors], ['broken'])

    def test_untrusted_file_or_directory_is_not_followed(self):
        self.module.chmod(0o666)
        self.assertEqual(len(scan_plugins(self.directory).errors), 1)
        self.module.chmod(0o644)
        linked = self.directory / 'linked.py'
        linked.symlink_to(self.module)
        self.assertEqual(len(scan_plugins(self.directory).errors), 1)
        directory_link = self.directory / 'directory-link'
        directory_link.symlink_to(self.directory, target_is_directory=True)
        with self.assertRaises(ValueError):
            scan_plugins(directory_link)

    def test_source_and_module_count_limits_are_enforced(self):
        with patch('gpoa_lib.plugin_discovery.MAX_PLUGIN_BYTES', 32):
            result = scan_plugins(self.directory)
        self.assertEqual(result.descriptions, ())
        self.assertIn('limit', result.errors[0]['error'])
        (self.directory / 'another.py').write_text('pass')
        with patch('gpoa_lib.plugin_discovery.MAX_PLUGINS', 1):
            with self.assertRaises(ValueError):
                scan_plugins(self.directory)
