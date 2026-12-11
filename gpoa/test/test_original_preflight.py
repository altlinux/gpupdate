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

"""Capture failure prevents construction/writes but not independent handlers."""

from contextlib import redirect_stderr
import io
import logging
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from frontend.frontend_manager import ApplicationPreflightError, frontend_manager
from gpoa_lib.applier_result import ApplierResult, ItemStatus
from gpoa_lib.util.secure_paths_config import CONFIG_PATH, SecurePathPolicy, SecurePathsError


class OriginalPreflightTests(TestCase):
    def test_machine_kde_failure_fails_the_pass_after_independent_handlers(self):
        for result in (ApplierResult.failed('kde', 'private-backend-value'),
                       ApplierResult('kde', 'partial', items=[
                           ItemStatus('kde:key:fixture', 'set', 'failed', 'private-backend-value')])):
            with self.subTest(status=result.status):
                kde, independent = Mock(), Mock()
                kde.apply.return_value = result
                independent.apply.return_value = ApplierResult.applied('independent')
                manager = frontend_manager.__new__(frontend_manager)
                manager.is_machine, manager.username = True, 'fixture'
                manager.results, manager.resource_results, manager.blocked_appliers = [], [], {}
                manager._registry_view = Mock()
                manager.machine_appliers = {'kde': kde, 'independent': independent}
                with patch('frontend.frontend_manager.plugin_manager',
                           return_value=Mock(packages_ready=True, results=[])), \
                        patch('frontend.frontend_manager.is_root', return_value=True):
                    with self.assertRaisesRegex(ApplicationPreflightError, 'KDE') as failure:
                        manager.apply_parameters()
                independent.apply.assert_called_once_with()
                self.assertNotIn('private-backend-value', str(failure.exception))
                self.assertIn(result, manager.resource_results)

    def test_secure_path_failure_logs_skipped_handlers_in_every_context(self):
        for machine, root in ((True, True), (False, True), (False, False)):
            for error in (SecurePathsError('private-config-content'),
                          PermissionError('private-config-path'),
                          OSError('private-source-detail')):
                with self.subTest(machine=machine, root=root, error=type(error).__name__):
                    handlers = {name: Mock(secure_config_family=family) for name, family in (
                        ('files', 'Files'), ('ini', 'Inifiles'), ('folders', 'Folders'))}
                    independent = Mock()
                    independent.apply.return_value = ApplierResult.applied('independent')
                    independent.admin_context_apply.return_value = None
                    independent.user_context_apply.return_value = ApplierResult.applied('independent_user')
                    independent.state_manager.applied_markers = []
                    manager = frontend_manager.__new__(frontend_manager)
                    manager.is_machine, manager.username = machine, 'fixture'
                    manager.results, manager.blocked_appliers = [], {}
                    manager.secure_path_policy = SecurePathPolicy()
                    original_policy = manager.secure_path_policy
                    manager.machine_appliers = manager.user_appliers = {
                        **handlers, 'independent': independent}
                    with patch('frontend.frontend_manager.prepare_secure_paths', side_effect=error), \
                            patch('frontend.frontend_manager.plugin_manager',
                                  return_value=Mock(packages_ready=True, results=[])), \
                            patch('frontend.frontend_manager.is_root', return_value=root), \
                            patch('frontend.frontend_manager.with_privileges',
                                  side_effect=lambda user, callback: callback()), \
                            self.assertLogs(level='ERROR') as captured:
                        with self.assertRaises(ApplicationPreflightError) as failure:
                            manager.apply_parameters()
                    self.assertEqual(len(captured.records), 1)
                    record = captured.records[0]
                    message = record.getMessage()
                    self.assertIn('core[E0000098]', message)
                    for family in ('Files', 'INI', 'Folders'):
                        self.assertIn(family, message)
                    self.assertEqual(record.msg.kwargs, {
                        'path': CONFIG_PATH,
                        'context': 'computer' if machine else 'user',
                        'error_type': type(error).__name__,
                    })
                    self.assertNotIn('private-', message)
                    self.assertNotIn('private-', str(failure.exception))
                    self.assertIs(manager.secure_path_policy, original_policy)
                    for name, handler in handlers.items():
                        handler.apply.assert_not_called()
                        handler.admin_context_apply.assert_not_called()
                        handler.user_context_apply.assert_not_called()
                        results = [result for result in manager.results if result.name == name]
                        self.assertTrue(results)
                        for result in results:
                            self.assertEqual(result.status, 'failed')
                            self.assertIs(result.metadata['blocked'], True)
                            self.assertIn(CONFIG_PATH, result.metadata['policy_diagnostic'])
                    method = 'apply' if machine else 'user_context_apply'
                    getattr(independent, method).assert_called_once_with()

    def test_secure_path_validation_logs_only_rejected_configurations(self):
        valid = '[file:/etc/fixture/token]\nprofile=private\nowner=root\ngroup=root\n'
        for text, rejected in ((None, False), (valid, False),
                               ('[private-config-content\n', True),
                               (valid.replace('profile=private', 'profile=private-unknown-profile'), True),
                               (valid.replace('/etc/fixture/token', '/etc/cron.daily/fixture'), True)):
            with self.subTest(text=text, rejected=rejected):
                files = Mock(secure_config_family='Files', enabled=True, files=[])
                files.state_manager.find_removed.return_value = []
                files.apply.return_value = ApplierResult.applied('files')
                manager = frontend_manager.__new__(frontend_manager)
                manager.is_machine, manager.username = True, 'fixture'
                manager.results, manager.blocked_appliers = [], {}
                manager.machine_appliers = {'files': files}
                with patch('gpoa_lib.frontend.secure_paths_preflight.read_secure_paths_text', return_value=text), \
                        patch('frontend.frontend_manager.plugin_manager',
                              return_value=Mock(packages_ready=True, results=[])), \
                        patch('frontend.frontend_manager.is_root', return_value=True), \
                        patch('frontend.frontend_manager.log') as log:
                    if rejected:
                        with self.assertRaises(ApplicationPreflightError):
                            manager.apply_parameters()
                    else:
                        manager.apply_parameters()
                errors = [call for call in log.call_args_list if call.args[0] == 'E98']
                self.assertEqual(len(errors), 1 if rejected else 0)
                if rejected:
                    files.apply.assert_not_called()
                    self.assertEqual(errors[0].args[1]['error_type'], 'SecurePathsError')
                    self.assertNotIn('private-', str(log.call_args_list))
                else:
                    files.apply.assert_called_once_with()
                    self.assertEqual(len(manager.secure_path_policy.rules), 0 if text is None else 1)

    def test_shortcut_dependency_preparation_failure_does_not_cancel_user_handlers(self):
        cases = ((None, {}), (False, {}),
                 (True, {'Software/BaseALT/Policies/Preferences/Machine': {'Shortcuts': 'corrupt'}}))
        for complete, machine in cases:
            with self.subTest(complete=complete):
                storage = Mock()
                storage._contextual = True
                storage.handler_required.side_effect = lambda name: name in ('shortcuts', 'gsettings')
                storage.machine_policy_context.return_value = ('domain' if complete else 'local', complete)
                if complete is None:
                    storage.machine_policy_context.side_effect = ValueError('private missing-publication detail')
                storage.get_policy_data.return_value = machine
                storage.get_key_value.return_value = 1
                independent = Mock()
                independent.admin_context_apply.return_value = None
                independent.user_context_apply.return_value = ApplierResult.applied('gsettings_user')
                independent.state_manager.applied_markers = []
                with patch('frontend.frontend_manager.determine_username', return_value='fixture'), \
                        patch('frontend.frontend_manager.fs_file_cache'), \
                        patch('gpoa_lib.storage.dconf_registry.Dconf_registry.get_storage', return_value={}), \
                        patch('frontend.frontend_manager.gsettings_applier_user', return_value=independent) as factory, \
                        patch('frontend.frontend_manager.plugin_manager',
                              return_value=Mock(packages_ready=True, results=[])), \
                        patch('frontend.frontend_manager.is_root', return_value=True), \
                        patch('frontend.frontend_manager.with_privileges', side_effect=lambda user, callback: callback()):
                    manager = frontend_manager('fixture', False, registry_view=storage)
                    factory.assert_called_once()
                    with self.assertRaisesRegex(ApplicationPreflightError, 'shortcuts') as failure:
                        manager.apply_parameters()
                    self.assertNotIn('private', str(failure.exception))
                    independent.user_context_apply.assert_called_once_with()
                    self.assertIn('gsettings_user', [result.name for result in manager.results])
                    self.assertTrue(any(result.name == 'shortcuts' and result.status == 'failed'
                                        for result in manager.results))

    def test_scoped_exception_logs_do_not_publish_arbitrary_backend_text(self):
        failed, independent = Mock(), Mock()
        failed.apply.side_effect = OSError('private-backend-value')
        independent.apply.return_value = ApplierResult.applied('independent')
        manager = frontend_manager.__new__(frontend_manager)
        manager.is_machine, manager.username = True, 'fixture'
        manager._registry_view = Mock()
        manager.results, manager.blocked_appliers = [], {}
        manager.machine_appliers = {'polkit': failed, 'independent': independent}
        stream = io.StringIO()
        with patch.object(logging.getLogger(), 'handlers', [logging.StreamHandler(stream)]), \
                patch('frontend.frontend_manager.plugin_manager',
                      return_value=Mock(packages_ready=True, results=[])), \
                patch('frontend.frontend_manager.is_root', return_value=True):
            with self.assertRaises(ApplicationPreflightError):
                manager.apply_parameters()
        self.assertNotIn('private-backend-value', stream.getvalue())
        independent.apply.assert_called_once_with()

    def test_scoped_handler_failures_are_reported_after_independent_work(self):
        for name in ('control', 'firefox', 'thunderbird', 'chromium', 'yandex_browser', 'polkit'):
            for raises in (False, True):
                with self.subTest(name=name, raises=raises):
                    failed, independent = Mock(), Mock()
                    failed.apply.return_value = ApplierResult(name, 'partial',
                        [ItemStatus('fixture', 'set', 'failed', 'private-backend-value')])
                    if raises:
                        failed.apply.side_effect = OSError('private-backend-value')
                    independent.apply.return_value = ApplierResult.applied('independent')
                    manager = frontend_manager.__new__(frontend_manager)
                    manager.is_machine, manager.username = True, 'fixture'
                    manager._registry_view = Mock()
                    manager.results, manager.blocked_appliers = [], {}
                    manager.machine_appliers = {name: failed, 'independent': independent}
                    with patch('frontend.frontend_manager.plugin_manager',
                               return_value=Mock(packages_ready=True, results=[])), \
                            patch('frontend.frontend_manager.is_root', return_value=True):
                        with self.assertRaisesRegex(ApplicationPreflightError, name) as failure:
                            manager.apply_parameters()
                    self.assertNotIn('private-backend-value', str(failure.exception))
                    independent.apply.assert_called_once_with()

    def test_early_phase_finishes_before_machine_or_user_packages(self):
        for machine in (True, False):
            with self.subTest(machine=machine):
                events = []
                early = SimpleNamespace(packages_ready=False, results=[])

                def complete_early():
                    events.append('early')
                    early.packages_ready = True

                early.run = Mock(side_effect=complete_early)
                packages = Mock()
                method = 'apply' if machine else 'admin_context_apply'
                getattr(packages, method).side_effect = lambda: (
                    events.append('packages') or ApplierResult.applied('package'))
                manager = frontend_manager.__new__(frontend_manager)
                manager.is_machine, manager.username = machine, 'fixture'
                manager.results, manager.blocked_appliers = [], {}
                manager.machine_appliers = manager.user_appliers = {'package': packages}
                with patch('frontend.frontend_manager.plugin_manager', return_value=early) as factory, \
                        patch('frontend.frontend_manager.is_root', return_value=True), \
                        patch('frontend.frontend_manager.with_privileges',
                              side_effect=lambda user, callback: callback()):
                    manager.apply_parameters()
                self.assertEqual(events, ['early', 'packages'])
                factory.assert_called_once_with(machine, 'fixture', phase='before_packages',
                                                plugins_disabled=False)

    def test_optional_rejection_warns_without_blocking_packages(self):
        packages = Mock()
        packages.apply.return_value = ApplierResult.applied('package')
        partial = ApplierResult('CertificatesApplier', 'partial',
                                metadata={'policy_diagnostic': 'CA row 1: invalid name'})
        early = Mock(packages_ready=True, results=[partial])
        manager = frontend_manager.__new__(frontend_manager)
        manager.is_machine, manager.username = True, 'fixture'
        manager.results, manager.blocked_appliers = [], {}
        manager.machine_appliers = {'package': packages}
        output = io.StringIO()
        with patch('frontend.frontend_manager.plugin_manager', return_value=early), \
                patch('frontend.frontend_manager.is_root', return_value=True), \
                self.assertLogs(level='WARNING') as captured, redirect_stderr(output):
            manager.apply_parameters()
        self.assertEqual(output.getvalue(), '')
        self.assertEqual(len(captured.records), 1)
        self.assertIn('core[W0000061]', captured.records[0].getMessage())
        self.assertEqual(captured.records[0].msg.kwargs,
                         {'reason': 'CertificatesApplier: CA row 1: invalid name'})
        packages.apply.assert_called_once_with()

    def test_early_rejection_shows_only_explicitly_safe_diagnostics(self):
        independent, packages = Mock(), Mock()
        independent.apply.return_value = ApplierResult.applied('independent')
        failure = ApplierResult.failed('CertificatesApplier', 'private-forensic-detail')
        failure.metadata['policy_diagnostic'] = 'CA row 1: invalid fingerprint name'
        unknown = ApplierResult.failed('OtherPlugin', 'another-private-detail')
        def initialize(manager):
            manager.machine_appliers = {'independent': independent, 'package': packages}
        early = Mock(packages_ready=False, results=[failure, unknown])
        with patch('frontend.frontend_manager.determine_username', return_value='fixture'), \
                patch('frontend.frontend_manager.fs_file_cache'), \
                patch.object(frontend_manager, '_init_machine_appliers', initialize), \
                patch('frontend.frontend_manager.is_root', return_value=True), \
                patch('frontend.frontend_manager.plugin_manager', return_value=early):
            manager = frontend_manager(None, True, registry_view=Mock())
            with self.assertRaisesRegex(ApplicationPreflightError, 'Packages blocked') as failure:
                manager.apply_parameters()
        message = str(failure.exception)
        self.assertIn('CertificatesApplier: CA row 1: invalid fingerprint name', message)
        self.assertNotIn('private', message)
        independent.apply.assert_called_once_with()
        packages.apply.assert_not_called()

    def test_package_failure_is_reported_after_independent_appliers(self):
        for machine in (True, False):
            with self.subTest(machine=machine):
                packages, independent = Mock(), Mock()
                method = 'apply' if machine else 'admin_context_apply'
                name = 'package' if machine else 'package_user'
                getattr(packages, method).return_value = ApplierResult.failed(name, 'helper failed')
                getattr(independent, method).return_value = ApplierResult.applied('independent')
                manager = frontend_manager.__new__(frontend_manager)
                manager.is_machine, manager.username = machine, 'fixture'
                manager.results, manager.blocked_appliers = [], {}
                manager.machine_appliers = manager.user_appliers = {
                    'package': packages, 'independent': independent}
                early = Mock(packages_ready=True, results=[])
                with patch('frontend.frontend_manager.plugin_manager', return_value=early), \
                        patch('frontend.frontend_manager.is_root', return_value=True), \
                        patch('frontend.frontend_manager.with_privileges', return_value=[]):
                    with self.assertRaisesRegex(ApplicationPreflightError, 'Packages failed'):
                        manager.apply_parameters()
                getattr(independent, method).assert_called_once_with()

    def test_changed_machine_snapshot_blocks_packages_but_not_independent_work(self):
        packages, independent = Mock(), Mock()
        independent.apply.return_value = ApplierResult.applied('independent')
        manager = frontend_manager.__new__(frontend_manager)
        manager.is_machine, manager.username = True, 'fixture'
        manager.results, manager.blocked_appliers = [], {}
        manager._registry_view = Mock()
        manager._registry_view.validate_snapshot.side_effect = ValueError('snapshot changed')
        manager.machine_appliers = {'package': packages, 'independent': independent}
        with patch('frontend.frontend_manager.plugin_manager',
                   return_value=Mock(packages_ready=True, results=[])), \
                patch('frontend.frontend_manager.is_root', return_value=True):
            with self.assertRaisesRegex(ApplicationPreflightError, 'Packages failed'):
                manager.apply_parameters()
        packages.apply.assert_not_called()
        independent.apply.assert_called_once_with()

    def test_stale_machine_prerequisite_does_not_cancel_user_context(self):
        packages, independent = Mock(), Mock()
        independent.admin_context_apply.return_value = None
        independent.user_context_apply.return_value = ApplierResult.applied('gsettings_user')
        independent.state_manager.applied_markers = []
        manager = frontend_manager.__new__(frontend_manager)
        manager.is_machine, manager.username = False, 'fixture'
        manager.results, manager.resource_results, manager.blocked_appliers = [], [], {}
        manager._registry_view = Mock()
        manager._registry_view.validate_snapshot.side_effect = ValueError('snapshot changed')
        manager.user_appliers = {'package': packages, 'gsettings': independent}
        def child(username, callback):
            return callback()
        with patch('frontend.frontend_manager.plugin_manager',
                   return_value=Mock(packages_ready=True, results=[])), \
                patch('frontend.frontend_manager.is_root', return_value=True), \
                patch('frontend.frontend_manager.with_privileges', side_effect=child):
            with self.assertRaisesRegex(ApplicationPreflightError, 'Packages failed'):
                manager.apply_parameters()
        packages.admin_context_apply.assert_not_called()
        independent.user_context_apply.assert_called_once_with()
        self.assertIn('gsettings_user', [result.name for result in manager.results])
        self.assertNotIn('user_context', [result.name for result in manager.results])

    def test_machine_gsettings_failure_is_reported_after_independent_appliers(self):
        gsettings, independent = Mock(), Mock()
        gsettings.apply.return_value = ApplierResult.failed('gsettings', 'compilation failed')
        independent.apply.return_value = ApplierResult.applied('independent')
        manager = frontend_manager.__new__(frontend_manager)
        manager.is_machine, manager.username = True, 'fixture'
        manager.results, manager.blocked_appliers = [], {}
        manager.machine_appliers = {'gsettings': gsettings, 'independent': independent}
        early = Mock(packages_ready=True, results=[])
        with patch('frontend.frontend_manager.plugin_manager', return_value=early), \
                patch('frontend.frontend_manager.is_root', return_value=True):
            with self.assertRaisesRegex(ApplicationPreflightError, 'Machine GSettings failed'):
                manager.apply_parameters()
        independent.apply.assert_called_once_with()

    def test_machine_gsettings_reports_only_its_safe_stage_diagnostic(self):
        gsettings, independent = Mock(), Mock()
        result = ApplierResult.failed('gsettings', 'private-backend-detail')
        result.metadata['policy_diagnostic'] = (
            'Machine GSettings schema compilation failed; live files were not changed')
        gsettings.apply.return_value = result
        independent.apply.return_value = ApplierResult.applied('independent')
        manager = frontend_manager.__new__(frontend_manager)
        manager.is_machine, manager.username = True, 'fixture'
        manager.results, manager.blocked_appliers = [], {}
        manager.machine_appliers = {'gsettings': gsettings, 'independent': independent}
        early = Mock(packages_ready=True, results=[])
        with patch('frontend.frontend_manager.plugin_manager', return_value=early), \
                patch('frontend.frontend_manager.is_root', return_value=True):
            with self.assertRaisesRegex(ApplicationPreflightError, 'schema compilation failed') as failure:
                manager.apply_parameters()
        self.assertNotIn('private-backend-detail', str(failure.exception))
        independent.apply.assert_called_once_with()

    def test_machine_gsettings_skip_does_not_fail_the_policy_pass(self):
        gsettings, independent = Mock(), Mock()
        gsettings.apply.return_value = ApplierResult.skipped('gsettings', 'Schema is not installed')
        independent.apply.return_value = ApplierResult.applied('independent')
        manager = frontend_manager.__new__(frontend_manager)
        manager.is_machine, manager.username = True, 'fixture'
        manager.results, manager.blocked_appliers = [], {}
        manager.machine_appliers = {'gsettings': gsettings, 'independent': independent}
        early = Mock(packages_ready=True, results=[])
        with patch('frontend.frontend_manager.plugin_manager', return_value=early), \
                patch('frontend.frontend_manager.is_root', return_value=True):
            manager.apply_parameters()
        independent.apply.assert_called_once_with()

    def test_failed_capture_does_not_construct_handler_and_independent_handler_runs(self):
        independent = Mock()
        independent.apply.return_value = ApplierResult.applied('independent')
        factory = Mock(side_effect=AssertionError('blocked handler constructed'))
        def initialize(manager):
            manager.machine_appliers = {
                'control': manager._construct('control', factory, manager.storage),
                'independent': independent}
        early = Mock(packages_ready=True, results=[])
        with patch('frontend.frontend_manager.determine_username', return_value='fixture'), \
                patch('frontend.frontend_manager.fs_file_cache'), \
                patch.object(frontend_manager, '_init_machine_appliers', initialize), \
                patch('frontend.frontend_manager.is_root', return_value=True), \
                patch('frontend.frontend_manager.plugin_manager', return_value=early):
            manager = frontend_manager(None, True, registry_view=Mock(),
                                       blocked_appliers={'control': 'capture failed'})
            with self.assertRaisesRegex(RuntimeError, 'Original-state capture failed'):
                manager.apply_parameters()
        factory.assert_not_called()
        independent.apply.assert_called_once_with()
        self.assertEqual([r.status for r in manager.results], ['failed', 'applied'])

    def test_blocked_gsettings_reports_the_safe_reason_without_faking_failed_items(self):
        independent = Mock()
        independent.apply.return_value = ApplierResult.applied('independent')
        reason = ('Original-state capture failed: OriginalStateError: '
                  'Cannot extend a database without its INI sources')
        factory = Mock(side_effect=AssertionError('blocked GSettings was constructed'))

        def initialize(manager):
            manager.machine_appliers = {
                'gsettings': manager._construct('gsettings', factory, manager.storage),
                'independent': independent}

        early = Mock(packages_ready=True, results=[])
        with patch('frontend.frontend_manager.determine_username', return_value='fixture'), \
                patch('frontend.frontend_manager.fs_file_cache'), \
                patch.object(frontend_manager, '_init_machine_appliers', initialize), \
                patch('frontend.frontend_manager.is_root', return_value=True), \
                patch('frontend.frontend_manager.plugin_manager', return_value=early), \
                patch('frontend.frontend_manager.log') as log:
            manager = frontend_manager(None, True, registry_view=Mock(),
                                       blocked_appliers={'gsettings': reason})
            with self.assertRaises(ApplicationPreflightError) as failure:
                manager.apply_parameters()
        factory.assert_not_called()
        independent.apply.assert_called_once_with()
        self.assertIn(reason, str(failure.exception))
        summary = next(call.args[1] for call in log.call_args_list
                       if call.args[0] == 'I37' and call.args[1]['name'] == 'gsettings')
        self.assertEqual(summary['status'], 'failed')
        self.assertEqual(summary['failed'], 0)
        self.assertIs(summary['blocked'], True)
        self.assertEqual(summary['reason'], reason)

    def test_result_log_excludes_arbitrary_errors_and_bounds_explicit_safe_reasons(self):
        manager = frontend_manager.__new__(frontend_manager)
        manager.results = []
        result = ApplierResult.failed('gsettings', 'private-backend-detail')
        with patch('frontend.frontend_manager.log') as log:
            manager._collect_result('gsettings', result)
        summary = log.call_args.args[1]
        self.assertNotIn('reason', summary)
        self.assertNotIn('private-backend-detail', str(summary))
        result.metadata['policy_diagnostic'] = 'Safe\nreason\x1b' + 'x' * 500
        with patch('frontend.frontend_manager.log') as log:
            manager._collect_result('gsettings', result)
        summary = log.call_args.args[1]
        self.assertEqual(summary['reason'], 'Safe reason ' + 'x' * (320 - 12))
        self.assertNotIn('private-backend-detail', str(summary))

    def test_early_infrastructure_failure_blocks_only_packages(self):
        independent, packages = Mock(), Mock()
        independent.apply.return_value = ApplierResult.applied('independent')
        def initialize(manager):
            manager.machine_appliers = {'independent': independent, 'package': packages}
        with patch('frontend.frontend_manager.determine_username', return_value='fixture'), \
                patch('frontend.frontend_manager.fs_file_cache'), \
                patch.object(frontend_manager, '_init_machine_appliers', initialize), \
                patch('frontend.frontend_manager.is_root', return_value=True), \
                patch('frontend.frontend_manager.plugin_manager', side_effect=OSError('early infrastructure')):
            manager = frontend_manager(None, True, registry_view=Mock())
            with self.assertRaisesRegex(RuntimeError, 'Packages blocked'):
                manager.apply_parameters()
        independent.apply.assert_called_once_with()
        packages.apply.assert_not_called()
