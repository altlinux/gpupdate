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

"""Independent, atomic Source contributions in native dconf."""

import shutil
import unittest

from gpoa_lib.test import test_storage_writer_native as native


BOOTSTRAP = '''
from types import SimpleNamespace
from uuid import UUID
from samba.dcerpc import preg
from samba.ndr import ndr_pack, ndr_unpack
from gpoa_lib.storage.dconf_registry import (Dconf_registry, load_preg_dconf,
    SOURCE_REPOSITORY_BRANCH, SOURCE_REPOSITORY_VALUE, SOURCE_REPOSITORY_FORMAT,
    source_repository_key)
branch = 'Software/BaseALT/Policies/Sources'
def origin(number=1, domain='example.test'):
    return SimpleNamespace(name=str(UUID(int=number)), cache_source=domain, counter=number)
def key(number=1, domain='example.test'):
    return source_repository_key(str(UUID(int=number)), domain)
one, two = key(1), key(2)
def compiled(fields):
    return {SOURCE_REPOSITORY_VALUE: [
        'invalid' if fields.get('Invalid') else SOURCE_REPOSITORY_FORMAT,
        str(fields.get('Enabled', '')), fields.get('URL', ''), fields.get('Vendor', ''),
        *fields.get('Directories', [])]}
def load(rows, number=1, name='Same display name', domain='example.test', info=True, path='fixture.pol',
         username=None):
    entries = []
    for location, field, value in rows:
        entry = preg.entry(); entry.keyname = location.replace('/', chr(92))
        entry.valuename = field; entry.type = 4 if type(value) is int else 1; entry.data = value
        entries.append(entry)
    policy = preg.file(); policy.entries = entries; policy.num_entries = len(entries)
    from pathlib import Path
    from gpoa_lib.util.preg import load_preg
    if Path(path).is_absolute():
        Path(path).write_bytes(ndr_pack(policy))
        parsed = load_preg(path)
    else:
        parsed = ndr_unpack(preg.file, ndr_pack(policy))
    load_preg_dconf(parsed, path, name, username,
                    origin(number, domain) if info else None)
def form(url='https://repo.example.test/custom', vendor='example', directory='noarch'):
    return [(branch, 'Enabled', 1), (branch, 'URL', url), (branch, 'Vendor', vendor),
            (branch + '/Directories', directory, 'extra')]
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class SourceRepositoryPolicyTests(unittest.TestCase):
    run_program = native.StorageWriterNativeTests.run_program

    def test_registry_pol_debug_does_not_copy_literal_apt_rows(self):
        self.run_program(BOOTSTRAP + '''
from unittest import TestCase
line = 'rpm [example] https://private-test.invalid/p11 noarch extra'
with TestCase().assertLogs(level='DEBUG') as captured:
    load([(branch, 'ListEnabled', 1), (branch + '/Entries', 'Entry1', line)],
         path='/tmp/source-list.pol')
assert any('Entry1' in message for message in captured.output), captured.output
assert all('private-test.invalid' not in message for message in captured.output), captured.output
assert Dconf_registry.global_registry_dict[one][SOURCE_REPOSITORY_VALUE] == ['3', '1', line]
''')

    def test_complete_apt_rows_keep_numeric_order_and_legacy_gpos_survive(self):
        self.run_program(BOOTSTRAP + '''
entries = branch + '/Entries'
first = 'rpm [first] https://first.example.test/p11 x86_64 classic'
second = 'rpm [second] https://other.example.test/p11 noarch extra'
third = 'rpm [third] https://third.example.test/p11 noarch extra'
load([(branch, 'ListEnabled', 1), (entries, '**delvals.', ' '),
      (entries, 'Entry10', third), (entries, 'Entry2', second),
      (entries, 'Entry1', first)], 1)
load(form('https://legacy.example.test'), 2)
StorageWriter('policy').write(Dconf_registry.global_registry_dict).compile()
data = StorageAdapter.from_dconf_db('policy').get_dict()
assert data[one] == {SOURCE_REPOSITORY_VALUE: ['3', '1', first, second, third]}, data
assert data[two][SOURCE_REPOSITORY_VALUE][:3] == ['2', '1', 'https://legacy.example.test']
assert entries not in data
''')

    def test_malformed_literal_records_do_not_fall_back_to_the_legacy_form(self):
        self.run_program(BOOTSTRAP + '''
