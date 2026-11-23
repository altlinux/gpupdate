# SPDX-License-Identifier: GPL-3.0-or-later
"""One repository per GPO; independent, atomic contributions in native dconf."""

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
def load(rows, number=1, name='Same display name', domain='example.test', info=True, path='fixture.pol'):
    entries = []
    for location, field, value in rows:
        entry = preg.entry(); entry.keyname = location.replace('/', chr(92))
        entry.valuename = field; entry.type = 4 if type(value) is int else 1; entry.data = value
        entries.append(entry)
    policy = preg.file(); policy.entries = entries; policy.num_entries = len(entries)
    load_preg_dconf(ndr_unpack(preg.file, ndr_pack(policy)), path, name, None,
                    origin(number, domain) if info else None)
def form(url='https://repo.example.test/custom', vendor='example', directory='noarch'):
    return [(branch, 'Enabled', 1), (branch, 'URL', url), (branch, 'Vendor', vendor),
            (branch + '/Directories', directory, 'extra')]
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class SourceRepositoryPolicyTests(unittest.TestCase):
    run_program = native.StorageWriterNativeTests.run_program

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
load([(branch, 'Enabled', 1), (branch, 'URL', 'https://incomplete.example.test')], 1)
load(form('https://second.example.test'), 2)
higher = Dconf_registry.global_registry_dict[one]
second = Dconf_registry.global_registry_dict[two]
StorageWriter('policy').write({one: higher, two: second}).compile()
selected = RegistryProfileView(Dconf_registry).get_policy_data()
assert selected[one] == higher and selected[two] == second, selected
assert selected[one][SOURCE_REPOSITORY_VALUE][3:] == [''], selected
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
