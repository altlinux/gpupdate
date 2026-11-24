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

"""Read packaged Machine CA readiness in an isolated, fresh status worker."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

import gpoa_lib


@unittest.skipUnless(shutil.which('bwrap'), 'bubblewrap is required')
class PackagedCertificatesNativeTests(unittest.TestCase):
    def test_user_preflight_observes_machine_trust_without_an_external_plugin(self):
        sdk = Path(gpoa_lib.__file__).resolve().parent.parent
        program = r'''
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from gpoa_lib.frontend_plugins import certificates_applier as module
from gpoa_lib.frontend_plugins.certificates.trust import AnchorStore, BRANCH
from gpoa_lib.storage.resource_state import ResourceStateStore
from gpoa_lib import ApplierPluginRunner
from gpoa_lib.plugin.plugin_manager import plugin_manager
from gpoa_lib.test.test_certificates import certificate
settings = 'Software/BaseALT/Policies/GPUpdate'
flags = {'Plugins': 1, 'PluginsList': ['CertificatesApplier'],
         'RequiredPluginsBeforePackages': ['certificates_applier']}
machine = {settings: dict(flags), BRANCH: dict([certificate('Machine CA')])}
user = {settings: dict(flags), BRANCH: {'bad-user-row': 'not a certificate'}}
view = SimpleNamespace(uid=1001, get_policy_data=lambda uid=None: machine if uid is None else user)
state = ResourceStateStore()
anchors = AnchorStore()
anchors.anchors.mkdir(parents=True)
anchors.bundle.parent.mkdir(parents=True)
anchors.lock.parent.mkdir(parents=True)
anchors.bundle.write_bytes(b'')
anchors._extract = lambda: anchors.bundle.write_bytes(
    b''.join(path.read_bytes() for path in anchors.anchors.glob('*.crt')))
factory = module.create_machine_applier
def private_factory(data, username=None, fs_file_cache=None):
    return factory(data, username, fs_file_cache, anchors=anchors, state_store=state)
with patch.object(module, 'create_machine_applier', private_factory):
    computer = plugin_manager(True, None, phase='before_packages',
        registry_view=SimpleNamespace(uid=None, get_policy_data=lambda uid=None: machine),
        plugin_dirs=[])
    computer.run()
assert computer.packages_ready, [result.to_dict() for result in computer.results]
before = state.path.read_bytes(), anchors.bundle.read_bytes()
lock_time = anchors.lock.stat().st_mtime_ns
with patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', Path('/tmp/no-external-plugins')):
    report = ApplierPluginRunner(data=machine).status('certificates')
assert report.status == 'compliant', report.to_dict()
assert report.metadata['configuration_ready'] is True
assert before == (state.path.read_bytes(), anchors.bundle.read_bytes())
def ready():
    with patch.object(module, 'create_machine_applier',
                      side_effect=AssertionError('User pass constructed a Machine applier')):
        manager = plugin_manager(False, 'fixture-user', phase='before_packages',
                                  registry_view=view, plugin_dirs=[])
        manager.run()
    assert not manager.plugins, 'User pass loaded a Machine applier'
    if manager.packages_ready:
        assert manager.results[0].metadata['readiness_context'] == 'machine'
        assert manager.results[0].metadata['read_only'] is True
    return manager.packages_ready
assert ready(), 'packaged Machine trust did not permit Packages preflight'
assert before == (state.path.read_bytes(), anchors.bundle.read_bytes())
assert anchors.lock.stat().st_mtime_ns == lock_time
machine[settings]['PluginsList'] = []
assert not ready(), 'Machine activation was ignored'
machine[settings]['PluginsList'] = ['CertificatesApplier']
del user[settings]['PluginsList']
assert ready(), 'Machine-only consent incorrectly required a User allowlist'
user[settings]['PluginsList'] = []
assert not ready(), 'User activation was ignored'
user[settings]['PluginsList'] = ['CertificatesApplier']
owned = next(anchors.anchors.glob('*.crt'))
owned.write_bytes(b'manual drift')
assert not ready(), 'read-only User preflight accepted changed Machine trust'
assert before == (state.path.read_bytes(), anchors.bundle.read_bytes())
assert owned.read_bytes() == b'manual drift'
'''
        isolation = (['--unshare-all'] if os.geteuid() else
                     ['--unshare-pid', '--unshare-net', '--unshare-ipc', '--unshare-uts'])
        # A private root and /etc also give fresh workers trusted ancestors;
        # an unprivileged user namespace cannot map the host root's owner.
        command = ['bwrap', *isolation, '--die-with-parent', '--tmpfs', '/',
                   '--ro-bind', '/usr', '/usr', '--ro-bind', '/lib64', '/lib64',
                   '--ro-bind', '/lib', '/lib', '--ro-bind', '/bin', '/bin',
                   '--ro-bind', '/proc', '/proc', '--dir', '/etc',
                   '--ro-bind', '/etc/passwd', '/etc/passwd',
                   '--ro-bind', '/etc/group', '/etc/group',
                   '--ro-bind', '/etc/ld.so.cache', '/etc/ld.so.cache',
                   '--dir', '/var/lib', '--dir', '/tmp', '--dir', '/run',
                   '--dev', '/dev', '--ro-bind', str(sdk), str(sdk),
                   '--chdir', '/', sys.executable, '-I', '-B', '-c', program, str(sdk)]
        done = subprocess.run(command, capture_output=True, text=True, timeout=40,
                              env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