entries = branch + '/Entries'
line = 'rpm [example] https://repo.example.test/p11 noarch extra'
for rows, expected in (
    ([(entries, 'Entry1', line), (entries, 'entry1', line)], 'invalid'),
    ([(entries, 'Entry1', 7)], 'invalid'),
    ([(entries, 'Entry65', line)], 'invalid'),
    ([(entries, 'EntryX', line)], 'invalid'),
    (form() + [(entries, 'Entry1', line)], 'mixed-formats'),
):
    Dconf_registry.reset()
    load([(branch, 'ListEnabled', 1), *rows])
    assert Dconf_registry.global_registry_dict[one][SOURCE_REPOSITORY_VALUE] == [expected]

Dconf_registry.reset()
load([(branch, 'ListEnabled', 1), (entries, 'Entry1', line), (entries, 'Entry2', 'x' * 4097)])
assert Dconf_registry.global_registry_dict[one][SOURCE_REPOSITORY_VALUE] == ['3', '1', line, '']
''')

    def test_different_gpos_with_identical_display_names_both_survive(self):
        self.run_program(BOOTSTRAP + '''
load(form('https://first.example.test', 'first', 'x86_64'), 1)
load(form('https://second.example.test:8443/custom', 'second', 'aarch64'), 2)
data = Dconf_registry.global_registry_dict
assert data[one] == compiled({'Enabled': 1, 'URL': 'https://first.example.test',
                              'Vendor': 'first', 'Directories': ['x86_64', 'extra']}), data
assert data[two] == compiled({'Enabled': 1, 'URL': 'https://second.example.test:8443/custom',
                              'Vendor': 'second', 'Directories': ['aarch64', 'extra']}), data
assert branch not in data and branch + '/Directories' not in data
StorageWriter('policy').write(data).compile()
assert StorageAdapter.from_dconf_db('policy').get_dict()[one] == data[one]
assert Dconf_registry.get_dictionary_from_dconf_file_db(strict=True)[two] == data[two]
''')

    def test_edit_rename_or_link_order_changes_replace_only_the_same_gpo(self):
        self.run_program(BOOTSTRAP + '''
load(form(), 1, name='Before', path='old-cache/Registry.pol')
load(form('https://second.example.test'), 2)
load([(branch.upper(), 'Enabled', 1), (branch, 'URL', 'https://changed.example.test'),
      (branch, 'Vendor', 'changed'), (branch + '/Directories', 'aarch64', 'extra')],
     1, name='Renamed', path='new-cache/Registry.pol')
data = Dconf_registry.global_registry_dict
assert data[one] == compiled({'Enabled': 1, 'URL': 'https://changed.example.test',
                              'Vendor': 'changed', 'Directories': ['aarch64', 'extra']}), data
assert two in data
assert data['Source/' + one][SOURCE_REPOSITORY_VALUE].policy_name == 'Renamed'
assert len([path for path in data if path.startswith(SOURCE_REPOSITORY_BRANCH + '/')]) == 2
''')

    def test_disabled_incomplete_and_removed_gpos_do_not_change_other_contributions(self):
        self.run_program(BOOTSTRAP + '''
for rows, expected in (
    ([(branch, 'Enabled', 1)], {'Enabled': 1}),
    ([(branch, 'Enabled', 0)], {'Enabled': 0}),
    ([(branch, 'URL', 'https://incomplete.example.test')], {'URL': 'https://incomplete.example.test'}),
    ([(branch + '/Directories', '**delvals.', ' ')], None),
    ([(branch, '**del.URL', ' ')], None),
    ([(branch, 'Enabled', 0), (branch, '**del.URL', ' '),
      (branch + '/Directories', '**del.x86_64', ' ')], {'Enabled': 0}),
):
    Dconf_registry.reset(); load(form(), 1); load(form('https://second.example.test'), 2)
    other = Dconf_registry.global_registry_dict[two]
    load(rows, 1)
    data = Dconf_registry.global_registry_dict
    if expected is None:
        assert one not in data and 'Source/' + one not in data, data
    else:
        assert data[one] == compiled(expected), data
    assert data[two] == other
