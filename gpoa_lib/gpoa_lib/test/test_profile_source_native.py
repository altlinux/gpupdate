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

"""Real profile inputs and status workers, confined to private mount namespaces."""

import os
from pathlib import Path
import pwd
import shutil
import sys
import tempfile
import textwrap
import unittest

from gpoa_lib.test import test_storage_writer_native as native


SETUP = '''
from pathlib import Path
from unittest.mock import patch
from gpoa_lib import ApplierPluginRunner, ApplierRunner, PluginRegistration
from gpoa_lib.test.test_applier_plugin_status import ECHO
branch = 'Software/Example/Profile'
key = branch + '/Flag'
StorageWriter('local').write({branch: {'Flag': 'local', 'Fallback': 'local'}}).compile()
StorageWriter('policy').write({branch: {'Flag': 'policy'}}).compile()
profile = Path('/etc/dconf/profile/system')
profile.write_text('system-db:policy\\nsystem-db:local\\n')
plugins = Path('/usr/lib/gpoa/plugins')
(plugins / 'probe.py').write_text(ECHO)
entry = PluginRegistration('probe', 'probe', (branch,),
    contexts=('machine', 'user'), status_factory='create_status_checker')
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required for native profile SDK tests')
class ProfileSourceNativeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.fixtures = Path(directory.name)
        self.fixtures.chmod(0o755)
        shutil.copy2(shutil.which('dconf'), self.fixtures / 'dconf-real')
        (self.fixtures / 'control').write_text('#!' + sys.executable + '\n' + textwrap.dedent('''
            import sys
            from pathlib import Path
            assert sys.argv[1] == 'fixture'
            state = Path('/tmp/control-state')
            if len(sys.argv) == 2:
                print(state.read_text())
            elif sys.argv[2:] == ['list']:
                print('disabled enabled')
            else:
                assert sys.argv[2:] in (['disabled'], ['enabled'])
                state.write_text(sys.argv[2])
        '''))
        (self.fixtures / 'control').chmod(0o755)

    def run_program(self, program, *, dconf=None, user_home=False):
        binds = ['--ro-bind', str(self.fixtures), '/tmp/profile-fixture']
        binds += ['--ro-bind', str(self.fixtures / 'control'), '/usr/sbin/control']
        if dconf is not None:
            command = self.fixtures / 'dconf'
            command.write_text('#!' + sys.executable + '\n' + textwrap.dedent(dconf))
            command.chmod(0o755)
            binds += ['--ro-bind', str(command), '/usr/bin/dconf']
        if user_home:
            account = pwd.getpwnam('nobody')
            lines = []
            for line in Path('/etc/passwd').read_text().splitlines():
                fields = line.split(':')
                if fields[0] == account.pw_name:
                    fields[5] = '/tmp/target-home'
                lines.append(':'.join(fields))
            (self.fixtures / 'passwd').write_text('\n'.join(lines) + '\n')
            binds += ['--ro-bind', str(self.fixtures / 'passwd'), '/etc/passwd']
        native.StorageWriterNativeTests.run_program(
            self, SETUP + textwrap.dedent(program), binds=binds)

    def test_control_applies_effective_values_and_keeps_measure_status_distinct(self):
        self.run_program('''
            branch = 'Software/BaseALT/Policies/Control'
            key = branch + '/fixture'
            StorageWriter('local').write({branch: {'fixture': 'disabled'}}).compile()
            StorageWriter('policy').write({branch: {'fixture': 'enabled'}}).compile()
            Path('/tmp/control-state').write_text('disabled')
            before = {str(path): path.read_bytes() for path in
                Path('/etc/dconf').rglob('*') if path.is_file()}
            runner = ApplierPluginRunner(registry_profile=True)
            assert runner.status(keys=[key]).status == 'non_compliant'
            assert ApplierPluginRunner(data={branch: {'fixture': 'disabled'}}).status(
                keys=[key]).is_compliant
            result = runner.run(keys=[key])
            assert result, result.error
            assert Path('/tmp/control-state').read_text() == 'enabled'
            assert runner.status('control', keys=[key]).is_compliant
            assert runner.status(keys=[key]).is_compliant
            assert ApplierPluginRunner(data={branch: {'fixture': 'disabled'}}).status(
                keys=[key]).status == 'non_compliant'
            assert StorageAdapter.from_dconf_db('local').get_key_value(key) == 'disabled'
            assert before == {str(path): path.read_bytes() for path in
                Path('/etc/dconf').rglob('*') if path.is_file()}
        ''')

    def test_constructor_is_lazy_and_repeated_named_and_batch_status_are_fresh(self):
        self.run_program('''
            profile.unlink()
            runner = ApplierPluginRunner(registry_profile=True, registrations=[entry])
            assert runner.resolve(key) == 'probe'
            profile.write_text('system-db:policy\\nsystem-db:local\\n')
            for name, expected in (('probe', 'policy'), (None, 'changed')):
                if name is None:
                    StorageWriter('policy').write({branch: {'Flag': 'changed'}}).compile()
                report = runner.status(name, keys=[key])
                assert report.is_compliant, report.to_dict()
                assert report.items[0].data['received'] == expected
        ''')

    def test_legacy_runner_reads_profile_in_both_activation_modes_without_cache(self):
        self.run_program('''
            import subprocess
            from unittest.mock import MagicMock
            parameters = 'Software/Policies/Microsoft/W32time/Parameters'
            client = 'Software/Policies/Microsoft/W32time/TimeProviders/NtpClient'
            settings = 'Software/BaseALT/Policies/GPUpdate'
            StorageWriter('local').write({parameters: {'Type': 'NTP'},
                client: {'Enabled': 1}, settings: {'NTPApplier': 1}}).compile()
            StorageWriter('policy').write({client: {'Enabled': 0}}).compile()
            original = subprocess.Popen
            command = MagicMock()
            command.return_value.__enter__.return_value.wait.return_value = 0
            def launch(argv, *args, **kwargs):
                if argv[0] in ('dconf', '/usr/bin/dconf'):
                    return original(argv, *args, **kwargs)
                return command(argv, *args, **kwargs)
            with patch('gpoa_lib.frontend.ntp_applier.shutil.which',
                       return_value='/fixture/tool'), \\
                    patch('gpoa_lib.frontend.ntp_applier.subprocess.Popen', side_effect=launch):
                for activation in ('policy', 'explicit'):
                    runner = ApplierRunner(registry_profile=True, activation=activation)
                    assert runner.run('ntp'), activation
                    assert command.call_args.args[0] == ['/usr/bin/systemctl', 'stop', 'chronyd']
                StorageWriter('policy').write({client: {'Enabled': 1}}).compile()
                assert runner.run('ntp')
                assert command.call_args.args[0] == ['/usr/bin/systemctl', 'start', 'chronyd']
        ''')

    def test_locks_and_repeated_layers_are_resolved_by_native_dconf(self):
        self.run_program('''
            StorageWriter('local').write({'Locks/' + branch: {'Flag': 1}}).compile()
            profile.write_text('system-db:policy\\nsystem-db:local\\nsystem-db:policy\\n')
            runner = ApplierPluginRunner(registry_profile=True, registrations=[entry])
            for name in ('probe', None):
                report = runner.status(name, keys=[key])
                assert report.is_compliant, report.to_dict()
                assert report.items[0].data['received'] == 'local'
        ''')

    def test_profile_status_preserves_types_and_does_not_serialize_unselected_data(self):
        self.run_program('''
            source = Path('/etc/dconf/db/policy.d/typed')
            source.write_text('[' + branch + ']\\nFlag={"names": <["one", "два"]>, '
                '"enabled": <false>, "count": <uint32 7>}\\n'
                '[Software/Unrelated]\\nLarge="' + 'x' * (2 * 1024 * 1024) + '"\\n')
            StorageWriter('policy').compile()
            preferences = 'Software/BaseALT/Policies/Preferences/Machine'
            priority = 'Software/BaseALT/Policies/GpoPriority/Machine'
            StorageWriter('local').write({preferences: {'Flag': 'not merged'},
                priority: {'Flag': 'not merged'},
                'Previous/' + branch: {'Flag': 'not merged'}}).compile()
            from gpoa_lib import Dconf_registry
            from gpoa_lib.storage.registry_profile import read_registry_profile
            Dconf_registry.global_registry_dict = {'managed': {'untouched': True}}
            snapshot = read_registry_profile()
            assert preferences not in snapshot and priority not in snapshot
            assert 'Previous/' + branch not in snapshot
            assert Dconf_registry.global_registry_dict == {'managed': {'untouched': True}}
            for name in ('probe', None):
                report = ApplierPluginRunner(registry_profile=True,
                    registrations=[entry]).status(name, keys=[key])
                assert report.is_compliant, report.to_dict()
                value = report.items[0].data['received']
                assert value == {'names': ['one', 'два'], 'enabled': False, 'count': 7}
                assert type(value['count']) is int and type(value['enabled']) is bool
                assert len(report.items) == 1
        ''')

    def test_batch_checkers_share_one_snapshot_even_if_a_layer_changes(self):
        self.run_program('''
            second = 'Software/Example/SecondProfile'
            StorageWriter('policy').write({second: {'Flag': 'before'}}).compile()
            replacement = Path('/tmp/replacement')
            StorageWriter(db_path=replacement).write({branch: {'Flag': 'after'},
                second: {'Flag': 'after'}}).compile()
            source = ECHO.replace('    def status(self):',
                '    def status(self):\\n        from pathlib import Path\\n'
                '        Path("/etc/dconf/db/policy").write_bytes('
                'Path("/tmp/replacement").read_bytes())')
            (plugins / 'probe.py').write_text(source)
            (plugins / 'second.py').write_text(ECHO)
            second_entry = PluginRegistration('second', 'second', (second,),
                status_factory='create_status_checker')
            runner = ApplierPluginRunner(registry_profile=True,
                registrations=[entry, second_entry])
            keys = [key, second + '/Flag']
            for expected in (['policy', 'before'], ['after', 'after']):
                report = runner.status(keys=keys)
                assert report.is_compliant, report.to_dict()
                assert [item.data['received'] for item in report.items] == expected
        ''')

    def test_missing_invalid_corrupt_and_writable_sources_are_errors_without_fallback(self):
        self.run_program('''
            runner = ApplierPluginRunner(registry_profile=True, registrations=[entry])
            for content in (None, '', 'system-db:../policy\\n', 'service-db:unknown\\n'):
                if content is None:
                    profile.unlink()
                else:
                    profile.write_text(content)
                for name in ('probe', None):
                    report = runner.status(name, keys=[key])
                    assert report.status == 'error', report.to_dict()
            profile.write_text('system-db:policy\\nsystem-db:local\\n')
            profile.chmod(0o666)
            assert runner.status(keys=[key]).status == 'error'
            profile.chmod(0o644)
            Path('/etc/dconf/db/policy').write_bytes(b'broken GVDB')
            report = runner.status(keys=[key])
            assert report.status == 'error' and [item.key for item in report.items] == [key]
        ''')

    def test_unsupported_checks_never_start_a_profile_reader(self):
        self.run_program('''
            profile.unlink()
            key = 'Software/BaseALT/Policies/SystemdUnits/fixture.service'
            runner = ApplierPluginRunner(registry_profile=True)
            for name in ('systemd', None):
                report = runner.status(name, keys=[key])
                assert report.status == 'not_implemented', report.to_dict()
            assert not Path('/tmp/reader-started').exists()
        ''', dconf='''
            import os, sys
            from pathlib import Path
            if sys.argv[1] != 'compile':
                Path('/tmp/reader-started').touch()
                raise SystemExit('unexpected source read')
            os.execv('/tmp/profile-fixture/dconf-real', sys.argv)
        ''')

    def test_status_deadline_stops_the_reader_in_the_workers_owned_process_group(self):
        self.run_program('''
            import json, os, time
            runner = ApplierPluginRunner(registry_profile=True, registrations=[entry])
            for name in ('probe', None):
                marker = Path('/tmp/reader-started')
                marker.unlink(missing_ok=True)
                started = time.monotonic()
                report = runner.status(name, keys=[key], timeout=1)
                assert report.status == 'error', report.to_dict()
                assert time.monotonic() - started < 2.5
                pid, group, host_pid = json.loads(marker.read_text())
                assert pid != group, 'profile reader escaped the worker process group'
                stat = Path('/proc') / str(host_pid) / 'stat'
                if stat.exists():
                    assert stat.read_text().rsplit(') ', 1)[1].split()[0] in ('Z', 'X')
        ''', dconf='''
            import json, os, sys, time
            from pathlib import Path
            if sys.argv[1] != 'compile':
                host_pid = int(Path('/proc/self/stat').read_text().split()[0])
                Path('/tmp/reader-started').write_text(json.dumps(
                    [os.getpid(), os.getpgrp(), host_pid]))
                time.sleep(20)
            os.execv('/tmp/profile-fixture/dconf-real', sys.argv)
        ''')

    def test_status_cancellation_does_not_leave_a_profile_reader_running(self):
        self.run_program('''
            import json, os, signal, threading, time
            marker = Path('/tmp/reader-started')
            def cancel():
                deadline = time.monotonic() + 3
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                os.kill(os.getpid(), signal.SIGINT)
            thread = threading.Thread(target=cancel)
            thread.start()
            try:
                ApplierPluginRunner(registry_profile=True,
                    registrations=[entry]).status(keys=[key], timeout=10)
            except KeyboardInterrupt:
                pass
            else:
                raise AssertionError('cancellation was swallowed')
            finally:
                thread.join(timeout=4)
            pid, group, host_pid = json.loads(marker.read_text())
            assert pid != group
            stat = Path('/proc') / str(host_pid) / 'stat'
            if stat.exists():
                assert stat.read_text().rsplit(') ', 1)[1].split()[0] in ('Z', 'X')
        ''', dconf='''
            import json, os, sys, time
            from pathlib import Path
            if sys.argv[1] != 'compile':
                host_pid = int(Path('/proc/self/stat').read_text().split()[0])
                Path('/tmp/reader-started').write_text(json.dumps(
                    [os.getpid(), os.getpgrp(), host_pid]))
                time.sleep(20)
            os.execv('/tmp/profile-fixture/dconf-real', sys.argv)
        ''')

    @unittest.skipUnless(os.geteuid() == 0, 'Requires root for worker identity setup')
    def test_user_status_reads_after_identity_setup_and_normalizes_xdg_paths(self):
        self.run_program('''
            import os, pwd
            account = pwd.getpwnam('nobody')
            # bubblewrap creates this private parent with mode 0700. Model the
            # searchable parent of a real installed plugin directory explicitly.
            plugins.parent.chmod(0o755)
            home = Path(account.pw_dir)
            userdb = home / '.config/dconf/user'
            StorageWriter(db_path=userdb).write({branch: {'Flag': 'user'}}).compile()
            for path in (home, home / '.config', userdb.parent, userdb):
                path.chmod(0o755 if path.is_dir() else 0o600)
                os.chown(path, account.pw_uid, account.pw_gid)
            user_profile = Path('/run/dconf/user') / str(account.pw_uid)
            user_profile.parent.mkdir(parents=True)
            user_profile.write_text('user-db:user\\nsystem-db:policy\\nsystem-db:local\\n')
            # Root's application reader rejects this user override. Read-only
            # status instead establishes the user identity before reading it.
            from gpoa_lib.storage.registry_profile import read_registry_profile
            try:
                read_registry_profile(account.pw_uid)
            except PermissionError:
                pass
            else:
                raise AssertionError('privileged application accepted a user override')
            os.environ['HOME'] = '/tmp/wrong-home'
            os.environ['XDG_CONFIG_HOME'] = '/tmp/wrong-config'
            os.environ['DBUS_SESSION_BUS_ADDRESS'] = 'invalid:session'
            source = ECHO.replace('    def status(self):',
                '    def status(self):\\n        import os, pwd\\n'
                '        assert os.getuid() == pwd.getpwnam("nobody").pw_uid\\n'
                '        assert os.environ["HOME"] == "/tmp/target-home"\\n'
                '        assert self.file_cache is None')
            (plugins / 'probe.py').write_text(source)
            runner = ApplierPluginRunner(registry_profile=True, uid=account.pw_uid,
                registrations=[entry])
            for name in ('probe', None):
                report = runner.status(name, keys=[key])
                assert report.is_compliant, report.to_dict()
                assert report.items[0].data['received'] == 'user'
            user_profile.chmod(0o600)
            for name in ('probe', None):
                assert runner.status(name, keys=[key]).status == 'error'
        ''', user_home=True)
