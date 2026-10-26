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

"""A real filesystem checker is an external consumer of the public status API."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gpoa_lib import ApplierPluginRunner, PluginRegistration


BRANCH = 'Software/Example/FileMetadata'
KEY = BRANCH + '/RequiredFiles'


class StatusExampleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / 'protected'
        self.path.write_bytes(b'contents-must-not-be-returned')
        self.path.chmod(0o640)
        (self.directory / 'fixture.py').write_text('from gpoa_lib.status_example import create_status_checker\n')
        install = patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', self.directory)
        install.start()
        self.addCleanup(install.stop)
        self.rules = [{'path': str(self.path), 'mode': 0o640, 'uid': os.getuid(), 'gid': os.getgid()}]

    def status(self, values=None):
        registration = PluginRegistration('file_metadata', 'fixture', (BRANCH,),
                                          status_factory='create_status_checker')
        return ApplierPluginRunner(data={BRANCH: {'RequiredFiles': self.rules} if values is None else values},
                                   registrations=[registration]).status('file_metadata')

    def test_metadata_checker_observes_drift_without_changing_the_file(self):
        before = self.path.read_bytes()
        report = self.status()
        self.assertTrue(report.is_compliant, report.detail)
        self.assertEqual(report.metadata['observation_layer'], 'filesystem_metadata')
        self.path.chmod(0o600)  # Fixture mutation is outside the measured status phase.
        report = self.status()
        self.assertEqual(report.status, 'non_compliant')
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertNotIn('contents-must-not-be-returned', str(report.to_dict()))

    def test_multiple_objects_have_full_counts_and_explicitly_bounded_samples(self):
        rules = []
        for index in range(12):
            path = self.directory / ('file-' + str(index))
            path.write_text('private fixture content')
            path.chmod(0o600 if index == 11 else 0o640)
            rules.append({'path': str(path), 'mode': 0o640})
        report = self.status({'RequiredFiles': rules})
        self.assertEqual(report.status, 'partial')
        data = report.items[0].data
        self.assertEqual((data['total'], data['checked'], data['compliant'], data['non_compliant'], data['errors']),
                         (12, 12, 11, 1, 0))
        self.assertEqual(len(data['samples']), 8)
        self.assertTrue(data['details_truncated'])

    def test_missing_objects_are_noncompliant_and_invalid_policy_is_an_error(self):
        missing = [{'path': str(self.directory / 'missing'), 'mode': 0o600}]
        report = self.status({'Missing': missing, 'Healthy': self.rules})
        self.assertEqual(report.status, 'partial')
        self.assertEqual({item.key.rsplit('/', 1)[-1]: item.status for item in report.items},
                         {'Missing': 'non_compliant', 'Healthy': 'compliant'})
        for value in ([], True, [{'path': 'relative', 'mode': 0o600}],
                      [{'path': str(self.path), 'mode': True}], [{'path': str(self.path), 'mode': 0o10000}],
                      [{'path': str(self.path), 'mode': 0o640, 'content': 'secret'}]):
            with self.subTest(value=value):
                report = self.status({'Invalid': value, 'Healthy': self.rules})
                self.assertEqual(report.status, 'error')
                self.assertEqual([item.status for item in report.items], ['error', 'compliant'])

    def test_symlinks_are_not_treated_as_regular_files_or_followed_for_metadata(self):
        link = self.directory / 'link'
        link.symlink_to(self.path)
        report = self.status({'Link': [{'path': str(link), 'mode': 0o777}]})
        self.assertEqual(report.status, 'non_compliant')
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)

    @unittest.skipIf(os.geteuid() == 0, 'Root bypasses DAC; native User acceptance covers access denial')
    def test_denied_observation_is_an_error_not_a_missing_file(self):
        private = self.directory / 'private'
        private.mkdir()
        (private / 'file').write_text('not read')
        private.chmod(0)
        self.addCleanup(private.chmod, 0o700)
        report = self.status({'Denied': [{'path': str(private / 'file'), 'mode': 0o640}], 'Healthy': self.rules})
        self.assertEqual(report.status, 'error')
        denied = next(item for item in report.items if item.key.endswith('/Denied'))
        self.assertEqual((denied.data['checked'], denied.data['errors']), (0, 1))

    def test_whole_lifecycle_preserves_fixture_files_and_reports_native_identity(self):
        def snapshot():
            return {str(path): (path.read_bytes(), path.stat().st_mode, path.stat().st_uid, path.stat().st_gid)
                    for path in self.directory.iterdir() if path.is_file()}
        before = snapshot()
        report = self.status()
        self.assertTrue(report.is_compliant, report.detail)
        self.assertEqual(snapshot(), before)
        self.assertEqual(set(self.directory.iterdir()), {self.path, self.directory / 'fixture.py'})
        identity = report.metadata['import_identity']
        self.assertEqual((identity['uid'], identity['euid'], identity['gid']),
                         (os.getuid(), os.geteuid(), os.getgid()))
        self.assertEqual(identity['groups'], os.getgroups())
        self.assertEqual(report.metadata['factory_uid'], os.getuid())
        self.assertEqual(report.metadata['observation_uid'], os.getuid())
