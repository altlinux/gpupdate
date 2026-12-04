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

"""CLI-owned diagnostics are coded; query results and child output stay raw."""

from contextlib import redirect_stdout
import io
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from .test_exit_propagation import load_script
from .test_freeipa_probe import load_probe


class CLIDiagnosticsTests(unittest.TestCase):
    def test_setup_failure_is_coded_and_status_queries_remain_plain(self):
        module = load_script('gpupdate-setup')
        with patch.object(module, '_run_main', side_effect=RuntimeError('fixture setup failure')), \
                self.assertLogs(level='ERROR') as captured:
            self.assertEqual(module.main(), 1)
        self.assertIn('core[E0000085]', captured.records[0].getMessage())
        output = io.StringIO()
        with patch.object(sys, 'argv', ['gpupdate-setup', 'status']), \
                patch.object(module, 'get_status', return_value=True), redirect_stdout(output):
            self.assertEqual(module.main(), 0)
        self.assertEqual(output.getvalue(), 'enabled\n')

    def test_script_results_do_not_log_arguments_or_intercept_child_output(self):
        module = load_script('scripts_runner')
        runner = module.Scripts_runner.__new__(module.Scripts_runner)
        runner.failed = 0
        def child(*args):
            print('child payload')
            return Mock(returncode=0)
        output = io.StringIO()
        with patch.object(module.subprocess, 'run', side_effect=child), \
                self.assertLogs(level='INFO') as captured, redirect_stdout(output):
            result = runner.run_cmd_subprocess(['/fixture/script', 'private-argument'])
        self.assertIn('Script run', result)
        self.assertEqual(output.getvalue(), 'child payload\n')
        self.assertIn('core[I0000045]', captured.records[0].getMessage())
        self.assertNotIn('private-argument', captured.records[0].getMessage())
        for failure in (Mock(returncode=7), OSError('private-exception-detail')):
            with patch.object(module.subprocess, 'run', **(
                    {'side_effect': failure} if isinstance(failure, Exception) else {'return_value': failure})), \
                    self.assertLogs(level='ERROR') as captured:
                self.assertIn('failed', runner.run_cmd_subprocess(['/fixture/script', 'private-argument']))
            self.assertIn('core[E0000089]', captured.records[0].getMessage())
            self.assertNotIn('private', captured.records[0].getMessage())
        self.assertEqual(runner.failed, 2)

    def test_script_runner_failure_keeps_opt_in_exit_status(self):
        module = load_script('scripts_runner')
        for arguments, expected in (([], 0), (['--fail-on-error'], 1)):
            with patch.object(module, 'wait_for_process'), \
                    patch.object(module, 'Scripts_runner', side_effect=ValueError('private detail')), \
                    self.assertLogs(level='ERROR') as captured:
                self.assertEqual(module.main(arguments), expected)
            self.assertIn('core[E0000092]', captured.records[0].getMessage())
            self.assertNotIn('private detail', captured.records[0].getMessage())

    def test_script_validation_directory_errors_and_summary_are_coded(self):
        module = load_script('scripts_runner')
        with patch.object(module.Scripts_runner, 'machine_runner_fill', return_value=[]):
            for mode, action, code in (('invalid', 'STARTUP', 'E0000096'), ('MACHINE', None, 'E0000097')):
                with self.subTest(code=code), self.assertLogs(level='ERROR') as captured:
                    runner = module.Scripts_runner(mode, action=action)
                self.assertEqual(runner.failed, 1)
                self.assertIn('core[' + code + ']', captured.records[0].getMessage())
            with self.assertLogs(level='INFO') as captured:
                runner = module.Scripts_runner('MACHINE', action='STARTUP')
            self.assertEqual(runner.failed, 0)
            self.assertIn('core[I0000044]', captured.records[0].getMessage())
        with patch.object(module.Path, 'iterdir', side_effect=PermissionError('private detail')), \
                self.assertLogs(level='ERROR') as captured:
            self.assertIsNone(runner.get_stack_dir('/fixture/scripts'))
        self.assertEqual(runner.failed, 1)
        self.assertIn('core[E0000090]', captured.records[0].getMessage())
        self.assertNotIn('private detail', captured.records[0].getMessage())

    def test_process_wait_reports_state_without_running_or_waiting_for_real_processes(self):
        module = load_script('scripts_runner')
        with patch.object(module, 'find_process_by_name_and_script', return_value=None), \
                self.assertLogs(level='INFO') as captured:
            module.wait_for_process('fixture', '/fixture/script')
        self.assertIn('core[I0000046]', captured.records[0].getMessage())
        process = Mock(pid=42)
        process.is_running.side_effect = [True, False]
        with patch.object(module, 'find_process_by_name_and_script', return_value=process), \
                patch.object(module.time, 'sleep'), self.assertLogs(level='INFO') as captured:
            module.wait_for_process('fixture', '/fixture/script')
        self.assertIn('core[I0000047]', captured.records[0].getMessage())
        self.assertIn('core[I0000048]', captured.records[1].getMessage())
        process.is_running.side_effect = module.psutil.NoSuchProcess(42)
        with patch.object(module, 'find_process_by_name_and_script', return_value=process), \
                self.assertLogs(level='WARNING') as captured:
            module.wait_for_process('fixture', '/fixture/script')
        self.assertIn('core[W0000063]', captured.records[0].getMessage())

    def test_freeipa_probe_failure_does_not_contact_a_server(self):
        module = load_probe()
        with patch.object(module, 'check_policy_server', side_effect=RuntimeError('no master')), \
                self.assertLogs(level='ERROR') as captured:
            self.assertEqual(module.main(), 1)
        self.assertIn('core[E0000095]', captured.records[0].getMessage())

    def test_fresh_helpers_emit_coded_stderr_without_default_root_prefix(self):
        script = '''
import sys
from unittest.mock import patch
from test.test_exit_propagation import load_script
from test.test_freeipa_probe import load_probe
if sys.argv[1] == 'setup':
    module = load_script('gpupdate-setup')
    with patch.object(module, '_run_main', side_effect=RuntimeError('fixture failure')):
        sys.exit(module.main())
elif sys.argv[1] == 'scripts':
    module = load_script('scripts_runner')
    with patch.object(module, 'wait_for_process'), patch.object(module, 'Scripts_runner', side_effect=RuntimeError('fixture failure')):
        sys.exit(module.main(['--fail-on-error']))
elif sys.argv[1] == 'probe':
    module = load_probe()
    with patch.object(module, 'check_policy_server', side_effect=RuntimeError('fixture failure')):
        sys.exit(module.main())
else:
    from gpoa_lib.util import machine_run as module
    with patch.object(module.os, 'geteuid', return_value=1001):
        sys.exit(module.main(['--', 'fixture-command']))
'''
        for helper, code in (('setup', '85'), ('scripts', '92'), ('probe', '95'), ('machine', '93')):
            with self.subTest(helper=helper):
                result = subprocess.run([sys.executable, '-B', '-c', script, helper],
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertRegex(result.stderr, r'^\d{4}-\d\d-\d\d .*\|core\[E00000' + code + r'\]\|')
                self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
