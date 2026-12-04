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

import importlib.machinery
import importlib.util
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
import io
import uuid
from types import SimpleNamespace
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


def load_script(name):
    loader = importlib.machinery.SourceFileLoader(name + '_under_test', str(ROOT / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


class ExitPropagationTests(unittest.TestCase):
    def test_secure_paths_check_does_not_initialize_the_policy_backend(self):
        module = load_script('gpoa')
        output = io.StringIO()
        missing = '/etc/gpupdate-secure-check-' + uuid.uuid4().hex
        with patch.object(sys, 'argv', ['gpoa', '--check-secure-paths']), \
                patch('gpoa_lib.util.secure_paths_config.CONFIG_PATH', missing), \
                patch.object(module, 'backend_factory', side_effect=AssertionError('backend invoked')), \
                redirect_stdout(output):
            self.assertEqual(module.main(), 0)
        self.assertIn('0 additional rules', output.getvalue())

    def test_gpoa_cli_reports_expected_policy_failure_without_traceback(self):
        script = '''
import sys
from unittest.mock import patch
from test.test_exit_propagation import load_script
module = load_script('gpoa')
with patch.object(module, 'gpoa_controller') as factory:
    factory.return_value.is_machine = sys.argv[1] == 'computer'
    factory.return_value.username = 'fixture-user'
    error = getattr(module, sys.argv[2])
    factory.return_value.run.side_effect = error(sys.argv[3])
    sys.exit(module.main())
'''
        for target, error, message in (
                ('computer', 'ApplicationPreflightError', 'File preference application failed: files'),
                ('user', 'ApplicationPreflightError', 'File preference application failed: files_user'),
                ('computer', 'ApplicationPreflightError', 'Packages blocked'),
                ('computer', 'BranchFilterError', 'Invalid branch\nRefresh policy')):
            with self.subTest(target=target, error=error):
                result = subprocess.run([sys.executable, '-B', '-c', script, target, error, message],
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertRegex(result.stderr, r'^\d{4}-\d\d-\d\d .*\|core\[E0000083\]\|')
                self.assertIn(repr(message), result.stderr)
                self.assertIn("'target': " + repr(target), result.stderr)
                if target == 'user':
                    self.assertIn("'username': 'fixture-user'", result.stderr)
                self.assertEqual(len(result.stderr.splitlines()), 1, result.stderr)
                self.assertNotIn('Traceback', result.stderr)
                self.assertEqual(result.stdout, '')

    def test_expected_initialization_failure_has_no_fabricated_target(self):
        module = load_script('gpoa')
        with patch.object(module, 'gpoa_controller', side_effect=module.ApplicationPreflightError('blocked')), \
                patch.object(module, 'log') as log:
            self.assertEqual(module.main(), 1)
        log.assert_called_once_with('E83', {'reason': 'blocked'})

    def test_expected_failure_respects_log_filter_but_keeps_failure_status(self):
        module = load_script('gpoa')
        output = io.StringIO()
        with patch.object(module, 'gpoa_controller') as factory, \
                self.assertNoLogs(level='CRITICAL'), redirect_stderr(output):
            factory.return_value.run.side_effect = module.ApplicationPreflightError('blocked')
            self.assertEqual(module.main(), 1)
        self.assertEqual(output.getvalue(), '')

    def test_gpoa_cli_does_not_hide_unexpected_failures(self):
        module = load_script('gpoa')
        with patch.object(module, 'gpoa_controller') as factory:
            factory.return_value.run.side_effect = RuntimeError('unexpected failure')
            with self.assertRaisesRegex(RuntimeError, 'unexpected failure'):
                module.main()

    def test_freeipa_backend_initialization_failure_propagates(self):
        import backend
        config = Mock()
        config.get_backend.return_value = 'freeipa'
        credentials = Mock()
        credentials.get_domain.return_value = 'ipa.alt'
        with patch.object(backend, 'GPConfig', return_value=config), \
                patch.object(backend, 'get_policy_uid'), \
                patch.object(backend, 'log'), \
                patch('util.ipacreds.ipacreds', return_value=credentials), \
                patch('backend.freeipa_backend.freeipa_backend',
                      side_effect=RuntimeError('kinit failed')):
            with self.assertRaisesRegex(RuntimeError, 'kinit failed'):
                backend.backend_factory(None, 'host', True)

    def test_gpoa_controller_returns_backend_failure(self):
        module = load_script('gpoa')
        controller = module.gpoa_controller.__new__(module.gpoa_controller)
        controller.username, controller.is_machine, controller.noupdate = 'host', True, False
        controller._gpoa_controller__args = SimpleNamespace(dc=None, nodomain=False)
        with patch.object(module, 'get_policy_uid', return_value=None), \
                patch.object(module, 'is_root', return_value=True), \
                patch.object(module, 'backend_factory', side_effect=RuntimeError('kinit failed')), \
                patch.object(module, 'log'):
            with self.assertRaisesRegex(RuntimeError, 'kinit failed'):
                controller.start_backend()

    def test_gpupdate_maps_direct_exit_and_oddjob_reply(self):
        cli = load_script('gpupdate')
        args = SimpleNamespace(user=None, system=True, loglevel=5, force=False)
        with patch.object(cli, 'is_root', return_value=True), patch.object(cli, 'log'):
            for child_status, expected in ((1, 4), (0, 0)):
                with self.subTest(system=True, child_status=child_status), \
                        patch.object(cli.subprocess, 'run', return_value=
                                     subprocess.CompletedProcess(['gpoa'], child_status)) as run:
                    runners = cli.runner_factory(args, 'COMPUTER')
                    self.assertEqual(cli.run_appliers(runners), expected)
                    run.assert_called_once()
            args.system = False
            # This checks the CLI's handling of a D-Bus reply. The installed
            # oddjob-gpupdate helper currently returns 0 even if gpoa fails.
            for reply_status, expected in ((1, 4), (0, 0)):
                with self.subTest(system=False, reply_status=reply_status), \
                        patch.object(cli, 'dbus_runner', return_value=Mock(
                            run=Mock(return_value=reply_status))) as oddjob:
                    runners = cli.runner_factory(args, 'COMPUTER')
                    self.assertEqual(cli.run_appliers(runners), expected)
                    oddjob.assert_called_once_with(force=False)

    def test_timeout_keeps_first_failure_but_runs_the_other_target(self):
        cli = load_script('gpupdate')
        machine = Mock(run=Mock(side_effect=TimeoutError('oddjob not responding')))
        user = Mock(run=Mock(return_value=0))
        with patch.object(cli, 'log'):
            self.assertEqual(cli.run_appliers((machine, user)),
                             cli.ExitCodeUpdater.FAIL_GPUPDATE_COMPUTER_NOREPLY)
        machine.run.assert_called_once_with()
        user.run.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
