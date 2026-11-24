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

import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.util.config import GPConfig
from .test_setup_update import load_setup


class SetupErrorsTests(unittest.TestCase):
    def setUp(self):
        self.module = load_setup()
        self.config = Mock()
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        for name, value in (('GPConfig', self.config),
                            ('get_default_policy_name', 'workstation'),
                            ('get_custom_policy_dir', '/unused'),
                            ('Ini_file', Mock(modified=True))):
            self.stack.enter_context(patch.object(self.module, name, return_value=value))
        self.stack.enter_context(patch.object(self.module.os.path, 'isdir', return_value=True))
        self.server = self.stack.enter_context(patch.object(self.module, 'verify_freeipa_server'))
        self.verify = self.stack.enter_context(patch.object(self.module, 'verify_freeipa_cifs'))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.original_runcmd = self.module.runcmd
        self.command = self.stack.enter_context(patch.object(
            self.module, 'runcmd', side_effect=self.run_command))

    @staticmethod
    def run_command(command):
        if 'is-enabled' in command:
            return 0, 'enabled\n'
        if command == ['/usr/sbin/control', 'system-auth']:
            return 0, 'sss\n'
        if 'list-units' in command:
            return 0, ''
        return 0, ''

    def test_enable_freeipa_and_samba(self):
        for backend in ('freeipa', 'samba', 'local'):
            with self.subTest(backend=backend):
                self.command.reset_mock()
                self.verify.reset_mock()
                self.server.reset_mock()
                self.module.enable_gp(None, backend)
                self.config.set_backend.assert_called_with(backend)
                commands = [call.args[0] for call in self.command.call_args_list]
                self.assertEqual(
                    ['/usr/sbin/ipa-client-samba', '--unattended'] in commands,
                    backend == 'freeipa')
                self.assertEqual(self.verify.call_count, int(backend == 'freeipa'))
                self.assertEqual(self.server.call_count, int(backend == 'freeipa'))
                self.assertIn(['/bin/systemctl', '--global', 'enable',
                               'gpupdate-user.timer'], commands)

    def test_failures_are_reported_and_policies_disabled(self):
        failures = [
            ['/usr/sbin/control', 'system-policy', 'gpupdate'],
            ['/usr/sbin/gpoa', '--nodomain', '--loglevel', '5'],
            ['/bin/systemctl', 'enable', 'gpupdate.service'],
            ['/usr/sbin/ipa-client-samba', '--unattended'],
        ]
        for failed in failures:
            with self.subTest(command=failed), patch.object(self.module, 'disable_gp') as disable:
                self.command.side_effect = lambda cmd: (
                    (7, 'injected failure') if cmd == failed else self.run_command(cmd))
                with self.assertRaisesRegex(RuntimeError, 'injected failure'):
                    self.module.enable_gp(None, 'freeipa')
                disable.assert_called_once_with()

    def test_unenabled_unit_is_an_error(self):
        self.command.side_effect = lambda cmd: (
            (1, 'disabled\n') if 'is-enabled' in cmd else self.run_command(cmd))
        with patch.object(self.module, 'disable_gp') as disable:
            with self.assertRaisesRegex(RuntimeError, 'gpupdate.service is not enabled'):
                self.module.enable_gp(None, 'freeipa')
            disable.assert_called_once_with()

    def test_already_configured_requires_working_cifs(self):
        self.command.side_effect = lambda cmd: (
            (1, 'already configured') if cmd[0] == '/usr/sbin/ipa-client-samba'
            else self.run_command(cmd))
        self.module.enable_gp(None, 'freeipa')
        self.verify.assert_called_once_with()
        self.verify.side_effect = RuntimeError('CIFS keytab is missing')
        with patch.object(self.module, 'disable_gp') as disable:
            with self.assertRaisesRegex(RuntimeError, 'CIFS keytab is missing'):
                self.module.enable_gp(None, 'freeipa')
            disable.assert_called_once_with()

    def test_already_exists_is_installer_failure(self):
        self.command.side_effect = lambda cmd: (
            (1, 'SMB service principal already exists')
            if cmd[0] == '/usr/sbin/ipa-client-samba' else self.run_command(cmd))
        with patch.object(self.module, 'disable_gp') as disable:
            with self.assertRaisesRegex(RuntimeError, 'already exists'):
                self.module.enable_gp(None, 'freeipa')
            disable.assert_called_once_with()
        self.verify.assert_not_called()

    def test_already_configured_with_mismatched_keys_fails(self):
        self.command.side_effect = lambda cmd: (
            (1, 'already configured') if cmd[0] == '/usr/sbin/ipa-client-samba'
            else self.run_command(cmd))
        self.verify.side_effect = RuntimeError('Keytab contains no suitable keys')
        with patch.object(self.module, 'disable_gp') as disable:
            with self.assertRaisesRegex(RuntimeError, 'no suitable keys'):
                self.module.enable_gp(None, 'freeipa')
            disable.assert_called_once_with()

    def test_initial_error_survives_failed_cleanup(self):
        self.command.side_effect = OSError('command missing')
        with patch.object(self.module, 'disable_gp', side_effect=RuntimeError('cleanup failed')):
            with self.assertRaisesRegex(RuntimeError, 'command missing.*cleanup failed'):
                self.module.enable_gp(None, 'freeipa')

    def test_missing_server_fails_before_local_changes(self):
        self.server.side_effect = RuntimeError('Group Policy Master not found')
        with patch.object(self.module, 'disable_gp') as disable:
            with self.assertRaisesRegex(RuntimeError, 'Group Policy Master not found'):
                self.module.enable_gp(None, 'freeipa')
        self.command.assert_not_called()
        self.verify.assert_not_called()
        disable.assert_not_called()

    def test_samba_config_write_failure_is_reported(self):
        with patch.object(self.module, 'Ini_file', return_value=Mock(modified=False)), \
                patch.object(self.module, 'disable_gp') as disable:
            with self.assertRaisesRegex(RuntimeError, 'Cannot configure log level'):
                self.module.enable_gp(None, 'freeipa')
            disable.assert_called_once_with()

    def test_disable_checks_commands_and_continues_cleanup(self):
        failed = ['/bin/systemctl', 'disable', 'gpupdate.service']
        self.command.side_effect = lambda cmd: (
            (5, 'disable failed') if cmd == failed else self.run_command(cmd))
        with self.assertRaisesRegex(RuntimeError, 'disable failed'):
            self.module.disable_gp()
        self.command.assert_any_call(['/bin/systemctl', '--global', 'disable',
                                      'gpupdate-scripts-run-user.service'])
        self.config.set_backend.assert_called_once_with()

    def test_disable_selects_local_or_remote_policy(self):
        for scheme, expected in (('local', 'local'), ('sss', 'remote')):
            with self.subTest(scheme=scheme):
                self.command.reset_mock()
                self.command.side_effect = lambda cmd: (
                    (0, scheme + '\n') if cmd == ['/usr/sbin/control', 'system-auth']
                    else self.run_command(cmd))
                self.module.disable_gp()
                self.command.assert_any_call(['/usr/sbin/control', 'system-policy', expected])

    def test_command_stderr_is_preserved(self):
        with patch.object(self.module.subprocess, 'run', return_value=
                          subprocess.CompletedProcess(['command'], 3, 'diagnostic')) as run:
            self.assertEqual((3, 'diagnostic'), self.original_runcmd(['command']))
            self.assertEqual(subprocess.STDOUT, run.call_args.kwargs['stderr'])

    def make_config(self, directory):
        path = Path(directory, 'gpupdate.ini')
        config = GPConfig(config_path=str(path))
        config.full_config.read_dict({
            'gpoa': {'backend': 'freeipa', 'local-policy': 'custom'},
            'samba': {'dc': 'dc.example.test'},
        })
        config.write_config()
        return config, path

    def test_update_kdc_failure_preserves_config_and_does_not_start_setup(self):
        for policy, backend in ((None, None), ('replacement', 'freeipa')):
            with self.subTest(policy=policy, backend=backend), \
                    tempfile.TemporaryDirectory() as directory:
                config, path = self.make_config(directory)
                original = path.read_bytes()
                self.command.reset_mock()
                self.command.side_effect = lambda cmd: (
                    (1, 'already configured\ninstaller warning')
                    if cmd[0] == '/usr/sbin/ipa-client-samba' else self.run_command(cmd))
                self.verify.side_effect = RuntimeError('KDC temporarily unavailable')
                with patch.object(self.module, 'GPConfig', return_value=config), \
                        patch.object(self.module, 'validate_policy_name', return_value=True), \
                        patch.object(self.module, 'disable_gp') as disable:
                    with self.assertRaisesRegex(RuntimeError, 'KDC temporarily unavailable'):
                        self.module.act_update(policy, backend)
                disable.assert_not_called()
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(config.get_backend(), 'freeipa')
                self.assertEqual(config.get_local_policy_template(), 'custom')
                self.assertEqual([call.args[0] for call in self.command.call_args_list],
                                 [['/usr/sbin/ipa-client-samba', '--unattended']])

    def test_update_server_failure_preserves_sources_without_starting_setup(self):
        self.server.side_effect = RuntimeError('Group Policy Master not found')
        for policy, backend in ((None, None), ('replacement', 'freeipa')):
            with self.subTest(policy=policy, backend=backend), \
                    tempfile.TemporaryDirectory() as directory:
                config, path = self.make_config(directory)
                original = path.read_bytes()
                self.server.reset_mock()
                self.command.reset_mock()
                self.verify.reset_mock()
                with patch.object(self.module, 'GPConfig', return_value=config), \
                        patch.object(self.module, 'disable_gp') as disable:
                    with self.assertRaisesRegex(RuntimeError, 'Group Policy Master not found'):
                        self.module.act_update(policy, backend)
                self.server.assert_called_once_with()
                self.command.assert_not_called()
                self.verify.assert_not_called()
                disable.assert_not_called()
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(config.get_backend(), 'freeipa')
                self.assertEqual(config.get_local_policy_template(), 'custom')

    def test_update_checks_readiness_only_for_the_effective_freeipa_backend(self):
        def check_before_setup():
            self.command.assert_not_called()
            self.config.set_backend.assert_not_called()
            self.config.set_local_policy_template.assert_not_called()

        self.server.side_effect = check_before_setup
        for configured in ('freeipa', 'samba', 'local'):
            for requested in (None, 'freeipa', 'samba', 'local'):
                with self.subTest(configured=configured, requested=requested):
                    self.config.reset_mock()
                    self.config.get_backend.return_value = configured
                    self.server.reset_mock()
                    self.command.reset_mock()
                    self.verify.reset_mock()
                    self.module.act_update(None, requested)
                    expected = int((requested or configured) == 'freeipa')
                    self.assertEqual(self.server.call_count, expected)
                    self.assertEqual(self.verify.call_count, expected)
                    self.assertEqual(self.config.set_backend.call_count,
                                     int(requested is not None))
                    self.config.set_local_policy_template.assert_not_called()

    def test_update_command_failure_preserves_existing_configuration(self):
        failures = [
            ['/usr/sbin/control', 'system-policy', 'gpupdate'],
            ['/bin/systemctl', 'enable', 'gpupdate.service'],
            ['/bin/systemctl', '--global', 'enable', 'gpupdate-user.timer'],
        ]
        for failed in failures:
            with self.subTest(command=failed), tempfile.TemporaryDirectory() as directory:
                config, path = self.make_config(directory)
                original = path.read_bytes()
                self.command.side_effect = lambda cmd: (
                    (7, 'update command failed') if cmd == failed else self.run_command(cmd))
                with patch.object(self.module, 'GPConfig', return_value=config), \
                        patch.object(self.module, 'validate_policy_name', return_value=True), \
                        patch.object(self.module, 'disable_gp') as disable:
                    with self.assertRaisesRegex(RuntimeError, 'update command failed'):
                        self.module.act_update('replacement', 'samba')
                disable.assert_not_called()
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(config.get_backend(), 'freeipa')

    def test_update_failed_config_publication_restores_original_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            config, path = self.make_config(directory)
            original = path.read_bytes()
            set_backend = config.set_backend

            def fail_after_write(backend):
                set_backend(backend)
                raise OSError('configuration publication failed')

            with patch.object(self.module, 'GPConfig', return_value=config), \
                    patch.object(self.module, 'validate_policy_name', return_value=True), \
                    patch.object(config, 'set_backend', side_effect=fail_after_write), \
                    patch.object(self.module, 'disable_gp') as disable:
                with self.assertRaisesRegex(OSError, 'configuration publication failed'):
                    self.module.act_update('replacement', 'samba')
            disable.assert_not_called()
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(config.get_backend(), 'freeipa')
            self.assertEqual(config.get_local_policy_template(), 'custom')

    def test_update_restoration_failure_preserves_publication_error(self):
        with tempfile.TemporaryDirectory() as directory:
            config, _ = self.make_config(directory)
            set_backend, write_config = config.set_backend, config.write_config
            writes = []

            def fail_after_write(backend):
                set_backend(backend)
                raise OSError('configuration publication failed')

            def fail_restoration():
                writes.append(True)
                if len(writes) == 3:
                    raise OSError('restoration denied')
                write_config()

            with patch.object(self.module, 'GPConfig', return_value=config), \
                    patch.object(self.module, 'validate_policy_name', return_value=True), \
                    patch.object(config, 'set_backend', side_effect=fail_after_write), \
                    patch.object(config, 'write_config', side_effect=fail_restoration), \
                    patch.object(self.module, 'disable_gp') as disable:
                with self.assertRaisesRegex(RuntimeError,
                        'configuration publication failed.*restoration denied'):
                    self.module.act_update('replacement', 'samba')
            disable.assert_not_called()

    def test_already_configured_diagnostics_survive_cifs_failure(self):
        self.command.side_effect = lambda cmd: (
            (1, 'already configured\nimportant installer warning')
            if cmd[0] == '/usr/sbin/ipa-client-samba' else self.run_command(cmd))
        self.verify.side_effect = RuntimeError('CIFS check failed')
        with contextlib.redirect_stdout(io.StringIO()) as output, \
                patch.object(self.module, 'disable_gp'):
            with self.assertRaisesRegex(RuntimeError, 'CIFS check failed'):
                self.module.enable_gp(None, 'freeipa')
        self.assertIn('important installer warning', output.getvalue())


