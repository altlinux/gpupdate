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


class ScriptStatusTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        loader = SourceFileLoader('script_status_test', str(Path(__file__).parents[1] / 'scripts_runner'))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        cls.module = importlib.util.module_from_spec(spec)
        loader.exec_module(cls.module)

    def test_failure_does_not_prevent_later_script(self):
        runner = self.module.Scripts_runner.__new__(self.module.Scripts_runner)
        runner.failed = 0
        with patch.object(self.module.subprocess, 'run', side_effect=[
                Mock(returncode=9), FileNotFoundError('missing'), Mock(returncode=0)]) as run:
            self.assertIn('status 9', runner.run_cmd_subprocess(['first']))
            self.assertIn('failed', runner.run_cmd_subprocess(['missing']))
            self.assertIn('Script run', runner.run_cmd_subprocess(['last']))
        self.assertEqual(3, run.call_count)
        self.assertEqual(2, runner.failed)

    def test_strict_status_is_opt_in(self):
        with patch.object(self.module, 'wait_for_process'), patch.object(
                self.module, 'Scripts_runner', return_value=Mock(failed=1)):
            self.assertEqual(0, self.module.main([]))
            self.assertEqual(1, self.module.main(['--fail-on-error']))

    def test_argument_failure_counts_and_later_command_remains(self):
        runner = self.module.Scripts_runner.__new__(self.module.Scripts_runner)
        runner.failed = 0
        runner.list_with_all_commands = []
        runner.read_args = Mock(side_effect=OSError('arguments unreadable'))
        runner.fill_list_cmd(['00000_first', '00000_first.arg', '00001_second'])
        self.assertEqual(runner.failed, 1)
        self.assertEqual(runner.list_with_all_commands, [['00001_second']])
        with patch.object(self.module, 'wait_for_process'), patch.object(self.module, 'Scripts_runner', return_value=runner):
            self.assertEqual(self.module.main(['--fail-on-error']), 1)
            self.assertEqual(self.module.main([]), 0)