Dconf_registry.reset(); load(form('https://second.example.test'), 2)
load([(branch, '**del.URL', ' ')], 1)
assert one not in Dconf_registry.global_registry_dict and two in Dconf_registry.global_registry_dict
''')

    def test_literal_directory_pairs_and_legacy_lists_remain_independent(self):
        self.run_program(BOOTSTRAP + '''
rows = [('noarch', 'noarch'), ('custom/subdir', 'one two'),
        ('%oneslash%', 'extra'), ('1c', 'компонент')]
other = 'Software/Example/Legacy'
load([(branch, 'Enabled', 1), (branch, 'Vendor', 'Vendor'),
      (branch, 'URL', "https://repo.example.test/a'b"),
      (branch + '/Directories', '**delvals.', ' '), (other, 'old', 'old')] +
     [(branch + '/Directories', name, value) for name, value in rows], 1)
load([(branch, 'Enabled', 0), (other, 'new', 'new')], 2)
data = Dconf_registry.global_registry_dict
assert data[one][SOURCE_REPOSITORY_VALUE] == [SOURCE_REPOSITORY_FORMAT, '1',
    "https://repo.example.test/a'b", 'Vendor', *[part for row in rows for part in row]], data
assert set(data['Software/Example']['Legacy']) == {'old', 'new'}
StorageWriter('policy').write(data).compile()
assert StorageAdapter.from_dconf_db('policy').get_dict()[one] == data[one]
''')

    def test_invalid_source_fields_do_not_abort_independent_policy_transport(self):
        self.run_program(BOOTSTRAP + '''
for rows in (
    [(branch, 'Enabled', 0), (branch, 'Vendor', 7)],
    [(branch, 'Enabled', 0), (branch + '/Other', 'name', 'value')],
    [(branch, 'Enabled', 0), (branch, 'Unknown', 'secret')],
    [(branch, 'Enabled', 1), (branch + '/Directories', 'noarch', 1)],
    [(branch, 'Enabled', 1), (branch, 'Vendor', 'first'), (branch, 'vendor', 'second')],
    [(branch + '/Repository01', 'Enabled', 1)],
):
    Dconf_registry.reset(); load(rows + [('Software/Example/Independent', 'Keep', 1)])
    assert Dconf_registry.global_registry_dict[one][SOURCE_REPOSITORY_VALUE][0] == 'invalid'
    assert Dconf_registry.global_registry_dict['Software/Example/Independent']['Keep'] == 1
''')

    def test_identity_uses_domain_and_guid_not_display_name_or_cache_path(self):
        self.run_program(BOOTSTRAP + '''
load(form(), 1, domain='first.test')
load(form('https://second.example.test'), 1, domain='second.test')
assert key(1, 'FIRST.TEST') == key(1, 'first.test')
assert key(1, 'first.test') != key(1, 'second.test')
data = Dconf_registry.global_registry_dict
assert key(1, 'first.test') in data and key(1, 'second.test') in data
assert source_repository_key('not-a-guid', 'first.test') is None
''')

    def test_legacy_source_list_is_an_error_record_not_a_missing_contribution(self):
        self.run_program(BOOTSTRAP + '''
load(form(), 1); load(form('https://second.example.test'), 2)
other = Dconf_registry.global_registry_dict[two]
entry = preg.entry(); entry.keyname = branch.replace('/', chr(92))
entry.valuename = 'SourceList'; entry.type = 7
entry.data = ('rpm [example] https://repo.example.test noarch extra\\0\\0').encode('utf-16-le')
entry.size = len(entry.data)
policy = preg.file(); policy.entries = [entry]; policy.num_entries = 1
load_preg_dconf(ndr_unpack(preg.file, ndr_pack(policy)), 'legacy.pol', 'Legacy Source', None, origin(1))
data = Dconf_registry.global_registry_dict
assert data[one][SOURCE_REPOSITORY_VALUE][0] == 'invalid'
assert data[two] == other and branch not in data
''')

    def test_unknown_origin_is_an_error_record_but_local_policy_has_a_stable_identity(self):
        self.run_program(BOOTSTRAP + '''
