"""Real control readback protocol, with no control setter or apply factory."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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
