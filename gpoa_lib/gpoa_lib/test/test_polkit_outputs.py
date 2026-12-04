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

"""SDK and GPO application own disjoint, fixed Polkit output names."""

from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import jinja2

from gpoa_lib import ApplierPluginRunner, ApplierRunner, StorageWriter
from gpoa_lib.frontend.appliers.polkit import polkit


POLKIT = 'Software/BaseALT/Policies/Polkit'
LOCKS = 'Software/BaseALT/Policies/PolkitLocks'
DENY = 'Software/Policies/Microsoft/Windows/RemovableStorageDevices'
SETTINGS = 'Software/BaseALT/Policies/GPUpdate'
MACHINE_FILES = ('49-gpoa_disk_permissions.rules', '49-alt_group_policy_permissions.rules',
                 '47-alt_group_policy_permissions.rules')
API_FILES = ('49-z-gpupdate-api-49-gpoa_disk_permissions.rules',
             '49-z-gpupdate-api-49-alt_group_policy_permissions.rules',
             '49-z-gpupdate-api-47-alt_group_policy_permissions.rules')


class PolkitOutputTests(unittest.TestCase):
    def test_inaccessible_empty_outputs_are_failed_cleanup_not_success(self):
        lstat = Path.lstat
        def inaccessible(path):
            if path.suffix == '.rules':
                raise PermissionError('private cleanup failure')
            return lstat(path)
        for runner_type in (ApplierRunner, ApplierPluginRunner):
            with self.subTest(runner=runner_type.__name__), TemporaryDirectory() as temporary, \
                    patch.object(polkit, '_polkit__policy_dir', temporary), \
                    patch.object(Path, 'lstat', inaccessible):
                result = runner_type(data={LOCKS: {'org.example.action': 0}}).run('polkit')
                self.assertFalse(result, 'unreadable reserved names were reported as cleaned')

    def test_failed_rule_render_or_publication_is_not_sdk_success(self):
        templates = Path(__file__).resolve().parents[3] / 'gpoa/templates'
        for runner_type in (ApplierRunner, ApplierPluginRunner):
            for failure in ('template', 'replace'):
                with self.subTest(runner=runner_type.__name__, failure=failure), TemporaryDirectory() as temporary:
                    rules = Path(temporary)
                    target = rules / API_FILES[1]
                    target.write_text('working API rule')
                    loader = jinja2.DictLoader({}) if failure == 'template' else jinja2.FileSystemLoader(templates)
                    with patch.object(polkit, '_polkit__policy_dir', str(rules)), \
                            patch.object(polkit, '_polkit__template_environment', jinja2.Environment(loader=loader)):
                        if failure == 'replace':
                            with patch('os.replace', side_effect=OSError('private fixture error')):
                                result = runner_type(data={POLKIT: {'org.example.action': 'No'}}).run('polkit')
                        else:
                            result = runner_type(data={POLKIT: {'org.example.action': 'No'}}).run('polkit')
                    self.assertFalse(result)
                    self.assertGreater(result.data.failed_count, 0)
                    self.assertEqual(target.read_text(), 'working API rule')

    def test_sdk_named_and_batch_calls_write_and_clear_only_api_files(self):
        templates = Path(__file__).resolve().parents[3] / 'gpoa/templates'
        data = {SETTINGS: {'PolkitApplier': 1}, DENY: {'Deny_All': 1},
                POLKIT: {'org.example.normal': 'Yes', 'org.example.locked': 'No'},
                LOCKS: {'org.example.locked': 1}}
        empty = {SETTINGS: {'PolkitApplier': 1}, DENY: {'Deny_All': 0},
                 LOCKS: {'org.example.locked': 0}}
        def apply(mode, rows):
            if mode == 'runner':
                return ApplierRunner(data=rows).run('polkit')
            runner = ApplierPluginRunner(data=rows)
            if mode == 'named':
                return runner.run('polkit')
            return runner.run(keys=[section + '/' + key for section, fields in rows.items()
                                    if section != SETTINGS for key in fields])
        for mode in ('runner', 'named', 'batch'):
            with self.subTest(mode=mode), TemporaryDirectory() as temporary:
                rules = Path(temporary)
                before = {name: ('existing GPO ' + name).encode() for name in MACHINE_FILES}
                for name, content in before.items():
                    (rules / name).write_bytes(content)
                with patch.object(polkit, '_polkit__policy_dir', str(rules)), \
                        patch.object(polkit, '_polkit__template_environment',
                                     jinja2.Environment(loader=jinja2.FileSystemLoader(templates))):
                    result = apply(mode, data)
                    self.assertTrue(result, result.error)
                    self.assertEqual({name: (rules / name).read_bytes() for name in MACHINE_FILES}, before)
                    self.assertTrue(all((rules / name).is_file() for name in API_FILES))
                    self.assertLess(max(MACHINE_FILES), min(API_FILES))
                    self.assertIn('polkit.Result.NO', (rules / API_FILES[2]).read_text())
                    self.assertIn('polkit.Result.YES', (rules / API_FILES[1]).read_text())
                    result = apply(mode, empty)
                    self.assertTrue(result, result.error)
                    self.assertEqual({path.name for path in rules.glob('*.rules')}, set(MACHINE_FILES))
                    self.assertEqual({name: (rules / name).read_bytes() for name in MACHINE_FILES}, before)

    @unittest.skipUnless(shutil.which('dconf'), 'dconf is required for binary source tests')
    def test_database_and_profile_sources_do_not_select_policy_output_names(self):
        templates = Path(__file__).resolve().parents[3] / 'gpoa/templates'
        data = {SETTINGS: {'PolkitApplier': 1}, POLKIT: {'org.example.api': 'Yes'}}
        for runner_type in (ApplierRunner, ApplierPluginRunner):
            for source in ('db_path', 'registry_profile'):
                with self.subTest(runner=runner_type.__name__, source=source), TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    database = root / 'policy'
                    StorageWriter(db_path=database).write(data).compile()
                    rules = root / 'rules'; rules.mkdir()
                    target = rules / MACHINE_FILES[1]
                    target.write_text('existing GPO')
                    options = {'db_path': database} if source == 'db_path' else {'registry_profile': True}
                    with patch.object(polkit, '_polkit__policy_dir', str(rules)), \
                            patch.object(polkit, '_polkit__template_environment',
                                         jinja2.Environment(loader=jinja2.FileSystemLoader(templates))), \
                            patch('gpoa_lib.storage.registry_profile.read_registry_profile', return_value=data):
                        result = runner_type(**options).run('polkit')
                    self.assertTrue(result, result.error)
                    self.assertEqual(target.read_text(), 'existing GPO')
                    self.assertIn('org.example.api', (rules / API_FILES[1]).read_text())

    @unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'), 'bubblewrap and dconf are required')
    def test_partial_machine_dependency_blocks_active_but_not_disabled_user_rules(self):
        from gpoa_lib.test import test_storage_writer_native as native
        native.StorageWriterNativeTests.run_program(self, '''
from gpoa_lib.frontend.polkit_applier import polkit_applier_user
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.managed_scope import with_assignment_manifest
from gpoa_lib.storage.registry_profile import RegistryProfileView
from pathlib import Path
StorageWriter('policy').write(with_assignment_manifest({}, source='local', complete=False)).compile()
rules = Path('/etc/polkit-1/rules.d'); rules.mkdir(parents=True)
target = rules / '48-alt_group_policy_permissions_user.fixture-user.rules'
target.write_text('working User rule')
for enabled in (0, 1):
    data = {'Software/BaseALT/Policies/GPUpdate': {'PolkitApplierUser': enabled},
            'Software/BaseALT/Policies/Polkit': {'org.example.action': 'No'}}
    managed = with_assignment_manifest(data)
    StorageWriter('policy', uid=1001).clear().write(managed).compile()
    class Profile(RegistryProfileView):
        @staticmethod
        def _read(uid, **options):
            return data if uid is not None else {}
    view = Profile(Dconf_registry, uid=1001, contextual=True, managed=managed)
    result = polkit_applier_user(view, 'fixture-user').admin_context_apply()
    assert result.status == ('failed' if enabled else 'skipped'), result.to_dict()
    assert target.read_text() == 'working User rule'
''', private_state=True, binds=('--tmpfs', '/etc/polkit-1'))

    @unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'), 'bubblewrap and dconf are required')
    def test_user_cleanup_keeps_api_and_other_user_files_without_private_state(self):
        from gpoa_lib.test import test_storage_writer_native as native
        templates = Path(__file__).resolve().parents[3] / 'gpoa/templates'
        native.StorageWriterNativeTests.run_program(self, '''
from gpoa_lib.frontend.polkit_applier import polkit_applier_user
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.managed_scope import with_assignment_manifest
from gpoa_lib.storage.registry_profile import RegistryProfileView
from pathlib import Path
StorageWriter('policy').write({'Software/OldPolicy': {'Value': 'legacy'}}).compile()
rules = Path('/etc/polkit-1/rules.d'); rules.mkdir(parents=True)
names = ('48-gpoa_disk_permissions_user.fixture-user.rules',
         '48-alt_group_policy_permissions_user.fixture-user.rules')
other = rules / '48-alt_group_policy_permissions_user.another-user.rules'
other.write_text('other user')
api = rules / '49-z-gpupdate-api-48-alt_group_policy_permissions_user.fixture-user.rules'
api.write_text('API user output')
for name in names:
    (rules / name).write_text('legacy user rule without a journal')
data = {'Software/BaseALT/Policies/GPUpdate': {'PolkitApplierUser': 1}}
class Profile(RegistryProfileView):
    @staticmethod
    def _read(uid, **options):
        return data
managed = with_assignment_manifest(data)
StorageWriter('policy', uid=1001).write(managed).compile()
view = Profile(Dconf_registry, uid=1001, contextual=True, managed=managed)
assert view.handler_required('polkit')
result = polkit_applier_user(view, 'fixture-user').admin_context_apply()
assert not result.failed_count, result.to_dict()
assert all(not (rules / name).exists() for name in names)
assert other.read_text() == 'other user'
assert api.read_text() == 'API user output'
assert not Path('/var/lib/gpupdate/resource-state').exists()
''', private_state=True, binds=('--tmpfs', '/etc/polkit-1', '--ro-bind',
                                str(templates), '/usr/share/gpupdate/templates'))
