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

"""Every selected key participates in fresh mixed-handler compliance."""

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from gpoa_lib import ApplierPluginRunner
from gpoa_lib.test.test_status_execution import CHECKER, BRANCH, KEY


class BatchStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        install = patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR',
                        self.directory)
        install.start()
        self.addCleanup(install.stop)
        self.path = self.directory / 'observed'
        self.path.write_text('secure')
        self.install('first', BRANCH)
        self.second = 'Software/Example/Second'
        self.install('second', self.second)
        self.keys = [KEY, self.second + '/Flag']
        self.data = {branch: {'Flag': {'path': str(self.path),
                                      'expected': 'secure'}}
                     for branch in (BRANCH, self.second)}

    def install(self, name, branch):
        (self.directory / (name + '.py')).write_text(
            'registry_branches = (' + repr(branch) + ',)\n' +
            CHECKER.replace(BRANCH, branch))

    def test_fresh_mixed_status_keeps_all_keys_and_handler_reports(self):
        runner = ApplierPluginRunner(data=self.data, force=True)
        first = runner.status(keys=self.keys)
        self.assertTrue(first, first.detail)
        self.assertEqual([item.key for item in first.items], self.keys)
        self.assertEqual(set(first.metadata['handlers']), {'first', 'second'})
        self.path.write_text('drift')
        second = runner.status(keys=self.keys)
        self.assertEqual(second.status, 'non_compliant')
        self.assertEqual(self.path.read_text(), 'drift')
        self.assertFalse((self.directory / '__pycache__').exists())

    def test_unsupported_and_unknown_keys_never_disappear_from_coverage(self):
        unsupported = 'Software/BaseALT/Policies/SystemdUnits/sshd.service'
        unknown = 'Software/Unknown/Flag'
        runner = ApplierPluginRunner(data=self.data)
        report = runner.status(keys=self.keys + [unsupported])
        self.assertEqual(report.status, 'not_implemented')
        self.assertEqual(report.items[-1].status, 'not_implemented')
        self.assertEqual(len(report.items), 3)
        report = runner.status(keys=self.keys + [unknown])
        self.assertEqual(report.status, 'error')
        self.assertEqual(report.items[-1].status, 'error')
        self.assertEqual(report.items[0].status, 'compliant')

    def test_absent_capabilities_do_not_read_or_serialize_source(self):
        keys = ['Software/BaseALT/Policies/SystemdUnits/sshd.service',
                'Software/Policies/Mozilla/Firefox/DisableTelemetry']
        report = ApplierPluginRunner(data=object()).status(keys=keys)
        self.assertEqual(report.status, 'not_implemented')
        self.assertEqual([item.key for item in report.items], keys)

    def test_application_dependencies_do_not_expand_observation_selection(self):
        path = self.directory / 'first.py'
        path.write_text(path.read_text() + '\nrequired_keys = (' +
                        repr(BRANCH + '/ApplicationDependency') + ',)\n')
        report = ApplierPluginRunner(data=self.data).status(keys=[KEY])
        self.assertTrue(report, report.detail)
        self.assertEqual([item.key for item in report.items], [KEY])

    def test_incomplete_checker_is_error_while_other_handlers_are_checked(self):
        source = (self.directory / 'first.py').read_text()
        (self.directory / 'first.py').write_text(source.replace(
            "'Software/Example/Status/Flag', status,",
            "'Software/Foreign/Flag', status,"))
        report = ApplierPluginRunner(data=self.data).status(keys=self.keys)
        self.assertEqual(report.status, 'error')
        self.assertEqual([item.status for item in report.items],
                         ['error', 'compliant'])

    def test_batch_shares_a_source_snapshot_and_calls_each_checker_once(self):
        # The first checker changes a fixture DB after its initial read. The
        # second must still see the original desired value, not the new DB.
        from gi.repository import GLib
        import subprocess

        def write_snapshot(path, data):
            with path.open('w') as stream:
                for branch, values in data.items():
                    literal = GLib.Variant('a{ss}', values['Flag']).print_(True)
                    stream.write('[' + branch + ']\nFlag=' + literal + '\n')

        db_dir = self.directory / 'db.d'
        db_dir.mkdir()
        ini = db_dir / 'input'
        database = self.directory / 'local'
        write_snapshot(ini, self.data)
        subprocess.run(['dconf', 'compile', str(database), str(db_dir)],
                       check=True, capture_output=True)
        replacement = self.directory / 'replacement'
        changed = json.loads(json.dumps(self.data))
        changed[self.second]['Flag']['expected'] = 'changed'
        write_snapshot(ini, changed)
        subprocess.run(['dconf', 'compile', str(replacement), str(db_dir)],
                       check=True, capture_output=True)
        source = (self.directory / 'first.py').read_text()
        source = source.replace('    def status(self):',
            '    def status(self):\n'
            '        Path(' + repr(str(database)) + ').write_bytes('
            'Path(' + repr(str(replacement)) + ').read_bytes())')
        (self.directory / 'first.py').write_text(source)
        with patch('gpoa_lib.applier_plugin_runner.DCONF_DB_DIR',
                   self.directory):
            report = ApplierPluginRunner(db_name='local').status(keys=self.keys)
        self.assertTrue(report, report.detail)
        self.assertEqual(database.read_bytes(), replacement.read_bytes())

    def test_one_total_deadline_bounds_source_imports_and_all_checkers(self):
        for name in ('first', 'second'):
            source = (self.directory / (name + '.py')).read_text()
            source = source.replace('    def status(self):',
                '    def status(self):\n        import time; time.sleep(0.7)')
            (self.directory / (name + '.py')).write_text(source)
        started = time.monotonic()
        report = ApplierPluginRunner(data=self.data).status(
            keys=self.keys, timeout=1.2)
        self.assertEqual(report.status, 'error')
        self.assertIn('deadline', report.detail)
        self.assertEqual([item.key for item in report.items], self.keys)
        self.assertLess(time.monotonic() - started, 2.5)

    def test_invalid_selection_identity_and_timeouts_never_run_checkers(self):
        for kwargs in ({'keys': []}, {'keys': [KEY, KEY.lower()]},
                       {'keys': self.keys, 'timeout': False},
                       {'keys': self.keys, 'timeout': float('nan')}):
            report = ApplierPluginRunner(data=self.data).status(**kwargs)
            self.assertEqual(report.status, 'error')
        report = ApplierPluginRunner(uid=True, data=self.data).status(
            keys=self.keys)
        self.assertEqual(report.status, 'error')
