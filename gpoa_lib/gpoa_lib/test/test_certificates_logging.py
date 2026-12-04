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

"""Application logs expose CA outcomes, never certificate or exception payloads."""
import gettext
import logging
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gpoa_lib.frontend_plugins.certificates_applier import (
    create_machine_applier, create_status_checker,
)
from gpoa_lib.frontend_plugins.certificates.trust import BRANCH
from gpoa_lib.test import test_certificates as fixtures


class CertificatesLoggingTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.CertificatesTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        language = patch('locale.getlocale', return_value=('en_US', 'UTF-8'))
        language.start()
        self.addCleanup(language.stop)

    def apply(self, data):
        return create_machine_applier(data, anchors=self.fixture.store,
                                      state_store=self.fixture.state).apply()

    def test_changed_unchanged_and_removed_trust_have_distinct_info_outcomes(self):
        data = {BRANCH: dict([fixtures.certificate('Private CA subject')])}
        for selected, expected, count in (
                (data, 'CertificatesApplier[I00002]', 1),
                (data, 'CertificatesApplier[I00003]', 1),
                ({BRANCH: {}}, 'CertificatesApplier[I00002]', 0)):
            with self.subTest(expected=expected, count=count):
                with self.assertLogs(level='INFO') as captured:
                    result = self.apply(selected)
                self.assertEqual(result.status, 'applied', result.to_dict())
                text = '\n'.join(captured.output)
                self.assertIn('CertificatesApplier[I00001]', text)
                self.assertIn(expected, text)
                self.assertIn("'desired_count': " + str(count), text)
                self.assertNotIn('Private CA subject', text)
                self.assertNotIn(next(iter(data[BRANCH].values())), text)
                self.assertTrue(all(record.levelno == logging.INFO for record in captured.records))

    def test_missing_policy_has_an_explicit_skip_message(self):
        with self.assertLogs(level='INFO') as captured:
            result = self.apply({})
        self.assertEqual(result.status, 'skipped')
        text = '\n'.join(captured.output)
        self.assertIn('CertificatesApplier[I00004]', text)
        self.assertNotIn('CertificatesApplier[I00002]', text)
        self.assertFalse(self.fixture.state.path.exists())

    def test_partial_policy_warns_without_echoing_invalid_rows_or_certificates(self):
        first = fixtures.certificate('Private certificate subject')
        data = {BRANCH: dict([first, ('private-row-name', 'private-row-value')])}
        with self.assertLogs(level='INFO') as captured:
            result = self.apply(data)
        self.assertEqual(result.status, 'partial', result.to_dict())
        warning, = [record for record in captured.records if record.levelno == logging.WARNING]
        text = warning.getMessage()
        self.assertIn('CertificatesApplier[W00010]', text)
        self.assertIn("'skipped_count': 1", text)
        self.assertIn("'changed': True", text)
        self.assertIn('TrustedCA: CA row 2', text)
        for private in (first[0], first[1], 'Private certificate subject',
                        'private-row-name', 'private-row-value'):
            self.assertNotIn(private, '\n'.join(captured.output))

    def test_validation_and_update_failures_have_different_error_events(self):
        with self.assertLogs(level='INFO') as captured:
            result = self.apply({BRANCH + '/Unexpected': {'private-name': 'private-value'}})
        self.assertEqual(result.status, 'failed')
        text = '\n'.join(captured.output)
        self.assertIn('CertificatesApplier[E00020]', text)
        self.assertNotIn('private-name', text)
        self.assertNotIn('private-value', text)

        data = {BRANCH: dict([fixtures.certificate('Private CA')])}
        with patch.object(self.fixture.state, 'records',
                          side_effect=RuntimeError('private-exception-text')), \
                self.assertLogs(level='INFO') as captured:
            result = self.apply(data)
        self.assertEqual(result.status, 'failed')
        text = '\n'.join(captured.output)
        self.assertIn('CertificatesApplier[E00021]', text)
        self.assertIn("'error_type': 'RuntimeError'", text)
        self.assertNotIn('private-exception-text', text)
        self.assertNotIn(next(iter(data[BRANCH].values())), text)

    def test_extraction_failure_is_not_logged_as_a_successful_update(self):
        first = fixtures.certificate('Original CA')
        self.assertEqual(self.apply({BRANCH: dict([first])}).status, 'applied')
        before = self.fixture.bundle.read_bytes(), self.fixture.state.path.read_bytes()
        self.fixture.fail_extract = True
        with self.assertLogs(level='INFO') as captured:
            result = self.apply({BRANCH: dict([fixtures.certificate('New CA')])})
        self.assertEqual(result.status, 'failed', result.to_dict())
        text = '\n'.join(captured.output)
        self.assertIn('CertificatesApplier[E00021]', text)
        self.assertNotIn('CertificatesApplier[I00002]', text)
        self.assertEqual(before, (self.fixture.bundle.read_bytes(), self.fixture.state.path.read_bytes()))

    def test_machine_manager_preserves_the_plugin_message_catalog(self):
        from gpoa_lib.frontend_plugins import certificates_applier as module
        from gpoa_lib.plugin.plugin_manager import plugin_manager

        data = {BRANCH: dict([fixtures.certificate('Machine CA')]),
                'Software/BaseALT/Policies/GPUpdate': {'Plugins': 1}}
        factory = module.create_machine_applier

        def private_factory(data, username=None, fs_file_cache=None):
            return factory(data, username, fs_file_cache, anchors=self.fixture.store,
                           state_store=self.fixture.state)

        with patch.object(module, 'create_machine_applier', private_factory), \
                self.assertLogs(level='INFO') as captured:
            manager = plugin_manager(True, None, phase='before_packages', plugin_dirs=[],
                registry_view=SimpleNamespace(uid=None, get_policy_data=lambda uid=None: data))
            manager.run()
        self.assertTrue(manager.packages_ready)
        text = '\n'.join(captured.output)
        self.assertIn('CertificatesApplier[I00001]', text)
        self.assertIn('CertificatesApplier[I00002]', text)
        self.assertIn('System CA trust updated', text)
        self.assertNotIn('Unknown message', text)

    def test_machine_manager_logs_skip_without_a_policy_or_allowlist(self):
        from gpoa_lib.frontend_plugins import certificates_applier as module
        from gpoa_lib.plugin.plugin_manager import plugin_manager

        data = {'Software/BaseALT/Policies/GPUpdate': {'Plugins': 1}}
        factory = module.create_machine_applier

        def private_factory(data, username=None, fs_file_cache=None):
            return factory(data, username, fs_file_cache, anchors=self.fixture.store,
                           state_store=self.fixture.state)

        with patch.object(module, 'create_machine_applier', private_factory), \
                self.assertLogs(level='INFO') as captured:
            manager = plugin_manager(True, None, phase='before_packages', plugin_dirs=[],
                registry_view=SimpleNamespace(uid=None, get_policy_data=lambda uid=None: data))
            manager.run()
        self.assertTrue(manager.packages_ready)
        self.assertEqual([(result.name, result.status) for result in manager.results],
                         [('CertificatesApplier', 'skipped')])
        text = '\n'.join(captured.output)
        self.assertIn('CertificatesApplier[I00001]', text)
        self.assertIn('CertificatesApplier[I00004]', text)
        self.assertIn('core[I0000039]', text)
        self.assertEqual(self.fixture.extract_count, 0)
        self.assertFalse(self.fixture.state.path.exists())
        self.assertEqual(list(self.fixture.anchors.iterdir()), [])

    def test_read_only_status_emits_no_application_logs_or_state_changes(self):
        data = {BRANCH: dict([fixtures.certificate('Read-only CA')])}
        self.assertEqual(self.apply(data).status, 'applied')
        before = self.fixture.bundle.read_bytes(), self.fixture.state.path.read_bytes()
        with self.assertNoLogs(level='DEBUG'):
            result = create_status_checker(data, anchors=self.fixture.store,
                                            state_store=self.fixture.state).status()
        self.assertEqual(result.status, 'compliant', result.to_dict())
        self.assertEqual(before, (self.fixture.bundle.read_bytes(), self.fixture.state.path.read_bytes()))

    @unittest.skipUnless(shutil.which('msgfmt'), 'gettext tools are required')
    def test_russian_catalog_is_used_by_the_public_factory(self):
        import gpoa_lib.frontend_plugins.certificates_applier as module

        source = Path(module.__file__).parent / 'locale/ru_RU/LC_MESSAGES/certificates_applier.po'
        original_translation = gettext.translation
        with TemporaryDirectory(prefix='ca-logging-locale-') as directory:
            output = Path(directory) / 'ru_RU/LC_MESSAGES/certificates_applier.mo'
            output.parent.mkdir(parents=True)
            subprocess.run(['msgfmt', '--check', '-o', str(output), str(source)],
                           check=True, capture_output=True)

            def translation(domain, **kwargs):
                if domain == 'certificates_applier':
                    kwargs['localedir'] = directory
                return original_translation(domain, **kwargs)

            with patch('gettext.translation', new=translation), \
                    patch('locale.getlocale', return_value=('ru_RU', 'UTF-8')), \
                    self.assertLogs(level='INFO') as captured:
                result = self.apply({})
        self.assertEqual(result.status, 'skipped')
        text = '\n'.join(captured.output)
        self.assertIn('Начато применение политики сертификатов', text)
        self.assertIn('Нет политики CA и управляемых анкоров', text)
        self.assertNotIn('Certificate policy application started', text)
