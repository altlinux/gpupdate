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

from contextlib import ExitStack
import os
import pwd
import subprocess
import unittest
from unittest.mock import patch

from gpoa_lib.util import xdg
from gpoa_lib.util.util import get_user_info


class XdgDesktopTests(unittest.TestCase):
    def setUp(self):
        xdg.xdg_get_desktop.cache_clear()
        get_user_info.cache_clear()
        self.addCleanup(xdg.xdg_get_desktop.cache_clear)
        self.addCleanup(get_user_info.cache_clear)
        self.account = pwd.struct_passwd(('user@example.test', 'x', 21001, 21002,
                                         'Fixture', '/fixture/home with spaces', '/bin/sh'))
        self.desktop = self.account.pw_dir + '/Рабочий стол'
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.passwd = stack.enter_context(patch('gpoa_lib.util.util.pwd.getpwnam',
                                               return_value=self.account))
        self.uid = stack.enter_context(patch.object(xdg.os, 'getuid', return_value=0))
        self.euid = stack.enter_context(patch.object(xdg.os, 'geteuid', return_value=0))
        self.groups = stack.enter_context(patch.object(xdg.os, 'getgrouplist',
                                                      return_value=[21002, 21003]))
        self.exists = stack.enter_context(patch.object(xdg.os.path, 'exists', return_value=False))
        self.lang = stack.enter_context(patch.object(xdg, '_get_system_lang',
                                                    return_value='ru_RU.UTF-8'))
        self.run = stack.enter_context(patch.object(xdg.subprocess, 'run',
            return_value=subprocess.CompletedProcess([], 0, self.desktop + '\n', '')))
        stack.enter_context(patch.dict(os.environ, {
            'HOME': '/root', 'USER': 'root', 'USERNAME': 'root', 'LOGNAME': 'root',
            'XDG_CONFIG_HOME': '/root/.config', 'XDG_CACHE_HOME': '/root/.cache',
            'XDG_DATA_HOME': '/root/.local/share', 'XDG_STATE_HOME': '/root/.local/state',
            'XDG_RUNTIME_DIR': '/run/user/0', 'DBUS_SESSION_BUS_ADDRESS': 'root-session',
            'LANG': 'C.UTF-8', 'LANGUAGE': 'en_US',
            'GPOA_FIXTURE_SECRET': 'not-for-the-child', 'BASH_ENV': '/root/shell-env',
        }, clear=True))

    def assert_user_command(self, command):
        options = command.kwargs
        self.assertEqual(options.get('user'), self.account.pw_uid)
        self.assertEqual(options.get('group'), self.account.pw_gid)
        self.assertEqual(options.get('extra_groups'), [21002, 21003])
        self.assertEqual(options.get('cwd'), self.account.pw_dir)
        self.assertEqual(options.get('timeout'), 15)
        self.assertTrue(options.get('check'))
        env = options['env']
        for name in ('USER', 'USERNAME', 'LOGNAME'):
            self.assertEqual(env[name], self.account.pw_name)
        self.assertEqual(env['HOME'], self.account.pw_dir)
        for name, suffix in (('XDG_CONFIG_HOME', '.config'), ('XDG_CACHE_HOME', '.cache'),
                             ('XDG_DATA_HOME', '.local/share'), ('XDG_STATE_HOME', '.local/state')):
            self.assertEqual(env[name], os.path.join(self.account.pw_dir, suffix))
        self.assertNotIn('XDG_RUNTIME_DIR', env)
        self.assertNotIn('DBUS_SESSION_BUS_ADDRESS', env)
        self.assertNotIn('GPOA_FIXTURE_SECRET', env)
        self.assertNotIn('BASH_ENV', env)
        self.assertEqual(env['PATH'], os.defpath)

    def test_first_login_initializes_and_queries_as_the_target_account(self):
        self.assertEqual(xdg.xdg_get_desktop('user@example.test', '/ignored'), self.desktop)
        self.assertEqual([call.args[0] for call in self.run.call_args_list],
                         [['xdg-user-dirs-update'], ['xdg-user-dir', 'DESKTOP']])
        for command in self.run.call_args_list:
            self.assert_user_command(command)
        update = self.run.call_args_list[0].kwargs['env']
        self.assertEqual(update['LANG'], 'ru_RU.UTF-8')
        self.assertEqual(update['LC_ALL'], 'ru_RU.UTF-8')
        self.assertNotIn('LANGUAGE', update)
        self.groups.assert_called_once_with(self.account.pw_name, self.account.pw_gid)
        self.assertEqual(os.environ['HOME'], '/root')
        self.assertEqual(os.environ['XDG_CONFIG_HOME'], '/root/.config')

    def test_existing_configuration_is_not_regenerated(self):
        self.exists.return_value = True
        self.assertEqual(xdg.xdg_get_desktop('user@example.test'), self.desktop)
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0], ['xdg-user-dir', 'DESKTOP'])
        self.assert_user_command(self.run.call_args)
        self.lang.assert_not_called()

    def test_c_or_unknown_locale_does_not_initialize_directories(self):
        for lang in ('C', 'C.UTF-8', None):
            with self.subTest(lang=lang):
                xdg.xdg_get_desktop.cache_clear()
                self.run.reset_mock()
                self.lang.return_value = lang
                self.assertEqual(xdg.xdg_get_desktop('user@example.test'), self.desktop)
                self.run.assert_called_once()
                self.assertEqual(self.run.call_args.args[0], ['xdg-user-dir', 'DESKTOP'])
                self.assert_user_command(self.run.call_args)

    def test_machine_context_only_reads_the_skeleton_configuration(self):
        self.assertEqual(xdg.xdg_get_desktop(None, '/etc/skel'), self.desktop)
        self.run.assert_called_once()
        self.assertEqual(self.run.call_args.args[0], ['xdg-user-dir', 'DESKTOP'])
        self.assertEqual(self.run.call_args.kwargs['env']['HOME'], '/etc/skel')
        self.assertEqual(self.run.call_args.kwargs['env']['XDG_CONFIG_HOME'], '/etc/skel/.config')
        self.passwd.assert_not_called()
        self.lang.assert_not_called()

    def test_already_running_as_target_user_does_not_attempt_privileged_group_changes(self):
        self.uid.return_value = self.euid.return_value = self.account.pw_uid
        xdg.xdg_get_desktop('user@example.test')
        for command in self.run.call_args_list:
            for option in ('user', 'group', 'extra_groups'):
                self.assertNotIn(option, command.kwargs)
            self.assertEqual(command.kwargs['env']['USER'], self.account.pw_name)
        self.groups.assert_not_called()

    def test_other_unprivileged_account_is_rejected_before_starting_commands(self):
        self.uid.return_value = self.euid.return_value = 22001
        with self.assertRaises(PermissionError):
            xdg.xdg_get_desktop('user@example.test')
        self.run.assert_not_called()

    def test_mixed_real_and_effective_identity_is_rejected(self):
        self.uid.return_value = 22001
        with self.assertRaises(PermissionError):
            xdg.xdg_get_desktop('user@example.test')
        self.run.assert_not_called()

    def test_failed_or_timed_out_update_never_retries_with_inherited_identity(self):
        for error in (subprocess.CalledProcessError(1, ['xdg-user-dirs-update']),
                      subprocess.TimeoutExpired(['xdg-user-dirs-update'], 15)):
            with self.subTest(error=type(error).__name__):
                xdg.xdg_get_desktop.cache_clear()
                self.run.reset_mock()
                self.run.side_effect = error
                with self.assertRaises(type(error)):
                    xdg.xdg_get_desktop('user@example.test')
                self.run.assert_called_once()
                self.assert_user_command(self.run.call_args)

    def test_failed_query_is_not_cached(self):
        self.exists.return_value = True
        self.run.side_effect = subprocess.CalledProcessError(1, ['xdg-user-dir', 'DESKTOP'])
        with self.assertRaises(subprocess.CalledProcessError):
            xdg.xdg_get_desktop('user@example.test')
        self.run.side_effect = None
        self.assertEqual(xdg.xdg_get_desktop('user@example.test'), self.desktop)
        self.assertEqual(self.run.call_count, 2)

    def test_empty_desktop_output_is_rejected_instead_of_becoming_root_path(self):
        self.exists.return_value = True
        self.run.return_value.stdout = '\n'
        with self.assertRaises(ValueError):
            xdg.xdg_get_desktop('user@example.test')

    def test_result_cache_is_per_user_and_can_be_cleared(self):
        self.exists.return_value = True
        other = pwd.struct_passwd(('other-user', 'x', 22001, 21002,
                                   'Fixture', '/fixture/other', '/bin/sh'))
        self.passwd.side_effect = lambda username: self.account if username == self.account.pw_name else other
        self.run.side_effect = lambda command, **options: subprocess.CompletedProcess(
            command, 0, options['env']['HOME'] + '/Desktop\n', '')
        for account in (self.account, other, self.account):
            self.assertEqual(xdg.xdg_get_desktop(account.pw_name), account.pw_dir + '/Desktop')
        self.assertEqual(self.run.call_count, 2)
        xdg.xdg_get_desktop.cache_clear()
        xdg.xdg_get_desktop(self.account.pw_name)
        self.assertEqual(self.run.call_count, 3)


if __name__ == '__main__':
    unittest.main()
