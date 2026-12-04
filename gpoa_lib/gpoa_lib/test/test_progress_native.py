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

"""Progress around real dconf inputs and confined application/fork boundaries."""

import os
import shutil
import unittest

from gpoa_lib.test import test_profile_source_native as profiles


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required for native progress tests')
class ProgressNativeTests(unittest.TestCase):
    def run_program(self, program, **kwargs):
        fixture = profiles.ProfileSourceNativeTests()
        fixture.setUp()
        try:
            fixture.run_program(program, **kwargs)
        finally:
            fixture.doCleanups()

    def test_control_application_and_status_are_unchanged_by_progress_delivery(self):
        self.run_program('''
            branch = 'Software/BaseALT/Policies/Control'
            key = branch + '/fixture'
            StorageWriter('local').write({branch: {'fixture': 'disabled'}}).compile()
            StorageWriter('policy').write({branch: {'fixture': 'enabled'}}).compile()
            runner = ApplierPluginRunner(registry_profile=True)
            before = {str(path): path.read_bytes() for path in
                Path('/etc/dconf').rglob('*') if path.is_file()}
            def broken(event):
                raise BrokenPipeError('private-observer-sentinel')
            reports = []
            events = []
            for callback in (None, events.append, broken):
                Path('/tmp/control-state').write_text('disabled')
                result = runner.run(keys=[key], progress=callback)
                assert result, result.error
                reports.append(result.data.to_dict())
                assert Path('/tmp/control-state').read_text() == 'enabled'
            assert reports[0] == reports[1] == reports[2]
            assert [event.kind for event in events] == ['operation_started', 'plan_ready',
                'handler_started', 'handler_finished', 'operation_finished']
            count = len(events)
            assert runner.status(keys=[key]).is_compliant
            assert runner.status('control', keys=[key]).is_compliant
            assert len(events) == count, 'observer leaked into status'
            assert before == {str(path): path.read_bytes() for path in
                Path('/etc/dconf').rglob('*') if path.is_file()}
        ''')

    def test_profile_batch_has_one_snapshot_and_does_not_change_legacy_factories(self):
        self.run_program('''
            from gpoa_lib.test.test_profile_source import PLUGIN
            second = 'Software/Example/SecondProfile'
            StorageWriter('policy').write({second: {'Flag': 'before'}}).compile()
            replacement = Path('/tmp/replacement')
            StorageWriter(db_path=replacement).write({branch: {'Flag': 'after'},
                second: {'Flag': 'after'}}).compile()
            source = PLUGIN.replace('    def run(self):',
                '    def run(self):\\n        from pathlib import Path\\n'
                '        Path("/etc/dconf/db/policy").write_bytes('
                'Path("/tmp/replacement").read_bytes())')
            (plugins / 'first.py').write_text(source)
            (plugins / 'second.py').write_text(PLUGIN.replace(branch, second))
            (plugins / 'probe.py').unlink()
            runner = ApplierPluginRunner(registry_profile=True)
            for expected in (["'policy'", "'before'"], ["'after'", "'after'"]):
                events = []
                result = runner.run(keys=[key, second + '/Flag'], progress=events.append)
                assert result, result.error
                assert [group.result.data.items[0].detail for group in result.data.results] == expected
                assert len(events) == 7
                assert len({event.operation_id for event in events}) == 1
                assert events[-1].completed == events[-1].total == 2
        ''')

    @unittest.skipUnless(os.geteuid() == 0, 'Requires root to exercise a different User UID')
    def test_user_callbacks_stay_in_parent_and_are_not_part_of_privilege_ipc(self):
        self.run_program('''
            import os, pwd
            from gpoa_lib.util.system import _read_child_result, _write_child_result
            account = pwd.getpwnam('nobody')
            Path(account.pw_dir).mkdir(mode=0o755)
            plugins.parent.chmod(0o755)
            user_profile = Path('/run/dconf/user') / str(account.pw_uid)
            user_profile.parent.mkdir(parents=True)
            user_profile.write_text('system-db:policy\\nsystem-db:local\\n')
            (plugins / 'userprobe.py').write_text(
                'import os\\nfrom gpoa_lib import FrontendPlugin, ApplierResult\\n'
                'class Probe(FrontendPlugin):\\n'
                '    def run(self):\\n'
                '        return ApplierResult("userprobe", "applied", '
                'metadata={"pid": os.getpid(), "uid": os.getuid()})\\n'
                'def create_user_applier(data, username=None, fs_file_cache=None):\\n'
                '    return Probe(data, username, fs_file_cache)\\n')
            registration = PluginRegistration('userprobe', 'userprobe', (branch,),
                contexts=('user',), selection_mode='exact')
            def fork_user(username, function):
                # Exercise the actual apply_user result framing, but do not
                # start a session bus merely to test progress observation.
                rfd, wfd = os.pipe()
                pid = os.fork()
                if pid == 0:
                    try:
                        os.close(rfd)
                        os.setgroups(os.getgrouplist(account.pw_name, account.pw_gid))
                        os.setgid(account.pw_gid)
                        os.setuid(account.pw_uid)
                        _write_child_result(wfd, function())
                    finally:
                        os._exit(0)
                os.close(wfd)
                return _read_child_result(pid, rfd)
            parent = (os.getpid(), os.getuid())
            observations = []
            def observe(event):
                observations.append((os.getpid(), os.getuid(), event))
            runner = ApplierPluginRunner(registry_profile=True, uid=account.pw_uid,
                registrations=[registration])
            with patch('gpoa_lib.util.system.with_privileges', side_effect=fork_user):
                result = runner.run(keys=[key], progress=observe)
            assert result, result.error
            report = result.data.results[0].result.data
            assert report.metadata['uid'] == account.pw_uid
            assert report.metadata['pid'] != parent[0]
            assert all((pid, uid) == parent for pid, uid, event in observations)
            assert len(observations) == 5
            assert observations[-1][2].kind == 'operation_finished'
        ''', user_home=True)
