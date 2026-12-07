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
#

"""Exercise XML, real root metadata and run-parts in a private user namespace."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


PROGRAM = r'''
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

from gpt.files import read_files
from gpoa_lib.frontend.appliers.file_cp import Files_cp
from gpoa_lib.util.secure_paths_config import SecurePathPolicy

assert os.geteuid() == 0
source = Path('/tmp/policy-job')
source.write_text("#!/bin/sh\nprintf '%s\\n' active >> /tmp/executed\n")
target = Path('/etc/cron.monthly/managed.sh')
check = SimpleNamespace(get_list_markers=lambda: [], get_list_paths=lambda: [])

def deploy(path=target, action='R', executable='1', readonly=False):
    attribute = '' if executable is None else ' executable="' + executable + '"'
    xml = Path('/tmp/Files.xml')
    xml.write_text('<Files><File uid="cron-fixture"><Properties action="' + action +
        '" fromPath="/tmp/policy-job" targetPath="' + str(path) + '"' + attribute +
        ' readOnly="' + ('1' if readonly else '0') + '"/></File></Files>')
    entry, = read_files(xml)
    Files_cp(entry, None, check, secure_path_policy=SecurePathPolicy())

def metadata(path):
    info = path.stat()
    return info.st_uid, info.st_gid, info.st_mode & 0o7777

deploy()
assert metadata(target) == (0, 0, 0o750), metadata(target)
assert metadata(target.parent) == (0, 0, 0o750), metadata(target.parent)
assert not Path('/tmp/executed').exists(), 'policy application executed a job'

deploy(action='U', executable=None)
assert metadata(target) == (0, 0, 0o750)
deploy(readonly=True)
assert metadata(target) == (0, 0, 0o550)
deploy(executable='0')
assert metadata(target) == (0, 0, 0o640)
original = target.read_bytes()
try:
    deploy(action='C')
except ValueError:
    pass
else:
    raise AssertionError('Create enabled an existing disabled job')
assert target.read_bytes() == original
assert metadata(target) == (0, 0, 0o640)

foreign = Path('/etc/cron.monthly/foreign')
assert foreign.stat().st_uid != 0, 'foreign inode must not belong to namespace root'
original = foreign.read_bytes()
for action, executable in (('C', '1'), ('U', None)):
    try:
        deploy(foreign, action, executable)
    except ValueError:
        pass
    else:
        raise AssertionError('foreign content was promoted to a root job')
assert foreign.read_bytes() == original
assert foreign.stat().st_uid != 0

table = Path('/etc/cron.d/company-job')
deploy(table, executable='1')
assert metadata(table) == (0, 0, 0o600)
assert metadata(table.parent) == (0, 0, 0o700)
table.chmod(0o750)
original = table.read_bytes()
try:
    deploy(table, action='C')
except ValueError:
    pass
else:
    raise AssertionError('Create activated an invalid local cron table')
assert table.read_bytes() == original
assert metadata(table) == (0, 0, 0o750)

disabled = Path('/etc/cron.monthly/disabled')
deploy(disabled, executable='0')
backup = Path('/etc/cron.monthly/backup.rpmnew')
deploy(backup)
deploy()
assert not Path('/tmp/executed').exists()
result = subprocess.run([RUN_PARTS, str(target.parent)], capture_output=True, text=True)
assert result.returncode == 0, (result.stdout, result.stderr)
assert Path('/tmp/executed').read_text() == 'active\n', 'unexpected jobs executed'
assert not list(target.parent.glob('.gpupdate-*'))
print('CRON_FILES_NATIVE_OK: XML, real DAC, foreign inode rejection, isolated run-parts')
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('run-parts'),
                     'bubblewrap and run-parts are required')
class CronFilesNativeTests(unittest.TestCase):
    def test_isolated_root_deployment_and_scheduler_selection(self):
        root = Path(__file__).resolve().parents[3]
        foreign = next((path for path in (Path('/etc/passwd'), root / 'README.md')
                        if path.is_file() and path.stat().st_uid != os.geteuid()
                        and path.stat().st_nlink == 1), None)
        if foreign is None:
            self.skipTest('a read-only foreign-owned fixture is unavailable')
        with tempfile.TemporaryDirectory(prefix='gpoa-cron-native-') as directory:
            etc = Path(directory) / 'etc'
            etc.mkdir(mode=0o755)
            (etc / 'passwd').write_text('root:x:0:0:root:/root:/bin/sh\n')
            (etc / 'group').write_text('root:x:0:\n')
            (etc / 'nsswitch.conf').write_text('passwd: files\ngroup: files\nhosts: files\n')
            jobs = etc / 'cron.monthly'
            jobs.mkdir(mode=0o750)
            (jobs / 'foreign').touch()
            libraries = []
            for name in ('usr', 'bin', 'sbin', 'lib', 'lib64'):
                path = Path('/') / name
                if path.is_symlink():
                    libraries += ['--symlink', os.readlink(path), str(path)]
                elif path.exists():
                    libraries += ['--ro-bind', str(path), str(path)]
            command = ['bwrap', '--unshare-user', '--uid', '0', '--gid', '0',
                '--unshare-pid', '--unshare-net', '--unshare-ipc', '--die-with-parent',
                '--tmpfs', '/', *libraries, '--proc', '/proc', '--dev', '/dev',
                '--dir', '/tmp', '--dir', '/run', '--dir', '/home',
                '--bind', str(etc), '/etc',
                '--ro-bind', str(foreign), '/etc/cron.monthly/foreign',
                '--ro-bind', str(root), '/opt/gpupdate-source', '--chdir', '/',
                sys.executable, '-B', '-c',
                "import sys\nsys.path[:0] = ['/opt/gpupdate-source/gpoa_lib', "
                "'/opt/gpupdate-source', '/opt/gpupdate-source/gpoa']\n" +
                'RUN_PARTS = ' + repr(shutil.which('run-parts')) + '\n' + PROGRAM]
            done = subprocess.run(command, capture_output=True, text=True, timeout=30,
                                  env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
            if done.returncode and any(reason in done.stderr for reason in (
                    'No permissions to create new namespace',
                    'Creating new namespace failed: Operation not permitted')):
                self.skipTest('unprivileged user namespaces are unavailable')
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn('CRON_FILES_NATIVE_OK', done.stdout)


if __name__ == '__main__':
    unittest.main()
