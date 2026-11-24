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
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


def load_probe():
    path = Path(__file__).resolve().parents[1] / 'util' / 'freeipa_probe.py'
    spec = importlib.util.spec_from_file_location('freeipa_probe_under_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FreeIPAProbeTests(unittest.TestCase):
    def setUp(self):
        self.probe = load_probe()
        self.rpcclient = Mock()
        self.commands = types.SimpleNamespace(
            gpmaster_show_pdc=Mock(return_value={
                'result': {'pdc_emulator': 'ipa.example.test'}}),
        )
        self.api = types.SimpleNamespace(
            isdone=lambda _step: False,
            bootstrap=Mock(), finalize=Mock(),
            Backend=types.SimpleNamespace(rpcclient=self.rpcclient),
            Command=self.commands,
        )
        self.ipalib = patch.dict(sys.modules, {
            'ipalib': types.SimpleNamespace(api=self.api)})
        self.ipalib.start()
        self.addCleanup(self.ipalib.stop)

    def test_configured_master_is_ready(self):
        self.assertEqual(self.probe.check_policy_server(),
                         'ipa.example.test')
        self.rpcclient.connect.assert_called_once_with()
        self.rpcclient.disconnect.assert_called_once_with()

    def test_missing_api_or_master_fails(self):
        for failure in ('missing command', 'missing master', 'empty master'):
            with self.subTest(failure=failure):
                self.commands.gpmaster_show_pdc.return_value = {
                    'result': {'pdc_emulator': 'ipa.example.test'}}
                if failure == 'missing command':
                    del self.commands.gpmaster_show_pdc
                elif failure == 'missing master':
                    self.commands.gpmaster_show_pdc.return_value = {
                        'result': {'pdc_emulator': 'Not configured'}}
                else:
                    self.commands.gpmaster_show_pdc.return_value = {
                        'result': {'pdc_emulator': ''}}
                with self.assertRaises(RuntimeError):
                    self.probe.check_policy_server()
                self.rpcclient.disconnect.assert_called()
                if failure == 'missing command':
                    self.commands.gpmaster_show_pdc = Mock()

    def test_rpc_failure_is_reported_and_disconnected(self):
        self.commands.gpmaster_show_pdc.side_effect = RuntimeError('server unavailable')
        with self.assertRaisesRegex(RuntimeError, 'server unavailable'):
            self.probe.check_policy_server()
        self.rpcclient.disconnect.assert_called_once_with()

    def test_module_launch_does_not_shadow_standard_logging(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as directory:
            ipalib = Path(directory, 'ipalib')
            ipalib.mkdir()
            ipalib.joinpath('__init__.py').write_text('''
import logging
from types import SimpleNamespace
logging.getLogger(__name__)
api = SimpleNamespace(
    isdone=lambda step: True,
    Backend=SimpleNamespace(rpcclient=SimpleNamespace(
        connect=lambda: None, disconnect=lambda: None)),
    Command=SimpleNamespace(gpmaster_show_pdc=lambda: {
        'result': {'pdc_emulator': 'ipa.example.test'}}))
''')
            env = os.environ.copy()
            env['PYTHONPATH'] = os.pathsep.join((directory, str(root)))
            result = subprocess.run(
                [sys.executable, '-B', '-m', 'gpoa.util.freeipa_probe'],
                cwd=root, env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
