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

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test.test_exit_propagation import load_script


class CliTargetTests(unittest.TestCase):
    def test_unknown_root_user_does_not_create_either_runner(self):
        cli = load_script('gpupdate')
        for system in (False, True):
            args = SimpleNamespace(user='missing-user', target='USER', system=system,
                                   loglevel=5, force=False)
            with self.subTest(system=system), \
                    patch.object(cli, 'is_root', return_value=True), \
                    patch.object(cli.pwd, 'getpwnam', side_effect=KeyError), \
                    patch.object(cli, 'parse_cli_arguments', return_value=args), \
                    patch.object(cli, 'set_loglevel'), patch.object(cli, 'log'), \
                    patch.object(cli, 'try_directly') as direct, \
                    patch.object(cli, 'try_by_oddjob') as oddjob:
                self.assertEqual(cli.main(), cli.ExitCodeUpdater.FAIL_NO_RUNNER)
                direct.assert_not_called()
                oddjob.assert_not_called()

    def test_root_user_target_without_a_username_does_not_fall_back_to_machine(self):
        cli = load_script('gpupdate')
        args = SimpleNamespace(user=None, target='USER', system=True, loglevel=5, force=False)
        with patch.object(cli, 'is_root', return_value=True), \
                patch.object(cli, 'try_directly') as direct:
            self.assertIsNone(cli.runner_factory(args, args.target))
        direct.assert_not_called()
