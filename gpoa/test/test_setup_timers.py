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

import importlib.util
from importlib.machinery import SourceFileLoader
from pathlib import Path
import unittest
from unittest.mock import Mock, patch


class SetupTimersTest(unittest.TestCase):
    def test_only_timers_in_existing_managers_are_stopped(self):
        loader = SourceFileLoader('setup_timers_test', str(Path(__file__).parents[1] / 'gpupdate-setup'))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        module = importlib.util.module_from_spec(spec)
        loader.exec_module(module)
        with patch.object(module, 'runcmd', side_effect=[(0, ''), (0,
                'user@1001.service loaded active running User Manager\n'
                'user@1002.service loaded active running User Manager\n')]) as command, \
                patch.object(module.pwd, 'getpwuid', return_value=Mock(
                    pw_gid=100, pw_name='alice', pw_dir='/home/alice')), \
                patch.object(module.os.path, 'exists', return_value=True), \
                patch.object(module.subprocess, 'run') as run:
            self.assertEqual([], module.stop_policy_timers())
        self.assertEqual(2, run.call_count)
        for call in run.call_args_list:
            self.assertEqual(['/bin/systemctl', '--user', 'stop', 'gpupdate-user.timer'], call.args[0])
            self.assertNotIn('KRB5CCNAME', call.kwargs['env'])
        self.assertEqual(['/bin/systemctl', 'stop', 'gpupdate.timer'], command.call_args_list[0].args[0])
