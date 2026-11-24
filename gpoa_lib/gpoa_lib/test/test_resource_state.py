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

"""Private Source state preserves the first capture across lifecycle writes."""

import shutil
import textwrap
import unittest

from gpoa_lib.test import test_storage_writer_native as native


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class ResourceStateTests(unittest.TestCase):
    def run_program(self, program):
        native.StorageWriterNativeTests.run_program(self, '''
from pathlib import Path
from gpoa_lib.storage.resource_state import ResourceStateStore, StateUnavailable
store = ResourceStateStore('/tmp/private-state')
''' + textwrap.dedent(program))

    def test_metadata_updates_cannot_erase_or_replace_capture_fields(self):
        self.run_program('''
            original = {'enabled': False, 'files': [], 'count': 0, 'value': None}
            store.capture('source', 'repository', lambda: original)
            store.put('source', 'repository', {'operation': 'applied'})
            actual = store.records('source')['repository']
            assert actual['baseline'] == original
            assert actual['capture_status'] == 'saved'
            store.put('source', 'repository', {'baseline': 'replacement', 'capture_status': 'other'})
            actual = store.records('source')['repository']
            assert actual['baseline'] == original and actual['capture_status'] == 'saved'
        ''')

    def test_failed_capture_is_not_retried_after_lifecycle_updates(self):
        self.run_program('''
            def fail():
                raise OSError('private observation')
            first = store.capture('source', 'repository', fail)
            store.put('source', 'repository', {'operation': 'pending'})
            second = store.capture('source', 'repository', lambda: 'not an original')
            assert first['capture_status'] == second['capture_status'] == 'capture_failed'
            assert second['baseline'] is None
            assert second['operation'] == 'pending'
        ''')

    def test_read_only_records_do_not_create_storage(self):
        self.run_program('''
            assert store.records('source') == {}
            assert not Path('/tmp/private-state').exists()
        ''')

    def test_corrupt_private_database_is_not_an_empty_record_set(self):
        self.run_program('''
            store.capture('source', 'repository', lambda: 'original')
            store.path.write_bytes(b'not gvdb')
            try:
                store.records('source')
            except StateUnavailable:
                pass
            else:
                raise AssertionError('corrupt state was ignored')
        ''')
