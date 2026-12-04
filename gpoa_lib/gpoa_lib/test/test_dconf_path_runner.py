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

"""Runner and status boundaries consume private dconf databases by path."""

import os
import shutil
import unittest

from gpoa_lib.test import test_storage_writer_native as native


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required for native runner tests')
class DconfPathRunnerTests(unittest.TestCase):
    run_program = native.StorageWriterNativeTests.run_program

    def test_policy_runner_reads_the_literal_path_and_filters_its_input(self):
        self.run_program('''
            from pathlib import Path
            from gpoa_lib import ApplierRunner
            path = Path('/tmp/private/policy')
            branch = 'Software/BaseALT/Policies/Control'
            data = {branch: {'first': '1', 'second': '0'},
                    'Software/Custom/control': {'custom': 'selected'},
                    'Software/Other': {'hidden': 'value'}}
            StorageWriter(db_path=path).write(data).compile()
            runner = ApplierRunner(db_path=path, uid=1007)
            created = runner.create('control')
            assert created, created.error
            assert created.data.storage.get_dict() == data
            created = runner.create('control', prefix='Software/Custom')
            assert created, created.error
            assert created.data.storage.get_dict() == {
                'Software/Custom/control': {'custom': 'selected'}}
            created = runner.create('control', keys=[branch + '/first'])
            assert created, created.error
            assert created.data.storage.get_dict() == {branch: {'first': '1'}}
            assert not list(Path('/etc/dconf/db').iterdir())
        ''')

    @unittest.skipIf(os.geteuid() == 0, 'Root bypasses filesystem access denial')
    def test_unreadable_path_is_an_error_for_storage_and_both_status_modes(self):
        self.run_program('''
            import os
            from pathlib import Path
            from unittest.mock import patch
            from gpoa_lib import ApplierRunner, ApplierPluginRunner, PluginRegistration
            from gpoa_lib.test.test_applier_plugin_status import ECHO
            path = Path('/tmp/private/policy')
            branch = 'Software/Example/Path'
            key = branch + '/count'
            StorageWriter(db_path=path).write({branch: {'count': 2}}).compile()
            plugins = Path('/tmp/plugins')
            plugins.mkdir(mode=0o700)
            (plugins / 'example.py').write_text(ECHO)
            entry = PluginRegistration('example', 'example', (branch,),
                contexts=('user',), status_factory='create_status_checker')
            with patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', plugins):
                runner = ApplierPluginRunner(db_path=path, uid=os.getuid(),
                    registrations=[entry])
                assert runner.status('example', keys=[key]).is_compliant
                assert runner.status(keys=[key]).is_compliant
                path.chmod(0)
                try:
                    StorageAdapter.from_dconf_path(path)
                except Exception:
                    pass
                else:
                    raise AssertionError('unreadable database became an empty policy')
                assert not ApplierRunner(db_path=path).run('control')
                for name in ('example', None):
                    report = runner.status(name, keys=[key])
                    assert report.status == 'error', report.to_dict()
                    assert 'source' in report.detail or any(
                        'source' in item.detail for item in report.items)
                path.chmod(0o600)
                assert runner.status('example', keys=[key]).is_compliant
                assert runner.status(keys=[key]).is_compliant
        ''')

    def test_runner_source_validation_preserves_legacy_dictionary_precedence(self):
        self.run_program('''
            from gpoa_lib import ApplierRunner, ApplierPluginRunner
            for factory in (ApplierRunner, ApplierPluginRunner):
                for values in ({'db_path': 'relative'},
                               {'db_path': '/tmp/db', 'db_name': 'local'},
                               {'db_path': '/tmp/db', 'data': {}}):
                    try:
                        factory(**values)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError('invalid or ambiguous path source was accepted')
            data = {'Software/Example': {'key': 'value'}}
            created = ApplierRunner(db_name='missing', data=data).create('control')
            assert created, created.error
            assert created.data.storage.get_dict() == data
        ''')

    def test_named_status_reads_fresh_typed_values_from_the_literal_path(self):
        self.run_program('''
            import os
            from pathlib import Path
            from unittest.mock import patch
            from gpoa_lib import ApplierPluginRunner, PluginRegistration
            from gpoa_lib.test.test_applier_plugin_status import ECHO
            path = Path('/tmp/private database/политика')
            branch = 'Software/Example/Path'
            key = branch + '/count'
            writer = StorageWriter(db_path=path)
            writer.write({branch: {'count': 0, 'other': 'hidden'},
                'Software/Foreign': {'secret': 'hidden'}}).compile()
            plugins = Path('/tmp/plugins')
            plugins.mkdir(mode=0o700)
            (plugins / 'example.py').write_text(ECHO)
            entry = PluginRegistration('example', 'example', (branch,),
                contexts=('machine', 'user'), status_factory='create_status_checker')
            with patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', plugins):
                runner = ApplierPluginRunner(db_path=path, uid=os.getuid() or None,
                    registrations=[entry])
                before = path.read_bytes()
                report = runner.status('example', keys=[key])
                assert report.is_compliant, report.to_dict()
                assert len(report.items) == 1 and report.items[0].key == key
                assert report.items[0].data['received'] == 0
                assert type(report.items[0].data['received']) is int
                assert path.read_bytes() == before
                writer.write_keys({key: 2}).compile()
                report = runner.status('example', keys=[key])
                assert report.is_compliant, report.to_dict()
                assert report.items[0].data['received'] == 2
                path.unlink()
                assert runner.status('example', keys=[key]).status == 'error'
                path.write_bytes(b'broken GVDB')
                assert runner.status('example', keys=[key]).status == 'error'
            assert not list(Path('/etc/dconf/db').iterdir())
        ''')

    def test_both_activation_modes_run_from_the_selected_path(self):
        self.run_program('''
            from pathlib import Path
            from unittest.mock import patch
            from gpoa_lib import ApplierRunner
            path = Path('/tmp/private/policy')
            parameters = 'Software/Policies/Microsoft/W32time/Parameters'
            client = 'Software/Policies/Microsoft/W32time/TimeProviders/NtpClient'
            StorageWriter(db_path=path).write({parameters: {'Type': 'NTP'},
                client: {'Enabled': 0},
                'Software/BaseALT/Policies/GPUpdate': {'NTPApplier': 1}}).compile()
            with patch('gpoa_lib.frontend.ntp_applier.shutil.which', return_value='/fixture/tool'), \\
                    patch('gpoa_lib.frontend.ntp_applier.subprocess.Popen') as command:
                command.return_value.__enter__.return_value.wait.return_value = 0
                for activation in ('policy', 'explicit'):
                    runner = ApplierRunner(db_path=path, activation=activation)
                    result = runner.run('ntp')
                    assert result, result.error
                assert command.call_count == 2
                assert command.call_args.args[0] == ['/usr/bin/systemctl', 'stop', 'chronyd']
                path.unlink()
                assert not runner.run('ntp')
                assert command.call_count == 2
        ''')

    def test_unified_runner_creates_and_runs_plugins_from_a_path(self):
        self.run_program('''
            from pathlib import Path
            from unittest.mock import patch
            from gpoa_lib import ApplierPluginRunner
            from gpoa_lib.test.test_applier_plugin_status import ECHO
            path = Path('/tmp/private/policy')
            branch = 'Software/Example/Path'
            StorageWriter(db_path=path).write({branch: {'count': 2, 'other': 'hidden'},
                'Software/Foreign': {'secret': 'hidden'}}).compile()
            plugins = Path('/tmp/plugins')
            plugins.mkdir(mode=0o700)
            source = ECHO.replace("raise AssertionError('apply must not run')",
                "from gpoa_lib import ApplierResult\\n        return ApplierResult.applied('example')")
            (plugins / 'example.py').write_text(
                'registry_branches = (' + repr(branch) + ',)\\n' +
                "selection_mode = 'exact'\\n" + source +
                '\\ndef create_machine_applier(data, username=None, fs_file_cache=None, registry_path=None):\\n'
                '    return Probe(data, username, fs_file_cache, registry_path)\\n')
            with patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', plugins):
                runner = ApplierPluginRunner(db_path=path)
                created = runner.create('example', keys=[branch + '/count'])
                assert created, created.error
                assert created.data.dict_dconf_db == {branch: {'count': 2}}
                assert runner.run('example')
                assert runner.run(keys=[branch + '/count'])
                legacy = ApplierPluginRunner(db_name='missing',
                    data={branch: {'count': 7}}).create('example')
                assert legacy, legacy.error
                assert legacy.data.dict_dconf_db == {branch: {'count': 7}}
                path.unlink()
                assert not runner.run('example')
                assert not runner.run(keys=[branch + '/count'])
            assert not list(Path('/etc/dconf/db').iterdir())
        ''')

    def test_batch_status_shares_one_fresh_path_snapshot_and_reports_failures(self):
        self.run_program('''
            from pathlib import Path
            from unittest.mock import patch
            from gpoa_lib import ApplierPluginRunner, PluginRegistration
            from gpoa_lib.test.test_applier_plugin_status import ECHO
            path = Path('/tmp/private/policy')
            replacement = path.with_name('replacement')
            first, second = 'Software/Example/First', 'Software/Example/Second'
            keys = [first + '/count', second + '/count']
            StorageWriter(db_path=path).write({first: {'count': 0},
                second: {'count': 2}}).compile()
            StorageWriter(db_path=replacement).write({first: {'count': 1},
                second: {'count': 3}}).compile()
            plugins = Path('/tmp/plugins')
            plugins.mkdir(mode=0o700)
            entries = []
            for name, branch in (('first', first), ('second', second)):
                source = ECHO
                if name == 'first':
                    source = source.replace('    def status(self):',
                        '    def status(self):\\n        from pathlib import Path\\n'
                        '        Path(' + repr(str(path)) + ').write_bytes(Path(' +
                        repr(str(replacement)) + ').read_bytes())')
                (plugins / (name + '.py')).write_text(source)
                entries.append(PluginRegistration(name, name, (branch,),
                    status_factory='create_status_checker'))
            with patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', plugins):
                runner = ApplierPluginRunner(db_path=str(path), registrations=entries)
                for expected in ([0, 2], [1, 3]):
                    report = runner.status(keys=keys)
                    assert report.is_compliant, report.to_dict()
                    assert [item.key for item in report.items] == keys
                    assert [item.data['received'] for item in report.items] == expected
                    assert set(report.metadata['handlers']) == {'first', 'second'}
                path.unlink()
                for broken in (None, b'broken GVDB'):
                    if broken is not None:
                        path.write_bytes(broken)
                    report = runner.status(keys=keys)
                    assert report.status == 'error', report.to_dict()
                    assert [item.key for item in report.items] == keys
                    assert all(item.status == 'error' for item in report.items)
            assert not list(Path('/etc/dconf/db').iterdir())
        ''')
