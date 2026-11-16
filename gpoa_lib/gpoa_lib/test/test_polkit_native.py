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

"""Public polkit rendering regressions confined to private rules and dconf mounts."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

import gpoa_lib


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf') and
                     Path('/usr/share/gpupdate/templates').is_dir(),
                     'bubblewrap, dconf and installed polkit templates are required')
class PolkitNativeTests(unittest.TestCase):
    def run_program(self, program):
        sdk_parent = str(Path(gpoa_lib.__file__).resolve().parent.parent)
        bootstrap = ('import sys\nsys.path.insert(0, {!r})\n'.format(sdk_parent)
                     + 'from pathlib import Path\n'
                     + 'from gpoa_lib import StorageAdapter, StorageWriter\n'
                     + 'from gpoa_lib.frontend.polkit_applier import polkit_applier, polkit_applier_user\n'
                     + "DENY = 'Software/Policies/Microsoft/Windows/RemovableStorageDevices'\n"
                     + "POLKIT = 'Software/BaseALT/Policies/Polkit'\n"
                     + "RULES = Path('/etc/polkit-1/rules.d')\n"
                     + textwrap.dedent(program))
        with tempfile.TemporaryDirectory(prefix='gpoa-polkit-test-') as directory:
            root = Path(directory)
            (root / 'db').mkdir()
            (root / 'rules').mkdir()
            isolation = (['--unshare-all'] if os.geteuid() else
                         ['--unshare-pid', '--unshare-net', '--unshare-ipc', '--unshare-uts',
                          '--cap-add', 'CAP_SETUID', '--cap-add', 'CAP_SETGID', '--cap-add', 'CAP_CHOWN'])
            command = ['bwrap', *isolation, '--die-with-parent', '--ro-bind', '/', '/',
                       '--bind', str(root / 'db'), '/etc/dconf/db',
                       '--bind', str(root / 'rules'), '/etc/polkit-1/rules.d',
                       '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run', '--chdir', '/',
                       sys.executable, '-I', '-B', '-c', bootstrap]
            done = subprocess.run(command, capture_output=True, text=True, timeout=30,
                                  env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_machine_instances_do_not_share_policy_values_or_deny_all(self):
        self.run_program('''
            first = polkit_applier(StorageAdapter.from_dict({
                DENY: {'Deny_All': 1}, POLKIT: {'org.example.first': 'No'}}))
            second = polkit_applier(StorageAdapter.from_dict({
                POLKIT: {'org.example.second': 'Yes'}}))
            assert first.apply().status == 'applied'
            text = (RULES / '49-alt_group_policy_permissions.rules').read_text()
            assert 'org.example.first' in text and 'org.example.second' not in text
            assert (RULES / '49-gpoa_disk_permissions.rules').is_file()
            assert second.apply().status == 'applied'
            text = (RULES / '49-alt_group_policy_permissions.rules').read_text()
            assert 'org.example.second' in text and 'org.example.first' not in text
            assert not (RULES / '49-gpoa_disk_permissions.rules').exists()
        ''')

    def test_user_instances_do_not_share_the_subject_or_deny_all(self):
        self.run_program('''
            StorageWriter('policy').write({}).compile()
            first = polkit_applier_user(StorageAdapter.from_dict({
                DENY: {'Deny_All': 1}, POLKIT: {'org.example.first': 'No'}}), 'first-user')
            second = polkit_applier_user(StorageAdapter.from_dict({
                POLKIT: {'org.example.second': 'Yes'}}), 'second-user')
            assert first.admin_context_apply().status == 'applied'
            text = (RULES / '48-alt_group_policy_permissions_user.first-user.rules').read_text()
            assert 'org.example.first' in text and 'org.example.second' not in text
            assert 'subject.user == "first-user"' in text and 'second-user' not in text
            assert second.admin_context_apply().status == 'applied'
            text = (RULES / '48-alt_group_policy_permissions_user.second-user.rules').read_text()
            assert 'org.example.second' in text and 'subject.user == "second-user"' in text
            assert not (RULES / '48-gpoa_disk_permissions_user.second-user.rules').exists()
        ''')