class SetupCliExitTests(unittest.TestCase):
    def test_process_exit_status(self):
        # Exercise the real __main__ block in a child; all system commands and
        # configuration writes are mocked inside that child.
        script = '''
import runpy
import subprocess
import sys
from unittest.mock import patch
from gpoa.test.test_setup_update import load_setup
load_setup()
action, failure = sys.argv[1:]
def command(args, **kwargs):
    fail = failure == 'yes' and (
        args[0] == '/usr/sbin/ipa-client-samba' or
        args == ['/bin/systemctl', 'disable', 'gpupdate.service'])
    output = 'injected failure' if fail else (
        'enabled\\n' if 'is-enabled' in args else 'sss\\n'
        if args == ['/usr/sbin/control', 'system-auth'] else '')
    return subprocess.CompletedProcess(args, 9 if fail else 0, output)
sys.argv = ['gpupdate-setup', action] + (
    ['--backend', 'freeipa'] if action in ('enable', 'update') else [])
with patch('util.config.GPConfig') as config, \\
     patch('util.paths.get_custom_policy_dir', return_value='/unused'), \\
     patch('util.util.get_default_policy_name', return_value='workstation'), \\
     patch('frontend.appliers.ini_file.Ini_file'), \\
     patch('gpoa_lib.util.ipa.ipaopts'), \\
     patch('os.path.isdir', return_value=True), \\
     patch('os.path.isfile', return_value=True), \\
     patch('subprocess.run', side_effect=command):
    config.return_value.get_backend.return_value = 'freeipa'
    runpy.run_path('gpoa/gpupdate-setup', run_name='__main__')
'''
        root = Path(__file__).resolve().parents[2]
        for action in ('enable', 'disable', 'update'):
            for failure in ('yes', 'no'):
                with self.subTest(action=action, failure=failure):
                    result = subprocess.run([sys.executable, '-B', '-c', script, action, failure],
                                            cwd=root, capture_output=True, text=True, timeout=20)
                    self.assertEqual(result.returncode, 1 if failure == 'yes' else 0,
                                     result.stdout + result.stderr)
                    if failure == 'yes':
                        self.assertIn('injected failure', result.stderr)


