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

import os
from pathlib import Path
import pwd
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.frontend.appliers.file_cp import Files_cp
from gpoa_lib.storage.dynamic_attributes import DynamicAttributes
from gpoa_lib.util import xdg
from gpoa_lib.util.secure_paths_config import SecurePathPolicy
from gpoa_lib.util.util import get_user_info
from gpoa_lib.util.windows_vars import WindowsVarExpander


class UserDirsFirstLoginTests(unittest.TestCase):
    def test_user_files_home_macro_does_not_initialize_xdg_even_if_copy_fails(self):
        # Exercise Files_cp -> real macro expansion -> real XDG helper. Only
        # process/NSS boundaries are mocked; all file writes stay in the fixture.
        for missing_source in (False, True):
            for secure_permissions in (False, True):
                with self.subTest(missing_source=missing_source, secure_permissions=secure_permissions), \
                        tempfile.TemporaryDirectory(prefix='gpoa-user-dirs-') as directory:
                    WindowsVarExpander.clear_cache()
                    get_user_info.cache_clear()
                    try:
                        self.check_first_login(Path(directory), missing_source, secure_permissions)
                    finally:
                        WindowsVarExpander.clear_cache()
                        get_user_info.cache_clear()

    def check_first_login(self, root, missing_source, secure_permissions):
        home = root / 'new-user'
        home.mkdir()
        account = pwd.struct_passwd(('first-login-user', 'x', os.getuid(), os.getgid(),
                                     'Fixture', str(home), '/bin/sh'))
        item = DynamicAttributes(targetPath='%HOME%/large_test_file2.bin',
            fromPath='//gpui.alt/sysvol/gpui.alt/large_test_file2.bin', action='U',
            readOnly=False, archive=False, hidden=False, suppress=False, executable=False)
        cache = Mock()
        content = b'first-login fixture'
        def store(source, target, **kwargs):
            if missing_source:
                raise FileNotFoundError('fixture SYSVOL source is unavailable')
            target.write_bytes(content)
        cache.store.side_effect = store
        execution_check = Mock()
        execution_check.get_list_markers.return_value = []
        execution_check.get_list_paths.return_value = []
        with patch.dict(os.environ, {'HOME': '/root', 'USER': 'root', 'LANG': 'C.UTF-8'}, clear=True), \
                patch('gpoa_lib.util.util.pwd.getpwnam', return_value=account), \
                patch('gpoa_lib.util.windows_vars.get_machine_name', return_value='PC5$'), \
                patch.object(xdg, '_get_system_lang', return_value='ru_RU.UTF-8'), \
                patch.object(xdg.os, 'getuid', return_value=0), \
                patch.object(xdg.os, 'geteuid', return_value=0), \
                patch.object(xdg.os, 'getgrouplist', return_value=[account.pw_gid]), \
                patch.object(xdg.subprocess, 'run', return_value=subprocess.CompletedProcess(
                    [], 0, str(home / 'Рабочий стол') + '\n', '')) as run:
            if missing_source:
                with self.assertRaises(FileNotFoundError):
                    Files_cp(item, cache, execution_check, account.pw_name,
                             secure_permissions=secure_permissions, secure_path_policy=SecurePathPolicy())
            else:
                Files_cp(item, cache, execution_check, account.pw_name,
                         secure_permissions=secure_permissions, secure_path_policy=SecurePathPolicy())
            run.assert_not_called()
        target = home / 'large_test_file2.bin'
        self.assertEqual(list(home.iterdir()), [] if missing_source else [target])
        if not missing_source:
            self.assertEqual(target.read_bytes(), content)
            self.assertEqual((target.stat().st_uid, target.stat().st_gid),
                             (account.pw_uid, account.pw_gid))


if __name__ == '__main__':
    unittest.main()
