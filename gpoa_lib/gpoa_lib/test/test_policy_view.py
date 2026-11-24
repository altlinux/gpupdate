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

"""Policy-only views use native dconf precedence, not dictionary overlays."""

import shutil
import textwrap
import unittest

from gpoa_lib.test import test_storage_writer_native as native


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class PolicyViewTests(unittest.TestCase):
    def run_program(self, program):
        native.StorageWriterNativeTests.run_program(self, '''
from pathlib import Path
from gpoa_lib.storage.registry_profile import read_policy_layers, RegistryPolicyView
from gpoa_lib.storage.dconf_registry import Dconf_registry
branch = 'Software/Example/Policy'
StorageWriter('policy').write({branch: {'same': 'machine', 'machine': 1}}).compile()
StorageWriter('policy1001').write({branch: {'same': 'user', 'user': 2}}).compile()
StorageWriter('policy1002').write({branch: {'foreign': 'must not leak'}}).compile()
StorageWriter('default').write({branch: {'default': 'must not leak'}}).compile()
StorageWriter('local').write({branch: {'local': 'must not leak'}}).compile()
StorageWriter('dirty_gpoa').write({branch: {'dirty': 'must not leak'}}).compile()
''' + textwrap.dedent(program))

    def test_machine_reads_only_machine_policy_without_a_system_profile(self):
        self.run_program('''
            assert read_policy_layers()[branch] == {'same': 'machine', 'machine': 1}
        ''')

    def test_user_has_both_policy_layers_and_no_other_uid_or_fallback(self):
        self.run_program('''
            actual = read_policy_layers(1001)[branch]
            assert actual == {'same': 'machine', 'machine': 1, 'user': 2}, actual
        ''')

    def test_native_locks_and_repeated_layers_override_ordinary_precedence(self):
        self.run_program('''
            StorageWriter('policy1001').write({'Locks/' + branch: {'same': 1}}).compile()
            assert read_policy_layers(1001)[branch]['same'] == 'user'
            StorageWriter('policy').write({'Locks/' + branch: {'same': 1}}).compile()
            assert read_policy_layers(1001)[branch]['same'] == 'machine'
        ''')

    def test_contextual_user_view_retains_a_distinct_machine_snapshot(self):
        self.run_program('''
            view = RegistryPolicyView(Dconf_registry, 1001, contextual=True)
            assert view.get_policy_data()[branch] == {'same': 'machine', 'machine': 1}
            assert view.get_policy_data(1001)[branch]['user'] == 2
            try:
                view.get_policy_data(1002)
            except ValueError:
                pass
            else:
                raise AssertionError('another UID was read')
        ''')

    def test_policy_arrays_and_objects_are_single_typed_entries(self):
        self.run_program('''
            Path('/etc/dconf/db/policy.d/types').write_text('[' + branch + ']\\n'
                "names=['one', 'two']\\nflags={'a': <true>}\\n")
            StorageWriter('policy').compile()
            view = RegistryPolicyView(Dconf_registry, contextual=True)
            values = {entry.valuename: entry.data for entry in view.filter_hklm_entries(branch)}
            assert values['names'] == ['one', 'two'], values
            assert values['flags'] == {'a': True}, values
        ''')

    def test_corrupt_policy_is_not_replaced_with_other_layers(self):
        self.run_program('''
            Path('/etc/dconf/db/policy').write_bytes(b'not gvdb')
            try:
                read_policy_layers(1001)
            except Exception:
                pass
            else:
                raise AssertionError('corrupt policy became empty')
        ''')
