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

"""The installed helper must not run package operations after an unsafe refresh."""

import os
from pathlib import Path
import shutil
import tempfile
import unittest

from gpoa_lib.test import test_storage_writer_native as native


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class PackageRefreshTests(unittest.TestCase):
    def run_helper(self, refresh_script, expected, package_exit=0):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            apt = root / 'apt-get'
            apt.write_text('#!/bin/sh\n' + refresh_script)
            apt.chmod(0o755)
            pkcon = root / 'pkcon'
            pkcon.write_text('#!/bin/sh\necho "$*" >> /tmp/package-actions\nexit ' + str(package_exit) + '\n')
            pkcon.chmod(0o755)
            native.StorageWriterNativeTests.run_program(self, '''
from pathlib import Path
import json,os,subprocess,sys,gpoa_lib
StorageWriter('policy').write({'Software/BaseALT/Policies/Packages': {
    'Install': "['gpoa-unselected-raw-policy']"}}).compile()
source = Path(gpoa_lib.__file__).resolve().parents[2]
result = subprocess.run([sys.executable, '-B', str(source / 'gpoa/pkcon_runner')],
    input=json.dumps({'install': ['gpoa-refresh-test-not-installed'], 'remove': []}),
    capture_output=True, text=True, env=dict(os.environ, PYTHONPATH=str(source / 'gpoa_lib')))
actions = Path('/tmp/package-actions')
assert bool(result.returncode == 0) is ''' + repr(expected) + ''', result.stdout + result.stderr
assert actions.exists() is ''' + repr(expected or bool(package_exit)) + ''', result.stdout + result.stderr
if actions.exists():
    assert actions.read_text() == '-y install gpoa-refresh-test-not-installed\\n'
''', binds=('--ro-bind', str(apt), '/usr/bin/apt-get',
            '--ro-bind', str(pkcon), '/usr/bin/pkcon'))

    def test_failed_refresh_blocks_installation(self):
        self.run_helper('echo "index retrieval failed" >&2\nexit 1\n', False)

    def test_successful_refresh_allows_installation(self):
        self.run_helper('exit 0\n', True)

    def test_warning_with_exit_zero_blocks_installation(self):
        self.run_helper('echo "old indexes retained" >&2\nexit 0\n', False)

    def test_failed_package_operation_is_not_reported_as_success(self):
        self.run_helper('exit 0\n', False, package_exit=1)

    def test_refresh_timeout_blocks_installation(self):
        native.StorageWriterNativeTests.run_program(self, '''
import io, runpy, subprocess, sys, gpoa_lib
from pathlib import Path
sys.stdin = io.TextIOWrapper(io.BytesIO(b'{"install":["gpoa-refresh-test-not-installed"],"remove":[]}'))
def run(command, *args, **kwargs):
    if command == ['/usr/bin/apt-get', 'update']:
        assert kwargs['timeout'] == 240
        raise subprocess.TimeoutExpired(command, 240)
    raise AssertionError('unexpected package operation')
subprocess.run = run
source = Path(gpoa_lib.__file__).resolve().parents[2]
sys.argv = ['pkcon_runner']
try:
    runpy.run_path(str(source / 'gpoa/pkcon_runner'), run_name='__main__')
except SystemExit as exc:
    assert exc.code == 1, exc.code
else:
    raise AssertionError('refresh timeout was not reported')
''')


if __name__ == '__main__':
    unittest.main()
