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

"""StorageWriter round trips through real dconf in a private mount namespace."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

import gpoa_lib


_RUNTIME_ROOT = '''
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

lstat = Path.lstat
def fixture_lstat(path):
    info = lstat(path)
    # The read-only bwrap root has an unmapped owner in a user namespace.
    if path == Path('/') and info.st_uid == 65534 and not info.st_mode & 0o222:
        return SimpleNamespace(st_mode=info.st_mode, st_uid=0)
    return info

with patch.object(Path, 'lstat', fixture_lstat):
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required for native storage tests')
class StorageWriterNativeTests(unittest.TestCase):
    def run_program(self, program, *, binds=(), runtime_profiles=False, as_root=False, private_state=False):
        sdk_parent = str(Path(gpoa_lib.__file__).resolve().parent.parent)
        source_root = str(Path(sdk_parent).parent)
        body = textwrap.dedent(program)
        if runtime_profiles:
            body = _RUNTIME_ROOT + textwrap.indent(body, '    ')
        bootstrap = ('import sys\nsys.path.insert(0, {!r})\n'.format(sdk_parent)
                     + 'from gpoa_lib import StorageWriter, StorageAdapter\n' + body)
        with tempfile.TemporaryDirectory(prefix='gpoa-writer-test-') as directory:
            database = Path(directory) / 'db'
            database.mkdir()
            profiles = Path(directory) / 'profiles'
            profiles.mkdir()
            plugins = Path(directory) / 'plugins'
            plugins.mkdir()
            cache = Path(directory) / 'cache'
            cache.mkdir()
            config = Path(directory) / 'config'
            config.mkdir()
            # dconf compile can use the inherited read-only /proc. Remounting
            # proc is forbidden when this test nests inside another sandbox.
            isolation = (['--unshare-all'] if os.geteuid() else
                         ['--unshare-pid', '--unshare-net', '--unshare-ipc',
                          '--unshare-uts', '--cap-add', 'CAP_SETUID',
                           '--cap-add', 'CAP_SETGID', '--cap-add', 'CAP_CHOWN'])
            if as_root and os.geteuid():
                isolation += ['--uid', '0', '--gid', '0']
            # The plugin package need not be installed. Make only the parent
            # directory private, keeping the existing libraries read-only.
            libraries = ['--tmpfs', '/usr/lib']
            for entry in sorted(Path('/usr/lib').iterdir()):
                if entry.name == 'gpoa':
                    continue
                if entry.is_symlink():
                    libraries += ['--symlink', os.readlink(entry), str(entry)]
                else:
                    libraries += ['--ro-bind', str(entry), str(entry)]
            command = ['bwrap', *isolation, '--die-with-parent',
                       '--ro-bind', '/', '/', '--bind', str(database), '/etc/dconf/db',
                       '--bind', str(profiles), '/etc/dconf/profile',
                         *libraries, '--tmpfs', '/var/cache',
                         *(['--tmpfs', '/var/lib'] if private_state else []),
                       '--bind', str(plugins), '/usr/lib/gpoa/plugins',
                       '--bind', str(cache), '/var/cache/gpupdate_file_cache',
                       '--bind', str(config), '/etc/gpupdate',
                       '--dev', '/dev', '--tmpfs', '/tmp',
                       '--ro-bind', source_root, source_root,
                        '--tmpfs', '/run', *binds, '--chdir', '/',
                       sys.executable, '-I', '-B', '-c', bootstrap]
            done = subprocess.run(command, capture_output=True, text=True,
                                  timeout=30, env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_writer_mutations_support_fluent_chains(self):
        self.run_program('''
            branch = 'Software/Example/Writer'
            writer = StorageWriter('writer_native')
            assert writer.delete_keys([branch + '/missing']) is writer
            assert writer.clear().write({branch: {'count': 2}}) is writer
            assert writer.write_keys({branch + '/name': 'value'}) is writer
            writer.delete_keys([branch + '/count']).compile()
            assert StorageAdapter.from_dconf_db('writer_native').get_dict() == {branch: {'name': 'value'}}
            writer.clear().write({branch: {'fresh': 'new'}}).compile()
            assert StorageAdapter.from_dconf_db('writer_native').get_dict() == {branch: {'fresh': 'new'}}
        ''')

    def test_compile_reports_invalid_source_without_replacing_the_database(self):
        self.run_program('''
            from pathlib import Path
            import subprocess
            from gpoa_lib import Dconf_registry
            branch = 'Software/Example/Writer'
            writer = StorageWriter('writer_native')
            writer.write({branch: {'name': 'valid'}}).compile()
            Path('/etc/dconf/db/writer_native.d/invalid').write_text('[invalid]\\nvalue=NOT_A_GVARIANT\\n')
            try:
                writer.compile()
            except subprocess.CalledProcessError as exc:
                assert exc.returncode != 0 and exc.stderr
            else:
                raise AssertionError('compile did not report the rejected source')
            assert StorageAdapter.from_dconf_db('writer_native').get_dict() == {branch: {'name': 'valid'}}
            assert Dconf_registry.dconf_update(db_name='writer_native') is None
        ''')

    def test_compile_reports_a_nonzero_exit_without_stderr(self):
        self.run_program('''
            import os
            from pathlib import Path
            import subprocess
            directory = Path('/tmp/compiler')
            directory.mkdir()
            compiler = directory / 'dconf'
            compiler.write_text('#!/bin/sh\\nexit 3\\n')
            compiler.chmod(0o700)
            os.environ['PATH'] = str(directory)
            try:
                StorageWriter('writer_native').compile()
            except subprocess.CalledProcessError as exc:
                assert exc.returncode == 3 and exc.stderr == ''
            else:
                raise AssertionError('silent compiler failure was not reported')
        ''')

    def test_compile_reports_an_unavailable_compiler(self):
        self.run_program('''
            import os
            from gpoa_lib import Dconf_registry
            os.environ['PATH'] = '/tmp/nonexistent-compiler'
            try:
                StorageWriter('writer_native').compile()
            except FileNotFoundError:
                pass
            else:
                raise AssertionError('missing compiler was not reported')
            assert Dconf_registry.dconf_update(db_name='writer_native') is None
        ''')

    def test_merge_preserves_integer_values_after_reopening_writer(self):
        self.run_program('''
            branch = 'Software/Example/Writer'
            writer = StorageWriter('writer_native')
            writer.write({branch: {'count': 2, 'numeric_string': '2'}})
            writer.compile()
            StorageWriter('writer_native').write_keys({branch + '/other': 'value'})
            StorageWriter('writer_native').compile()
            adapter = StorageAdapter.from_dconf_db('writer_native')
            actual = adapter.get_key_value(branch + '/count')
            assert type(actual) is int and actual == 2, (type(actual).__name__, actual)
            assert adapter.get_key_value(branch + '/numeric_string') == '2'
        ''')

    def test_delete_preserves_retained_value_types(self):
        self.run_program('''
            branch = 'Software/Example/Writer'
            writer = StorageWriter('writer_native')
            writer.write({branch: {'zero': 0, 'negative': -2, 'string': '007', 'remove': 'value'}})
            writer.compile()
            writer = StorageWriter('writer_native')
            writer.delete_keys([branch + '/remove'])
            writer.compile()
            adapter = StorageAdapter.from_dconf_db('writer_native')
            assert adapter.get_dict() == {branch: {'zero': 0, 'negative': -2, 'string': '007'}}
        ''')

    def test_updates_preserve_quoted_and_escaped_strings(self):
        value = 'single\' and "double" C:\\folder\\file\nline two, #; кириллица'
        self.run_program('''
            branch = 'Software/Example/Writer'
            expected = __VALUE__
            writer = StorageWriter('writer_native')
            writer.write({branch: {'value': expected}})
            writer.compile()
            assert StorageAdapter.from_dconf_db('writer_native').get_key_value(branch + '/value') == expected
            writer = StorageWriter('writer_native')
            writer.write_keys({branch + '/other': 'value'})
            writer.delete_keys([branch + '/other'])
            writer.compile()
            assert StorageAdapter.from_dconf_db('writer_native').get_dict() == {branch: {'value': expected}}
        '''.replace('__VALUE__', repr(value)))

    def test_uid_keeps_all_operations_in_the_selected_database(self):
        self.run_program('''
            from pathlib import Path
            branch = 'Software/Example/Writer'
            for uid, value in ((None, 'machine'), (1007, 'first'), (1008, 'second')):
                writer = StorageWriter('writer_native', uid=uid)
                writer.write({branch: {'name': value, 'count': 2}})
                writer.compile()
            assert StorageAdapter.from_dconf_db('writer_native1007').get_key_value(branch + '/name') == 'first'
            first = StorageWriter('writer_native', uid=1007)
            first.write_keys({branch + '/extra': 'value'})
            first.delete_keys([branch + '/count'])
            first.compile()
            assert StorageAdapter.from_dconf_db('writer_native1007').get_dict() == {branch: {'name': 'first', 'extra': 'value'}}
            first.clear()
            assert not Path('/etc/dconf/db/writer_native1007.d/writer_native1007.ini').exists()
            assert Path('/etc/dconf/db/writer_native.d/writer_native.ini').is_file()
            assert StorageAdapter.from_dconf_db('writer_native').get_key_value(branch + '/name') == 'machine'
            assert StorageAdapter.from_dconf_db('writer_native1008').get_key_value(branch + '/name') == 'second'
        ''')
