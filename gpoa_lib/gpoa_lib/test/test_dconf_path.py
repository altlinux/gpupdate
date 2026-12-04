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

"""Public storage APIs operate on private databases outside system profiles."""

import shutil
import unittest

from gpoa_lib.test import test_storage_writer_native as native


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required for native storage tests')
class DconfPathTests(unittest.TestCase):
    run_program = native.StorageWriterNativeTests.run_program

    def test_writer_and_adapter_round_trip_an_absolute_database_path(self):
        self.run_program('''
            from pathlib import Path
            path = Path('/tmp/private database/политика')
            expected = {'Software/Example': {'count': 2, 'name': 'value'}}
            StorageWriter(db_path=path).write(expected).compile()
            assert StorageAdapter.from_dconf_path(path).get_dict() == expected
            assert not list(Path('/etc/dconf/db').iterdir())
        ''')

    def test_reopen_delete_clear_and_uid_keep_the_literal_path(self):
        self.run_program('''
            from pathlib import Path
            path = Path('/tmp/private/policy')
            branch = 'Software/Example'
            StorageWriter(db_path=path, uid=1007).write({branch: {'count': 2}}).compile()
            StorageWriter(db_path=str(path)).write_keys({branch + '/name': 'value'})
            writer = StorageWriter(db_path=path)
            writer.delete_keys([branch + '/count']).compile()
            assert StorageAdapter.from_dconf_path(path).get_dict() == {branch: {'name': 'value'}}
            assert not path.with_name('policy1007').exists()
            before = path.read_bytes()
            writer.clear()
            assert path.read_bytes() == before
            writer.compile()
            assert StorageAdapter.from_dconf_path(path).get_dict() == {}
            assert not list(Path('/etc/dconf/db').iterdir())
        ''')

    def test_path_reads_support_prefix_and_exact_key_selection(self):
        self.run_program('''
            from pathlib import Path
            path = Path('/tmp/private/policy')
            StorageWriter(db_path=path).write({
                'Software/First': {'one': 1, 'two': '2'},
                'Software/Second': {'hidden': 'other'}}).compile()
            assert StorageAdapter.from_dconf_path(path, prefix='Software/First').get_dict() == {
                'Software/First': {'one': 1, 'two': '2'}}
            assert StorageAdapter.from_dconf_path(path, keys=['Software/First/two']).get_dict() == {
                'Software/First': {'two': '2'}}
        ''')

    def test_missing_corrupt_and_directory_sources_are_not_empty_policies(self):
        self.run_program('''
            from pathlib import Path
            root = Path('/tmp/private')
            root.mkdir()
            broken = root / 'broken'
            broken.write_bytes(b'not a GVDB')
            for path in (root / 'absent', broken, root):
                try:
                    StorageAdapter.from_dconf_path(path)
                except Exception:
                    pass
                else:
                    raise AssertionError('unreadable source was accepted as an empty policy')
            assert broken.read_bytes() == b'not a GVDB'
        ''')

    def test_directory_is_rejected_before_writer_creates_any_files(self):
        self.run_program('''
            from pathlib import Path
            path = Path('/tmp/directory')
            path.mkdir()
            try:
                StorageWriter(db_path=path).write({'Software/Example': {'name': 'value'}})
            except IsADirectoryError:
                pass
            else:
                raise AssertionError('writer accepted a directory as its output file')
            assert not Path(str(path) + '.d').exists()
        ''')

    def test_relative_and_conflicting_path_sources_are_rejected(self):
        self.run_program('''
            from pathlib import Path
            for factory in (StorageWriter, StorageAdapter):
                for values in ({'db_path': ''}, {'db_path': Path('relative')},
                               {'db_path': '/tmp/bad\\npath'},
                               {'db_path': '/tmp/db', 'db_name': 'local'}):
                    try:
                        factory(**values)
                    except ValueError:
                        pass
                    else:
                        raise AssertionError('invalid or ambiguous source was accepted')
            try:
                StorageAdapter(db_path='/tmp/db', data={})
            except ValueError:
                pass
            else:
                raise AssertionError('path and dictionary source were both accepted')
        ''')
