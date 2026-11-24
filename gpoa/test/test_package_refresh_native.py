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

"""APT-RPM authenticates local signed indexes before the real helper proceeds.

Only the package executor is a fixture; network and host writes are forbidden.
"""

from pathlib import Path
import shutil
import tempfile
import unittest

from gpoa_lib.test import test_storage_writer_native as native


@unittest.skipUnless(all(shutil.which(tool) for tool in ('bwrap', 'dconf', 'genbasedir', 'gpg')),
                     'native APT-RPM repository tools are required')
class NativePackageRefreshTests(unittest.TestCase):
    def test_signed_unsigned_wrong_key_corrupt_and_stale_indexes(self):
        with tempfile.TemporaryDirectory() as directory:
            pkcon = Path(directory) / 'pkcon'
            pkcon.write_text('#!/bin/sh\necho "$*" >> /tmp/package-actions\n')
            pkcon.chmod(0o755)
            native.StorageWriterNativeTests.run_program(self, r'''
from pathlib import Path
import json, os, subprocess, sys, gpoa_lib
root = Path('/tmp/native-apt'); root.mkdir()
repo = root / 'repo'; (repo / 'x86_64/RPMS.test').mkdir(parents=True)
home = root / 'keys'; home.mkdir(mode=0o700)
env = dict(os.environ, GNUPGHOME=str(home), LC_ALL='C', TMPDIR='/tmp')
def command(args, **kwargs):
    return subprocess.run(args, capture_output=True, check=True, env=env, **kwargs).stdout
version = command(['gpg', '--version']).decode().splitlines()[0]
parameters = ('Key-Type: RSA\nKey-Length: 1024\nKey-Usage: sign\nName-Real: APT Test\n'
              'Name-Email: apt@test.invalid\nExpire-Date: 0\n')
if ' 1.' not in version:
    parameters += '%no-protection\n'
command(['gpg', '--batch', '--gen-key'], input=(parameters + '%commit\n').encode())
fpr = next(line.split(':')[9] for line in command(['gpg','--with-colons','--fingerprint'])
           .decode().splitlines() if line.startswith('fpr:'))
command(['genbasedir', '--create', '--bloat', '--sign', '--default-key='+fpr,
         '--topdir='+str(repo), 'x86_64', 'test'])
for name in ('lists/partial', 'cache/archives/partial', 'conf', 'sources', 'vendors'):
    (root / name).mkdir(parents=True)
(root / 'sources.list').write_text('rpm [test] file://' + str(repo) + ' x86_64 test\n')
config = ['Dir::Etc::main "-";', 'Debug::NoLocking "true";',
          'RPM::Allow-Duplicated { "^kernel-.*"; };']
for key, path in {'Dir::Etc::parts': root/'conf', 'Dir::Etc::sourcelist': root/'sources.list',
    'Dir::Etc::sourceparts': root/'sources', 'Dir::Etc::vendorlist': root/'vendors.list',
    'Dir::Etc::vendorparts': root/'vendors', 'Dir::State::lists': root/'lists',
    'Dir::Cache': root/'cache', 'APT::GPG::Homedir': home}.items():
    config.append(key + ' "' + str(path) + '";')
(root/'apt.conf').write_text('\n'.join(config) + '\n')
env['APT_CONFIG'] = str(root/'apt.conf')
plan = json.dumps({'install': ['gpoa-refresh-test-not-installed'], 'remove': []})
helper = Path(gpoa_lib.__file__).resolve().parents[2] / 'gpoa/pkcon_runner'
env['PYTHONPATH'] = str(Path(gpoa_lib.__file__).resolve().parent.parent)
release = repo/'x86_64/base/release'
signed = release.read_bytes()
indexes = {path: path.read_bytes() for path in release.parent.glob('pkglist.test*')}
actions = Path('/tmp/package-actions')
for scenario in ('signed', 'wrong-key', 'unsigned', 'stale', 'corrupt'):
    release.write_bytes(signed)
    for path, content in indexes.items():
        path.write_bytes(content)
    (root/'vendors.list').write_text('simple-key "test" { Fingerprint "' +
        ('A'*40 if scenario == 'wrong-key' else fpr) + '"; Name "Test"; };\n')
    if scenario == 'unsigned':
        release.write_bytes(signed.split(b'-----BEGIN PGP SIGNATURE-----')[0])
    if scenario == 'stale':
        release.unlink()  # Keep the previous successful cache: it must not authorize installation.
    if scenario == 'corrupt':
        for path in (root/'lists').iterdir():
            if path.is_file():
                path.unlink()
        for path in indexes:
            path.write_bytes(b'corrupt')
    if actions.exists():
        actions.unlink()
    result = subprocess.run([sys.executable, '-B', str(helper)], env=env,
                            input=plan, capture_output=True, text=True, timeout=15)
    expected = scenario == 'signed'
    assert (result.returncode == 0) is expected, (scenario, result.stdout, result.stderr)
    assert actions.exists() is expected, scenario
''', binds=('--ro-bind', str(pkcon), '/usr/bin/pkcon'))
