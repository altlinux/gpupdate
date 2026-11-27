#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2026 BaseALT Ltd.
#

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.frontend.appliers.file_cp import Execution_check, Files_cp
from gpoa_lib.frontend.file_applier import file_applier_user
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.registry_profile import RegistryProfileView


class FileApplierHomeTestCase(unittest.TestCase):
    @patch('gpoa_lib.frontend.file_applier.homedir_exists', return_value=False)
    def test_missing_home_skips_before_file_processing(self, home_exists):
        applier = file_applier_user.__new__(file_applier_user)
        applier.username = 'domain-user'
        applier._file_applier_user__module_enabled = True
        applier.run = Mock()

        result = applier.admin_context_apply()

        home_exists.assert_called_once_with('domain-user')
        applier.run.assert_not_called()
        self.assertEqual(result.status, 'skipped')
        self.assertIn('home directory', result.error)

    def test_legacy_and_profile_file_markers_apply_the_same_permissions(self):
        branch = 'Software/BaseALT/Policies/GroupPolicies/Files'
        with TemporaryDirectory() as directory:
            target = Path(directory) / 'fixture.sh'
            target.touch()
            data = {branch: {'ExtensionMarker': ['.sh', '.py'], 'MarkerUsagePath': [directory]}}
            with patch.object(Dconf_registry, 'global_registry_dict', data), \
                    patch.object(RegistryProfileView, '_read', return_value=data), \
                    patch.object(Dconf_registry, 'get_storage', return_value=data):
                for storage in (Dconf_registry, RegistryProfileView(Dconf_registry)):
                    with self.subTest(storage=storage):
                        copier = Files_cp.__new__(Files_cp)
                        copier.exe_check = Execution_check(storage)
                        copier.secure_permissions = copier.executable = copier.readOnly = False
                        target.chmod(0o600)
                        copier.set_mod_file(target, 'fixture.sh')
                        self.assertEqual(target.stat().st_mode & 0o777, 0o755)
