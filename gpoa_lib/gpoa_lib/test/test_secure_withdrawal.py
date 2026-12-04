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

"""Failed protected withdrawals remain errors even with bypassErrors."""

from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gpoa_lib.frontend.file_applier import file_applier, file_applier_user
from gpoa_lib.frontend.folder_applier import folder_applier, folder_applier_user
from gpoa_lib.frontend.ini_applier import ini_applier, ini_applier_user
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.util.secure_paths_config import SecurePathPolicy, SecurePathRule
from gpoa_lib.util.util import get_user_info


class SecureWithdrawalTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.target = self.root / 'managed.ini'
        self.victim = self.root / 'unrelated.ini'
        self.victim.write_bytes(b'[service]\ntoken=keep\n')
        self.registry = {}
        self.stack.enter_context(patch.object(Dconf_registry, 'get_storage',
                                             return_value=self.registry))
        get_user_info.cache_clear()
        self.addCleanup(get_user_info.cache_clear)
        self.stack.enter_context(patch('pwd.getpwnam', return_value=SimpleNamespace(
            pw_name='fixture', pw_dir=str(self.root), pw_uid=os.geteuid(), pw_gid=os.getegid())))
        self.storage = SimpleNamespace(get_files=lambda *args: [], get_ini=lambda *args: [],
            get_folders=lambda *args: [],
            get_key_value=lambda key: None, filter_hklm_entries=lambda *args: [])
        # Inject a temporary destination instead of changing the host's /etc.
        self.policy = SecurePathPolicy([
            SecurePathRule('file', str(self.target), 'private', 'fixture', None)])

    def handler(self, family, username, bypass):
        element = dict(uid='withdrawn', action='U', remove_policy=True, bypass_errors=bypass,
            targetPath=str(self.target), path=str(self.target), section='service', property='token')
        self.registry.clear()
        self.registry['Previous/Software/BaseALT/Policies/Preferences/' + (username or 'Machine')] = {
            family: [element]}
        if family == 'Files':
            return (file_applier_user(self.storage, None, username, secure_path_policy=self.policy)
                    if username else file_applier(self.storage, None, secure_path_policy=self.policy))
        return (ini_applier_user(self.storage, username, secure_path_policy=self.policy)
                if username else ini_applier(self.storage, secure_path_policy=self.policy))

    def apply(self, handler, username, family):
        if username and family == 'Inifiles':
            return handler.user_context_apply()
        return handler.apply()

    def test_links_cannot_hide_failed_withdrawals_or_modify_unrelated_contents(self):
        for family in ('Files', 'Inifiles'):
            for username in (None, 'fixture'):
                for bypass in (False, True):
                    for link in ('symlink', 'hardlink'):
                        with self.subTest(family=family, username=username, bypass=bypass, link=link):
                            if link == 'symlink':
                                self.target.symlink_to(self.victim)
                            else:
                                os.link(self.victim, self.target)
                            try:
                                handler = self.handler(family, username, bypass)
                                with self.assertRaises((ValueError, OSError)):
                                    self.apply(handler, username, family)
                                self.assertEqual(self.victim.read_bytes(), b'[service]\ntoken=keep\n')
                            finally:
                                self.target.unlink()

    def test_failed_withdrawal_can_retry_and_absent_target_is_a_noop(self):
        for family in ('Files', 'Inifiles'):
            for username in (None, 'fixture'):
                with self.subTest(family=family, username=username):
                    handler = self.handler(family, username, True)
                    self.target.symlink_to(self.victim)
                    try:
                        with self.assertRaises((ValueError, OSError)):
                            self.apply(handler, username, family)
                    finally:
                        self.target.unlink()
                    self.target.write_bytes(b'[service]\ntoken=managed\nkeep=yes\n')
                    # The same public handler can retry against the saved generation.
                    self.assertEqual(self.apply(handler, username, family).failed_count, 0)
                    if family == 'Files':
                        self.assertFalse(self.target.exists())
                    else:
                        self.assertNotIn(b'token', self.target.read_bytes())
                        self.assertIn(b'keep', self.target.read_bytes())
                        self.target.unlink()
                    self.assertEqual(self.apply(handler, username, family).failed_count, 0)

    def test_control_tree_withdrawal_is_not_silently_bypassed(self):
        with patch('gpoa_lib.util.secure_paths_config.CONFIG_PATH', str(self.target)):
            for username in (None, 'fixture'):
                for prefix in ('/', '//', '///'):
                    with self.subTest(username=username, prefix=prefix):
                        self.registry.clear()
                        self.registry['Previous/Software/BaseALT/Policies/Preferences/' +
                                      (username or 'Machine')] = {'Folders': [dict(
                            uid='withdrawn-folder', action='U', remove_policy=True,
                            bypass_errors=True, path=prefix + str(self.root).lstrip('/'))]}
                        if username:
                            handler = folder_applier_user(self.storage, username,
                                                          secure_path_policy=self.policy)
                            apply = handler.user_context_apply
                        else:
                            handler = folder_applier(self.storage, secure_path_policy=self.policy)
                            apply = handler.apply
                        with self.assertRaises(ValueError):
                            apply()
                        self.assertEqual(self.victim.read_bytes(), b'[service]\ntoken=keep\n')
