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

"""Polkit cleanup uses fixed GPO names, never the API prefix or a journal."""

from pathlib import Path
import shutil
import unittest

from gpoa_lib.test import test_storage_writer_native as native
from test.test_registry_profile_cli import BOOTSTRAP, FIXTURE, LOCAL_POLICY


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'), 'bubblewrap and dconf are required')
class PolkitCliTests(unittest.TestCase):
    def test_full_withdrawal_cleans_legacy_names_but_partial_and_cached_passes_preserve_them(self):
        templates = Path(__file__).resolve().parents[1] / 'templates'
        native.StorageWriterNativeTests.run_program(self,
            'from pathlib import Path\n' + BOOTSTRAP + FIXTURE + LOCAL_POLICY + r'''
from gpoa_lib import ApplierPluginRunner
rules = Path('/etc/polkit-1/rules.d'); rules.mkdir(parents=True)
polkit = 'Software/BaseALT/Policies/Polkit'
tree = ET.parse(directory / 'Registry.pol.xml')
for entry in tree.getroot():
    if entry.findtext('ValueName') == 'PolkitApplier':
        entry.find('Value').text = '1'
tree.write(directory / 'Registry.pol.xml', encoding='utf-8')
result = ApplierPluginRunner(data={polkit: {'org.example.api': 'Yes'}}).run('polkit')
assert result, result.error
api = rules / '49-z-gpupdate-api-49-alt_group_policy_permissions.rules'
api_content = api.read_bytes()
names = ('49-alt_group_policy_permissions.rules', '47-alt_group_policy_permissions.rules',
         '49-gpoa_disk_permissions.rules')
def seed():
    before = {name: ('legacy rule ' + name).encode() for name in names}
    for name, content in before.items():
        (rules / name).write_bytes(content)
    return before
foreign = rules / '80-administrator.rules'; foreign.write_text('administrator rule')
for mode in ('profile', 'policy', 'legacy'):
    seed()
    config.write_text('[gpoa]\nbackend = local\nlocal-policy = /tmp/private-local-policy\n')
    done = run_cli('--nodomain', '--registry-view=' + mode)
    assert done.returncode == 0, done.stdout + done.stderr
    assert all(not (rules / name).exists() for name in names), mode
    assert api.read_bytes() == api_content
before = seed()
# Retired journal bytes are neither read nor removed, even on a partial refresh.
journal = Path('/var/lib/gpupdate/resource-state/state.gvdb')
journal.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
journal.write_bytes(b'retired journal fixture')
entry = ET.SubElement(tree.getroot(), 'Entry', type='1')
ET.SubElement(entry, 'Key').text = polkit.replace('/', chr(92))
ET.SubElement(entry, 'ValueName').text = 'org.example.local'
ET.SubElement(entry, 'Value').text = 'Yes'
tree.getroot().set('num_entries', str(len(tree.getroot())))
tree.write(directory / 'Registry.pol.xml', encoding='utf-8')
config.write_text('[gpoa]\nbackend = samba\nlocal-policy = /tmp/private-local-policy\n')
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode == 0, done.stdout + done.stderr
assert {name: (rules / name).read_bytes() for name in names} == before
config.write_text('[gpoa]\nbackend = local\nlocal-policy = /tmp/private-local-policy\n')
done = run_cli('--noupdate', '--registry-view=policy')
assert done.returncode == 0, done.stdout + done.stderr
assert {name: (rules / name).read_bytes() for name in names} == before
tree.getroot().remove(entry)
tree.getroot().set('num_entries', str(len(tree.getroot())))
tree.write(directory / 'Registry.pol.xml', encoding='utf-8')
done = run_cli('--nodomain', '--registry-view=policy')
assert done.returncode == 0, done.stdout + done.stderr
assert all(not (rules / name).exists() for name in names)
assert api.read_bytes() == api_content
assert foreign.read_text() == 'administrator rule'
assert journal.read_bytes() == b'retired journal fixture'
''', runtime_profiles=True, as_root=True, private_state=True,
            binds=('--tmpfs', '/etc/polkit-1', '--ro-bind', str(templates), '/usr/share/gpupdate/templates'))
