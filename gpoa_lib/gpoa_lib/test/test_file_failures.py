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

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from gpoa_lib.frontend.appliers.file_cp import Files_cp


def preference(source, target, action='C'):
    return SimpleNamespace(fromPath=str(source), targetPath=str(target), action=action,
                           readOnly=False, archive=False, hidden=False, suppress=False, executable=False)


class FileFailuresTest(unittest.TestCase):
    def test_replace_keeps_old_file_until_acquisition_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'target'
            target.write_text('old')
            source = Path(tmp) / 'source'
            check = Mock()
            check.get_list_markers.return_value = []
            with self.assertRaises(FileNotFoundError):
                Files_cp(preference(source, target, 'R'), Mock(), check)
            self.assertEqual(target.read_text(), 'old')
            self.assertEqual(list(Path(tmp).iterdir()), [target])
            source.write_text('new')
            Files_cp(preference(source, target, 'R'), Mock(), check)
            self.assertEqual(target.read_text(), 'new')
            self.assertEqual(target.stat().st_mode & 0o777, 0o644)

    def test_missing_source_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'target'
            for action in ('C', 'U'):
                with self.assertRaises(FileNotFoundError):
                    Files_cp(preference(Path(tmp) / 'missing', target, action), Mock(), Mock())
            self.assertFalse(target.exists())

    def test_checked_smb_failure_is_reported(self):
        cache = Mock()
        cache.store.side_effect = OSError('offline')
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(OSError):
                Files_cp(preference('smb://server/share/file', Path(tmp) / 'file'), cache, Mock())
            self.assertTrue(cache.store.call_args.kwargs['checked'])
