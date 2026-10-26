"""Compliance hooks are optional and never dispatch application."""

import unittest
from unittest.mock import patch

from gpoa_lib.applier_result import ApplierResult
from gpoa_lib.plugin.plugin_base import FrontendPlugin
from gpoa_lib.plugin_status import PluginStatusItem, PluginStatusResult


class RunOnly(FrontendPlugin):
    def run(self):
        self.applied = True
        return ApplierResult.applied('legacy')


class PluginStatusHookTests(unittest.TestCase):
    def test_run_only_plugin_keeps_application_and_defaults_to_unsupported_status(self):
        obj = RunOnly()
        report = obj.status()
        self.assertEqual(report.status, 'not_implemented')
        self.assertTrue(report.detail)
        self.assertFalse(report)
        self.assertFalse(hasattr(obj, 'applied'))
        self.assertEqual(obj.apply().status, 'applied')
        self.assertTrue(obj.applied)

    def test_valid_hook_reports_are_detached_and_revalidated(self):
        result = PluginStatusResult('example', 'compliant', [
            PluginStatusItem('Software/Example/Flag', 'compliant', data={'observed': [True]})])
        obj = RunOnly()
        with patch.object(obj, '_status', return_value=result):
            report = obj.status()
            self.assertTrue(report.is_compliant)
            report.items[0].data['observed'].append(False)
            self.assertEqual(result.items[0].data['observed'], [True])
            result.metadata['bad'] = object()
            self.assertEqual(obj.status().status, 'error')

    def test_user_cancellation_is_not_a_verdict(self):
        with patch.object(RunOnly, '_status', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                RunOnly().status()

    def test_hook_failures_and_wrong_results_are_safe_errors(self):
        obj = RunOnly()
        for value in (None, True, False, ApplierResult.applied('legacy')):
            with self.subTest(value=type(value).__name__), patch.object(obj, '_status', return_value=value):
                report = obj.status()
                self.assertEqual(report.status, 'error')
                self.assertTrue(report.detail)
        for error in (RuntimeError('secret-token'), SystemExit('secret-token')):
            with self.subTest(error=type(error).__name__), patch.object(obj, '_status', side_effect=error):
                report = obj.status()
                self.assertEqual(report.status, 'error')
                self.assertNotIn('secret-token', report.detail)
        self.assertFalse(hasattr(obj, 'applied'))
