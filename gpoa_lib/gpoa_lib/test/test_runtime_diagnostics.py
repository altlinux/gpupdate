# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

"""Failure reporting must not run OS operations or disclose policy payloads."""

import signal
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.frontend.gsettings_applier import gsettings_applier_user
from gpoa_lib.util import machine_run, roles, signals


class RuntimeDiagnosticsTests(unittest.TestCase):
    def test_role_errors_are_registered_without_changing_skip_behavior(self):
        directory = Mock()
        directory.iterdir.side_effect = FileNotFoundError('missing directory')
        with self.assertLogs(level='WARNING') as captured:
            self.assertEqual(roles.get_roles(directory), [])
        self.assertIn('core[W0000062]', captured.records[0].getMessage())
        with patch.object(roles.subprocess, 'check_call', side_effect=OSError('private-command-detail')), \
                self.assertLogs(level='ERROR') as captured:
            self.assertIsNone(roles.create_role('fixture', ['private-privilege']))
        message = captured.records[0].getMessage()
        self.assertIn('core[E0000088]', message)
        self.assertNotIn('private', message)

    def test_windows_mapping_failure_is_coded_without_logging_values(self):
        instance = gsettings_applier_user.__new__(gsettings_applier_user)
        instance._gsettings_applier_user__windows_settings = {
            'fixture': SimpleNamespace(gsettings_schema='org.example', gsettings_key='key')}
        instance.storage = Mock()
        instance.storage.get_hkcu_entry.return_value = SimpleNamespace(data='private-policy-value')
        instance.gsettings = Mock()
        instance.gsettings.append.side_effect = ValueError('private-exception-detail')
        with self.assertLogs(level='ERROR') as captured:
            self.assertIsNone(instance.windows_mapping_append())
        self.assertEqual(len(captured.records), 1)
        self.assertIn('core[E0000086]', captured.records[0].getMessage())
        self.assertNotIn('private', captured.records[0].getMessage())
        self.assertEqual(captured.records[0].msg.kwargs,
                         {'schema': 'org.example', 'key': 'key', 'error_type': 'ValueError'})

    def test_machine_runner_permission_failure_never_initializes_credentials(self):
        with patch.object(machine_run.os, 'geteuid', return_value=1001), \
                patch.object(machine_run, 'GPConfig') as config, \
                patch.object(machine_run, 'run') as command, self.assertLogs(level='ERROR') as captured:
            self.assertEqual(machine_run.main(['--', 'fixture-command']), 1)
        self.assertIn('core[E0000093]', captured.records[0].getMessage())
        config.assert_not_called()
        command.assert_not_called()

    def test_machine_runner_reports_configuration_and_command_failures(self):
        for config_error in (True, False):
            with self.subTest(config_error=config_error), \
                    patch.object(machine_run.os, 'geteuid', return_value=0), \
                    patch.object(machine_run, 'GPConfig') as config, \
                    patch.object(machine_run, 'run', side_effect=OSError('fixture failure')) as command, \
                    self.assertLogs(level='ERROR') as captured:
                if config_error:
                    config.side_effect = ValueError('fixture failure')
                self.assertEqual(machine_run.main(['--', 'fixture-command']), 1)
            self.assertIn('core[E0000094]', captured.records[0].getMessage())
            self.assertEqual(command.call_count, int(not config_error))

    def test_signal_message_keeps_owned_cache_cleanup_and_exit_status(self):
        with patch.object(signals, 'destroy_owned_machine_caches') as cleanup, \
                patch.object(signals.signal, 'signal') as ignore, \
                patch.object(signals.os, '_exit', side_effect=SystemExit) as exit_process, \
                self.assertLogs(level='INFO') as captured, self.assertRaises(SystemExit):
            signals.signal_handler(signal.SIGINT, None)
        self.assertIn('core[I0000049]', captured.records[0].getMessage())
        ignore.assert_called_once_with(signal.SIGINT, signal.SIG_IGN)
        cleanup.assert_called_once_with()
        exit_process.assert_called_once_with(130)