load(form(), info=False)
data = Dconf_registry.global_registry_dict
unknown = [path for path in data if path.startswith(SOURCE_REPOSITORY_BRANCH + '/invalid-')]
assert len(unknown) == 1 and data[unknown[0]][SOURCE_REPOSITORY_VALUE][0] == 'invalid'
Dconf_registry.reset(); load(form(), name='Local Policy', info=False)
assert SOURCE_REPOSITORY_BRANCH + '/local' in Dconf_registry.global_registry_dict
''')

    def test_native_profile_fallback_and_locks_select_whole_gpo_records(self):
        self.run_program(BOOTSTRAP + '''
from pathlib import Path
from gpoa_lib.storage.registry_profile import RegistryProfileView
Path('/etc/dconf/profile/system').write_text('system-db:policy\\nsystem-db:default\\n')
load(form('https://lower.example.test', 'lower'), 1)
lower = Dconf_registry.global_registry_dict[one]
StorageWriter('default').write({one: lower}).compile()
Dconf_registry.reset()
load([(branch, 'ListEnabled', 1), (branch + '/Entries', '**delvals.', ' ')], 1)
load(form('https://second.example.test'), 2)
higher = Dconf_registry.global_registry_dict[one]
second = Dconf_registry.global_registry_dict[two]
StorageWriter('policy').write({one: higher, two: second}).compile()
selected = RegistryProfileView(Dconf_registry).get_policy_data()
assert selected[one] == higher and selected[two] == second, selected
assert selected[one][SOURCE_REPOSITORY_VALUE] == ['3', '1'], selected
StorageWriter('default').write({'Locks/' + one: {SOURCE_REPOSITORY_VALUE: 1}}).compile()
selected = RegistryProfileView(Dconf_registry).get_policy_data()
assert selected[one] == lower and selected[two] == second, selected
''')

    def test_vendor_lists_keep_origins_and_are_replaced_as_whole_values(self):
        self.run_program(BOOTSTRAP + '''
from pathlib import Path
from gpoa_lib.storage.dconf_registry import APT_VENDORS_BRANCH, APT_VENDORS_VALUE
from gpoa_lib.storage.registry_profile import RegistryProfileView
root = APT_VENDORS_BRANCH
rows = root + '/Definitions'
def location(number):
    return root + '/ByPolicy/' + key(number).rsplit('/', 1)[1]
load([(root, 'Enabled', 1), (rows, '**delvals.', ' '),
      (rows, 'shared', 'A' * 40), (rows, 'only-lower', 'B' * 40)])
lower = Dconf_registry.global_registry_dict[location(1)]
StorageWriter('default').write({location(1): lower}).compile()
Path('/etc/dconf/profile/system').write_text('system-db:policy\\nsystem-db:default\\n')
Dconf_registry.reset()
load([(root, 'Enabled', 1), (rows, 'shared', 'C' * 40)], 1)
load([(root, 'Enabled', 1), (rows, 'shared', 'D' * 40)], 2)
load([(root, 'Enabled', 1), (rows, 'bad-type', 3)], 3)
data = Dconf_registry.global_registry_dict
assert data[location(1)][APT_VENDORS_VALUE] == ['1', '1', 'shared', 'C' * 40]
assert data[location(2)][APT_VENDORS_VALUE] == ['1', '1', 'shared', 'D' * 40]
assert data[location(3)][APT_VENDORS_VALUE][0] == 'invalid'
assert root not in data and rows not in data
StorageWriter('policy').write(data).compile()
values = RegistryProfileView(Dconf_registry).get_policy_data()
assert values[location(1)] == data[location(1)]
StorageWriter('default').write({'Locks/' + location(1): {APT_VENDORS_VALUE: 1}}).compile()
values = RegistryProfileView(Dconf_registry).get_policy_data()
assert values[location(1)] == lower and values[location(2)] == data[location(2)]
''')

    def test_protocol_policy_uses_only_the_winning_gpo_list(self):
        self.run_program(BOOTSTRAP + '''
root = 'Software/BaseALT/Policies/APTTransport'
rows = root + '/Protocols'
load([(root, 'Enabled', 1), (rows, '**delvals.', ' '),
      (rows, 'Protocol1', 'http'), (rows, 'Protocol2', 'ftp')], 1)
