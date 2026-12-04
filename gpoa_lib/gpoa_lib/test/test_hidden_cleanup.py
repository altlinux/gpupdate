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
from gpoa_lib.storage.gpp_state import cleanup_file, cleanup_folder


class HiddenCleanupTest(unittest.TestCase):
    def test_visible_siblings_survive(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for name in ('team', '.team'):
                (base / name).mkdir()
                (base / name / 'file').touch()
            cleanup_folder({'path': str(base / 'team'), 'hidden_folder': True,
                            'delete_files': True, 'delete_folder': True, 'delete_sub_folders': True})
            self.assertTrue((base / 'team' / 'file').exists())
            self.assertFalse((base / '.team').exists())
            for name in ('file', '.file'):
                (base / name).touch()
            cleanup_file({'targetPath': str(base / 'file'), 'hidden': True})
            self.assertTrue((base / 'file').exists())
            self.assertFalse((base / '.file').exists())
