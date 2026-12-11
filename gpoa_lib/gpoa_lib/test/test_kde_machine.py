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

"""Real Machine KDE application in a private filesystem, never the host's /etc."""

import shutil
import textwrap
import unittest

from gpoa_lib.test import test_storage_writer_native as native


SETUP = '''
import os
from pathlib import Path
from gpoa_lib.frontend.kde_applier import kde_applier

settings = 'Software/BaseALT/Policies/GPUpdate'
branch = 'Software/BaseALT/Policies/KDE'
locks = 'Software/BaseALT/Policies/KDELocks'
target = Path('/etc/xdg/kdeglobals')
original = b'# distribution defaults\\n[KDE Action Restrictions]\\n\\n[General]\\nColorScheme=Vendor\\n'
target.write_bytes(original)
target.chmod(0o640)
def apply(data):
    return kde_applier(StorageAdapter.from_dict({settings: {'KdeApplier': 1}, **data})).apply()
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class KdeMachineTests(unittest.TestCase):
    def run_program(self, program):
        native.StorageWriterNativeTests.run_program(self, SETUP + textwrap.dedent(program),
            binds=('--tmpfs', '/etc/xdg'), as_root=True, private_state=True)

    def test_empty_policy_preserves_existing_system_configuration(self):
        self.run_program('''
            before = target.stat()
            result = apply({})
            assert not result.error, result
            assert target.exists(), 'empty KDE policy deleted kdeglobals'
            assert target.read_bytes() == original
            after = target.stat()
            assert (after.st_ino, after.st_mtime_ns, after.st_mode, after.st_uid, after.st_gid) == (
                before.st_ino, before.st_mtime_ns, before.st_mode, before.st_uid, before.st_gid)
            assert not list(target.parent.glob('.gpupdate-*'))
        ''')

    def test_one_key_preserves_unmanaged_sections_keys_and_files(self):
        self.run_program('''
            other = target.parent / 'kwinrc'
            other.write_bytes(b'[Windows]\\nFocusPolicy=Vendor\\n')
            result = apply({branch + '/kdeglobals/General': {'SingleClick': 'false'}})
            assert not result.error, result
            data = target.read_bytes()
            assert data.startswith(original), data
            assert b'SingleClick=false\\n' in data, data
            assert target.stat().st_mode & 0o777 == 0o640
            assert other.read_bytes() == b'[Windows]\\nFocusPolicy=Vendor\\n'
        ''')

    def test_sdk_runner_preserves_configuration_without_private_originals(self):
        self.run_program('''
            from gpoa_lib import ApplierRunner
            from gpoa_lib.storage.original_state import OriginalStateStore
            runner = ApplierRunner(data={settings: {'KdeApplier': 1},
                branch + '/kdeglobals/General': {'SingleClick': 'false'}})
            result = runner.run('kde')
            assert result, result.error
            assert result.data.status == 'applied'
            assert target.read_bytes().startswith(original), target.read_bytes()
            assert b'SingleClick=false\\n' in target.read_bytes()
            assert OriginalStateStore().records() == {}
            assert not Path('/var/lib/gpupdate/original-state').exists()
        ''')