load([(root, 'Enabled', 1), (rows, '**delvals.', ' '), (rows, 'Protocol1', 'rsync')], 2)
StorageWriter('policy').write(Dconf_registry.global_registry_dict).compile()
data = StorageAdapter.from_dconf_db('policy').get_dict()
assert data[root] == {'ProtocolParameters': ['1', '1', 'rsync']}, data
assert rows not in data

load([(root, 'Enabled', 0), (rows, '**del.Protocol1', ' ')], 3)
load([(rows, '**delvals.', ' ')], 4)  # Not Configured does not override Disabled.
assert Dconf_registry.global_registry_dict[root] == {'ProtocolParameters': ['1', '0']}
load([(rows, 'Protocol1', 'ftp')], 5)
assert Dconf_registry.global_registry_dict[root] == {'ProtocolParameters': ['invalid']}
''')

    def test_bad_protocol_lists_fail_closed_without_interrupting_other_transport(self):
        self.run_program(BOOTSTRAP + '''
root = 'Software/BaseALT/Policies/APTTransport'
rows = root + '/Protocols'
for fields in (
    [(root, 'Enabled', 1)],
    [(root, 'Enabled', '1'), (rows, 'Protocol1', 'http')],
    [(root, 'Enabled', 2)],
    [(root, 'Enabled', 1), (root, 'enabled', 0)],
    [(root, 'Enabled', 1), (rows, 'Protocol1', 'http'), (rows, 'protocol1', 'ftp')],
    [(root, 'Enabled', 1), (rows, 'Protocol1', 'http'), (rows, 'Protocol2', 'http')],
    [(root, 'Enabled', 1), (rows, 'Protocol1', 'ssh')],
    [(root, 'Enabled', 1), (rows, 'Protocol1', 'HTTP')],
    [(root, 'Enabled', 1), (rows, 'Protocol1', 1)],
    [(root, 'Enabled', 1), (rows, 'Protocol4', 'http')],
    [(root, 'Enabled', 1), (root + '/Other', 'Protocol1', 'http')],
):
    Dconf_registry.reset()
    load([(root, 'Enabled', 1), (rows, 'Protocol1', 'http')], 1)
    load([*fields, ('Software/Example/Independent', 'Keep', 1)], 2)
    assert Dconf_registry.global_registry_dict[root] == {'ProtocolParameters': ['invalid']}
    assert Dconf_registry.global_registry_dict['Software/Example/Independent']['Keep'] == 1
    StorageWriter('policy').clear().write(Dconf_registry.global_registry_dict).compile()
    assert StorageAdapter.from_dconf_db('policy').get_dict()[root] == {'ProtocolParameters': ['invalid']}

Dconf_registry.reset()
load([(root, 'Enabled', 1), (rows, 'Protocol1', 'http')], username='fixture-user')
assert root not in Dconf_registry.global_registry_dict
assert rows not in Dconf_registry.global_registry_dict
''')

    def test_native_profile_protocol_fallback_and_locks_select_a_whole_list(self):
        self.run_program(BOOTSTRAP + '''
from pathlib import Path
from gpoa_lib.storage.registry_profile import RegistryProfileView
root = 'Software/BaseALT/Policies/APTTransport'
value = 'ProtocolParameters'
rows = root + '/Protocols'
Path('/etc/dconf/profile/system').write_text('system-db:policy\\nsystem-db:default\\n')
load([(root, 'Enabled', 1), (rows, 'Protocol1', 'http'), (rows, 'Protocol2', 'ftp')], 1)
lower = Dconf_registry.global_registry_dict[root]
StorageWriter('default').write({root: lower}).compile()
Dconf_registry.reset()
load([(root, 'Enabled', 1), (rows, 'Protocol1', 'rsync')], 2)
StorageWriter('policy').write(Dconf_registry.global_registry_dict).compile()
assert RegistryProfileView(Dconf_registry).get_policy_data()[root][value] == ['1', '1', 'rsync']
StorageWriter('default').write({'Locks/' + root: {value: 1}}).compile()
assert RegistryProfileView(Dconf_registry).get_policy_data()[root] == lower
''')
