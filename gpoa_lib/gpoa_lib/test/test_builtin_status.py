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

"""Real control readback protocol, with no control setter or apply factory."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import gpoa_lib
from gpoa_lib import ApplierPluginRunner, ExecutionContext, PluginRegistration
from gpoa_lib.builtin_status import create_control_checker


BRANCH = 'Software/BaseALT/Policies/Control'


class BuiltinStatusTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        install = patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR',
                        Path(self.temp.name))
        install.start()
        self.addCleanup(install.stop)

    def checker(self, data):
        return create_control_checker(
            {BRANCH: data}, execution_context=ExecutionContext('explicit'))

    def test_named_and_numeric_expectations_observe_without_a_set_command(self):
        queries = []

        def query(name, *args):
            queries.append((name, args))
            return 'disabled enabled' if args else 'enabled'

        with patch('gpoa_lib.builtin_status._control_query', side_effect=query):
            report = self.checker({'first': 1, 'second': 'enabled',
                                   'third': '0'}).status()
        self.assertEqual([item.status for item in report.items],
                         ['compliant', 'compliant', 'non_compliant'])
        self.assertEqual(report.status, 'partial')
        self.assertTrue(all(args in ((), ('list',)) for _, args in queries))

    def test_invalid_values_query_errors_and_aliases_are_explicit(self):
        with patch('gpoa_lib.builtin_status._control_query',
                   return_value='disabled enabled') as query:
            report = self.checker({'invalid': True, 'index': -1}).status()
        self.assertEqual(report.status, 'error')
        self.assertEqual(len(report.items), 2)
        with patch('gpoa_lib.builtin_status._control_query',
                   side_effect=['disabled enabled', 'enabled']) as query:
            report = self.checker({'dvd_rw-format': '1'}).status()
        self.assertTrue(report)
        self.assertEqual(query.call_args.args, ('dvd+rw-format',))

    def test_missing_capability_covers_explicit_keys_without_source(self):
        branch = 'Software/BaseALT/Policies/SystemdUnits'
        report = ApplierPluginRunner(data=object()).status(
            'systemd', keys=[branch + '/first', branch + '/second'])
        self.assertEqual(report.status, 'not_implemented')
        self.assertEqual(len(report.items), 2)

    def test_fresh_control_readback_with_a_fixture_executable(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            state = directory / 'state'
            state.write_text('enabled')
            command = directory / 'control'
            command.write_text('#!/usr/bin/python3\n'
                'import sys\nfrom pathlib import Path\n'
                'assert len(sys.argv) == 2 or sys.argv[2] == "list"\n'
                'print("disabled enabled" if len(sys.argv) == 3 else '
                'Path(' + repr(str(state)) + ').read_text())\n')
            command.chmod(0o755)
            (directory / 'fixture.py').write_text(
                'import gpoa_lib.builtin_status as status_module\n'
                'status_module.CONTROL = ' + repr(str(command)) + '\n'
                'create_status_checker = '
                'status_module.create_control_checker\n')
            entry = PluginRegistration('control_fixture', 'fixture', (BRANCH,),
                                       status_factory='create_status_checker')
            with patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', directory):
                runner = ApplierPluginRunner(data={BRANCH: {'fixture': '1'}},
                                             registrations=[entry])
                first = runner.status('control_fixture')
                self.assertTrue(first, json.dumps(first.to_dict()))
                state.write_text('disabled')
                second = runner.status('control_fixture')
            self.assertEqual(second.status, 'non_compliant')
            self.assertEqual(state.read_text(), 'disabled')

    def test_builtin_status_does_not_construct_an_application_runner(self):
        with patch('gpoa_lib.builtin_execution.BuiltinPlugin',
                   side_effect=AssertionError('apply constructor')), patch(
                'gpoa_lib.applier_plugin_runner.ApplierPluginRunner.create',
                side_effect=AssertionError('application preflight')):
            # The selected value is rejected before executing any command.
            runner = ApplierPluginRunner(data={BRANCH: {'invalid': True}})
            report = runner.status('control', keys=[BRANCH + '/invalid'])
        self.assertEqual(report.status, 'error')
        self.assertEqual([item.key for item in report.items],
                         [BRANCH + '/invalid'])

    @unittest.skipUnless(shutil.which('bwrap'), 'bubblewrap is required for native PATH tests')
    def test_status_finds_admin_helpers_without_inheriting_the_callers_path(self):
        directory = Path(self.temp.name)
        admin = directory / 'sbin'
        admin.mkdir()
        (directory / 'plugins').mkdir()
        untrusted = directory / 'untrusted'
        untrusted.mkdir()
        commands = {
            admin / 'control': (
                'import subprocess, sys\n'
                'assert len(sys.argv) == 2 or sys.argv[2:] == ["list"]\n'
                'if len(sys.argv) == 3:\n'
                '    print("public restricted")\n'
                'else:\n'
                '    try:\n'
                '        subprocess.run(["gpoa-status-readback", sys.argv[1]], check=True)\n'
                '    except FileNotFoundError:\n'
                '        print("unknown")\n'),
            admin / 'gpoa-status-readback': (
                'import sys\n'
                'print({"at": "public", "chage": "restricted"}[sys.argv[1]])\n'),
            untrusted / 'gpoa-status-readback': 'print("untrusted state")\n',
        }
        for path, program in commands.items():
            path.write_text('#!' + sys.executable + '\n' + program)
            path.chmod(0o755)
        sdk_parent = str(Path(gpoa_lib.__file__).resolve().parent.parent)
        program = '''
import sys
sys.path.insert(0, __SDK_PARENT__)
from pathlib import Path
from unittest.mock import patch
from gpoa_lib import ApplierPluginRunner
branch = 'Software/BaseALT/Policies/Control'
keys = [branch + '/at', branch + '/chage']
with patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', Path('/tmp/fixture/plugins')):
    runner = ApplierPluginRunner(data={branch: {'at': 'public', 'chage': 'restricted'}})
    for name in (None, 'control'):
        report = runner.status(name, keys=keys)
        assert report.is_compliant, report.to_dict()
        assert [item.key for item in report.items] == keys
        assert [item.data['observed'] for item in report.items] == ['public', 'restricted']
'''.replace('__SDK_PARENT__', repr(sdk_parent))
        isolation = (['--unshare-all', '--proc', '/proc'] if os.geteuid() else
                     ['--unshare-pid', '--unshare-net', '--unshare-ipc', '--unshare-uts',
                      '--cap-add', 'CAP_SETUID', '--cap-add', 'CAP_SETGID', '--cap-add', 'CAP_CHOWN'])
        command = ['bwrap', *isolation, '--die-with-parent', '--ro-bind', '/', '/',
                   '--dev', '/dev', '--tmpfs', '/tmp', '--tmpfs', '/run',
                   '--tmpfs', '/var/cache', '--ro-bind', str(directory), '/tmp/fixture',
                   '--ro-bind', str(admin), '/usr/sbin',
                   '--ro-bind', sdk_parent, sdk_parent, '--chdir', '/',
                   '--setenv', 'PATH', '/tmp/fixture/untrusted',
                   sys.executable, '-I', '-B', '-c', program]
        done = subprocess.run(command, capture_output=True, text=True, timeout=20)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