class FreeIPACifsVerificationTests(unittest.TestCase):
    def setUp(self):
        self.module = load_setup()
        self.opts = Mock()
        self.opts.get_machine_name.return_value = 'ws.ipa.alt'
        self.opts.get_realm.return_value = 'IPA.ALT'

    def test_server_probe_uses_host_ticket_and_cleans_cache(self):
        temporary_directory = tempfile.TemporaryDirectory
        with tempfile.TemporaryDirectory() as directory:
            user_cache = Path(directory, 'user-cache')
            user_cache.write_text('user ticket')
            calls = []

            def fake_run(command, **kwargs):
                calls.append((command, kwargs))
                cache = kwargs['env']['KRB5CCNAME'][5:]
                self.assertNotEqual(cache, str(user_cache))
                if command[0] == 'kinit':
                    Path(cache).write_text('host ticket')
                else:
                    self.assertEqual(command[2:],
                                     ['-m', 'gpoa.util.freeipa_probe'])
                return subprocess.CompletedProcess(command, 0, '')

            with patch.object(self.module.tempfile, 'TemporaryDirectory',
                              side_effect=lambda **kw: temporary_directory(dir=directory, **kw)), \
                    patch.object(self.module.os.path, 'isfile', return_value=True), \
                    patch.object(self.module, 'ipaopts', return_value=self.opts), \
                    patch.dict(os.environ, {'KRB5CCNAME': 'FILE:' + str(user_cache)}), \
                    patch.object(self.module.subprocess, 'run', side_effect=fake_run):
                self.module.verify_freeipa_server()
                self.assertEqual(os.environ['KRB5CCNAME'], 'FILE:' + str(user_cache))
            self.assertEqual(calls[0][0], ['kinit', '-k', '-t',
                                           '/etc/krb5.keytab', 'host/ws.ipa.alt@IPA.ALT'])
            self.assertEqual(len(calls), 2)
            self.assertEqual([call[1]['timeout'] for call in calls], [15, 15])
            self.assertEqual(list(Path(directory).iterdir()), [user_cache])
            self.assertEqual(user_cache.read_text(), 'user ticket')

    def test_server_probe_failure_and_timeout_clean_host_cache(self):
        temporary_directory = tempfile.TemporaryDirectory
        for fail_at in ('kinit', 'probe', 'timeout'):
            with self.subTest(fail_at=fail_at), tempfile.TemporaryDirectory() as directory:
                def fake_run(command, **kwargs):
                    cache = kwargs['env']['KRB5CCNAME'][5:]
                    Path(cache).write_text('host ticket')
                    if fail_at == 'kinit' and command[0] == 'kinit':
                        return subprocess.CompletedProcess(command, 1, 'KDC unavailable')
                    if command[0] != 'kinit' and fail_at == 'probe':
                        return subprocess.CompletedProcess(command, 1, 'GPO master missing')
                    if command[0] != 'kinit' and fail_at == 'timeout':
                        raise subprocess.TimeoutExpired(command, 15, output=b'no response')
                    return subprocess.CompletedProcess(command, 0, '')

                with patch.object(self.module.tempfile, 'TemporaryDirectory',
                                  side_effect=lambda **kw: temporary_directory(dir=directory, **kw)), \
                        patch.object(self.module.os.path, 'isfile', return_value=True), \
                        patch.object(self.module, 'ipaopts', return_value=self.opts), \
                        patch.object(self.module.subprocess, 'run', side_effect=fake_run):
                    with self.assertRaisesRegex(RuntimeError,
                                                'KDC unavailable|GPO master missing|no response'):
                        self.module.verify_freeipa_server()
                self.assertEqual(list(Path(directory).iterdir()), [])

    def test_kinit_isolated_cache_cleaned_on_success_and_failure(self):
        temporary_directory = tempfile.TemporaryDirectory
        for status in (0, 1):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                user_cache = Path(directory, 'user-cache')
                user_cache.write_text('user ticket')
                with patch.object(self.module.tempfile, 'TemporaryDirectory',
                                 side_effect=lambda **kw: temporary_directory(dir=directory, **kw)), \
                    patch.object(self.module.os.path, 'isfile', return_value=True), \
                    patch.object(self.module, 'ipaopts', return_value=self.opts), \
                    patch.dict(os.environ, {'KRB5CCNAME': 'FILE:' + str(user_cache)}):
                    calls = []
                    def fake_run(command, **kwargs):
                        calls.append((command, kwargs))
                        self.assertEqual(os.environ['KRB5CCNAME'], 'FILE:' + str(user_cache))
                        cache = kwargs['env']['KRB5CCNAME']
                        self.assertTrue(cache.startswith('FILE:' + directory))
                        self.assertNotEqual(cache[5:], str(user_cache))
                        Path(cache[5:]).write_text('machine ticket')
                        return subprocess.CompletedProcess(command, status, 'KDC unavailable' if status else '')
                    with patch.object(self.module.subprocess, 'run', side_effect=fake_run):
                        if status:
                            with self.assertRaisesRegex(RuntimeError, 'KDC unavailable'):
                                self.module.verify_freeipa_cifs()
                        else:
                            self.module.verify_freeipa_cifs()
                    self.assertEqual(calls[0][0], ['kinit', '-k', '-t',
                        '/etc/samba/samba.keytab', 'cifs/ws.ipa.alt@IPA.ALT'])
                    self.assertEqual(calls[0][1]['timeout'], 15)
                    self.assertEqual(list(Path(directory).iterdir()), [user_cache])
                    self.assertEqual(user_cache.read_text(), 'user ticket')
                    self.assertEqual(os.environ['KRB5CCNAME'], 'FILE:' + str(user_cache))

    def test_missing_keytab_and_kinit_timeout(self):
        with patch.object(self.module.os.path, 'isfile', return_value=False), \
                patch.object(self.module, 'ipaopts', return_value=self.opts):
            with self.assertRaisesRegex(RuntimeError, 'keytab is missing'):
                self.module.verify_freeipa_cifs()
        temporary_directory = tempfile.TemporaryDirectory
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(self.module.tempfile, 'TemporaryDirectory',
                             side_effect=lambda **kw: temporary_directory(dir=directory, **kw)), \
                patch.object(self.module.os.path, 'isfile', return_value=True), \
                patch.object(self.module, 'ipaopts', return_value=self.opts):
            def timeout(command, **kwargs):
                Path(kwargs['env']['KRB5CCNAME'][5:]).write_text('partial')
                raise subprocess.TimeoutExpired(command, 15, output=b'KDC timed out')
            with patch.object(self.module.subprocess, 'run', side_effect=timeout):
                with self.assertRaisesRegex(RuntimeError, 'timed out.*KDC timed out'):
                    self.module.verify_freeipa_cifs()
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == '__main__':
    unittest.main()
