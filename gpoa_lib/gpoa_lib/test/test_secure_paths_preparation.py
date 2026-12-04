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

"""Computer preferences publish one complete configuration before other writes."""

from contextlib import ExitStack
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.frontend.ini_applier import ini_applier
from gpoa_lib.frontend.file_applier import file_applier
from gpoa_lib.frontend.secure_paths_preflight import prepare_secure_paths
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.dynamic_attributes import DynamicAttributes
from gpoa_lib.util.secure_paths_config import SecurePathPolicy
from gpoa_lib.applier_result import ApplierResult, ItemStatus
from frontend.frontend_manager import frontend_manager, ApplicationPreflightError


class SecurePathsPreparationTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.config = self.root / 'secure-paths.conf'
        self.real_fstat = os.fstat

        def root_installation(fd):
            info = self.real_fstat(fd)
            fields = list(info)
            fields[4] = fields[5] = 0
            if stat.S_ISDIR(info.st_mode):
                fields[0] &= ~0o022
            return os.stat_result(fields)

        self.stack.enter_context(patch('os.fstat', side_effect=root_installation))
        self.stack.enter_context(patch('os.geteuid', return_value=0))
        self.stack.enter_context(patch.object(Dconf_registry, 'get_storage', return_value={}))
        self.entries = []
        self.storage = Mock()
        self.storage.get_ini.return_value = self.entries
        self.storage.get_key_value.return_value = None
        self.storage.filter_hklm_entries.return_value = []

    def add_rule(self, profile='private'):
        for key, value in (('profile', profile), ('owner', 'root'), ('group', 'root')):
            self.entries.append(DynamicAttributes(path=str(self.config), action='U',
                section='file:/etc/myservice/credentials', property=key, value=value,
                disabled=False, uid=key, apply_once=True, bypass_errors=False,
                policy_guid='fixture', remove_policy=False))

    def test_multiple_ini_keys_are_validated_and_published_as_one_complete_rule(self):
        self.add_rule()
        applier = ini_applier(self.storage)
        policy = prepare_secure_paths({'ini': applier}, is_machine=True,
                                      config_path=self.config)
        self.assertEqual(policy.resolve('/etc/myservice/credentials'), (0o600, (0, 0)))
        self.assertEqual(self.config.stat().st_mode & 0o7777, 0o644)
        self.assertTrue(all(entry.applied for entry in self.entries))
        before = self.config.read_bytes()
        result = applier.apply()
        self.assertEqual(result.status, 'applied')
        self.assertEqual(self.config.read_bytes(), before)

    def test_invalid_candidate_does_not_replace_configuration_or_mark_apply_once(self):
        self.config.write_text('# previous valid configuration\n')
        self.config.chmod(0o644)
        self.add_rule('unknown-profile')
        applier = ini_applier(self.storage)
        with self.assertRaises(ValueError):
            prepare_secure_paths({'ini': applier}, is_machine=True,
                                 config_path=self.config)
        self.assertEqual(self.config.read_bytes(), b'# previous valid configuration\n')
        self.assertTrue(all(not getattr(entry, 'applied', None) for entry in self.entries))

    def test_file_replace_then_ini_patch_can_repair_a_broken_config_before_use(self):
        self.config.write_text('broken INI document\n')
        self.config.chmod(0o644)
        source = self.root / 'template'
        source.write_text('[file:/etc/myservice/credentials]\nprofile=private\nowner=root\ngroup=root\n')
        entry = DynamicAttributes(targetPath=str(self.config), fromPath=str(source),
            action='R', readOnly=False, archive=False, hidden=False, suppress=False,
            executable=False, disabled=False, uid='config-file', apply_once=True,
            bypass_errors=False, policy_guid='fixture', remove_policy=False)
        self.storage.get_files.return_value = [entry]
        self.entries.append(DynamicAttributes(path=str(self.config), action='U',
            section='file:/etc/myservice/credentials', property='profile',
            value='private-readonly', disabled=False, uid='config-patch', apply_once=False,
            bypass_errors=False, policy_guid='fixture', remove_policy=False))
        files = file_applier(self.storage, None, secure_path_policy=SecurePathPolicy())
        ini = ini_applier(self.storage, secure_path_policy=SecurePathPolicy())
        policy = prepare_secure_paths({'files': files, 'ini': ini}, is_machine=True,
                                      config_path=self.config)
        self.assertEqual(policy.resolve('/etc/myservice/credentials'), (0o400, (0, 0)))
        self.assertTrue(entry.applied)
        self.assertEqual(entry.managed_targets, [str(self.config)])
        self.assertEqual(files.apply().status, 'applied')
        self.assertEqual(ini.apply().status, 'applied')

    def test_root_user_phase_cannot_publish_computer_configuration(self):
        self.add_rule()
        applier = ini_applier(self.storage)
        with self.assertRaises(ValueError):
            prepare_secure_paths({'ini': applier}, is_machine=False,
                                 username='root', config_path=self.config)
        self.assertFalse(self.config.exists())

    def test_file_aliases_publish_only_through_the_computer_transaction(self):
        source = self.root / 'config-source'
        source.write_text('[file:/etc/myservice/credentials]\nprofile=private\nowner=root\ngroup=root\n')
        for prefix in ('/', '//', '///'):
            with self.subTest(prefix=prefix):
                entry = DynamicAttributes(targetPath=prefix + str(self.config).lstrip('/'),
                    fromPath=str(source), action='R', readOnly=False, archive=False,
                    hidden=False, suppress=False, executable=False, disabled=False,
                    uid='config-file', apply_once=True, bypass_errors=True,
                    policy_guid='fixture', remove_policy=False)
                self.storage.get_files.return_value = [entry]
                files = file_applier(self.storage, None, secure_path_policy=SecurePathPolicy())
                before = self.config.read_bytes() if self.config.exists() else None
                with self.assertRaises(ValueError):
                    prepare_secure_paths({'files': files}, is_machine=False,
                        username='root', config_path=self.config)
                self.assertEqual(self.config.read_bytes() if self.config.exists() else None, before)
                self.assertFalse(getattr(entry, 'applied', None))
                policy = prepare_secure_paths({'files': files}, is_machine=True,
                                              config_path=self.config)
                self.assertEqual(policy.resolve('/etc/myservice/credentials'), (0o600, (0, 0)))
                self.assertEqual(files.apply().status, 'applied')
                self.assertTrue(entry.applied)

    def test_control_aliases_keep_computer_transaction_and_user_authority(self):
        for prefix in ('/', '//', '///'):
            with self.subTest(prefix=prefix):
                self.entries.clear()
                self.add_rule()
                for entry in self.entries:
                    entry.path = prefix + str(self.config).lstrip('/')
                applier = ini_applier(self.storage, secure_path_policy=SecurePathPolicy())
                before = self.config.read_bytes() if self.config.exists() else None
                with self.assertRaises(ValueError):
                    prepare_secure_paths({'ini': applier}, is_machine=False,
                        username='root', config_path=self.config)
                self.assertEqual(self.config.read_bytes() if self.config.exists() else None, before)
                policy = prepare_secure_paths({'ini': applier}, is_machine=True,
                                              config_path=self.config)
                self.assertEqual(policy.resolve('/etc/myservice/credentials'), (0o600, (0, 0)))
                self.assertEqual(len(applier.prepared_config_items), 3)
                self.assertEqual(applier.apply().failed_count, 0)
                self.assertEqual(self.config.stat().st_mode & 0o7777, 0o644)

    def manager(self, appliers):
        manager = frontend_manager.__new__(frontend_manager)
        manager.is_machine, manager.username = True, 'fixture-host'
        manager.results, manager.resource_results = [], []
        manager.blocked_appliers, manager.preparation_failures = {}, {}
        manager.machine_appliers = appliers
        return manager

    def test_frontend_prepares_configuration_before_running_ini_preferences(self):
        self.add_rule()
        ini = ini_applier(self.storage, secure_path_policy=SecurePathPolicy())
        manager = self.manager({'ini': ini})
        with patch('gpoa_lib.frontend.secure_paths_preflight.CONFIG_PATH', str(self.config)), \
                patch('frontend.frontend_manager.is_root', return_value=True), \
                patch('frontend.frontend_manager.plugin_manager',
                      return_value=Mock(packages_ready=True, results=[])):
            manager.apply_parameters()
        self.assertEqual(manager.secure_path_policy.resolve('/etc/myservice/credentials'),
                         (0o600, (0, 0)))
        self.assertIs(manager.secure_path_policy, ini.secure_path_policy)

    def test_file_preference_failures_are_reported_in_legacy_mode(self):
        for name in ('files', 'ini', 'folders'):
            with self.subTest(name=name):
                handler = SimpleNamespace(apply=lambda: ApplierResult(name, 'partial',
                    items=[ItemStatus('fixture', 'set', 'failed', 'cannot protect')]))
                manager = self.manager({name: handler})
                with patch('gpoa_lib.frontend.secure_paths_preflight.CONFIG_PATH', str(self.config)), \
                        patch('frontend.frontend_manager.is_root', return_value=True), \
                        patch('frontend.frontend_manager.plugin_manager',
                              return_value=Mock(packages_ready=True, results=[])):
                    with self.assertRaises(ApplicationPreflightError):
                        manager.apply_parameters()


if __name__ == '__main__':
    unittest.main()
