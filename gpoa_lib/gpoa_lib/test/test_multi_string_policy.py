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

"""Binary REG_MULTI_SZ entries keep their item boundaries through native dconf."""

import shutil
import unittest

from gpoa_lib.test import test_storage_writer_native as native


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class MultiStringPolicyTests(unittest.TestCase):
    run_program = native.StorageWriterNativeTests.run_program

    def test_strict_compile_preserves_live_sources_locks_and_database_on_diagnostics(self):
        self.run_program('''
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch
from gpoa_lib.storage.dconf_registry import create_dconf_ini_file
branch = 'Software/Example/Policy'
for uid in (None, 1001):
    suffix = '' if uid is None else str(uid)
    db = Path('/etc/dconf/db/policy' + suffix)
    directory = db.with_suffix('.d')
    ini = directory / (db.name + '.ini')
    lock = directory / 'locks' / (directory.name + '.pol')
    old = {branch: {'Old': 1}, 'Locks/' + branch: {'Old': 1}}
    create_dconf_ini_file(str(ini), old, uid, strict=True)
    foreign = directory / 'administrator.ini'
    foreign.write_text('[Software/Example/Manual]\\nKey=1\\n')
    paths = (db, ini, lock, foreign)
    before = [path.read_bytes() for path in paths]
    updated = {branch: {'New': 2}, 'Locks/' + branch: {'New': 1}}
    with patch('gpoa_lib.storage.policy_publication.subprocess.run',
               return_value=CompletedProcess([], 0, b'', b'compiler diagnostic')):
        try:
            create_dconf_ini_file(str(ini), updated, uid, strict=True)
        except RuntimeError:
            pass
        else:
            raise AssertionError('dconf diagnostic was ignored')
    assert [path.read_bytes() for path in paths] == before
    create_dconf_ini_file(str(ini), updated, uid, strict=True)
    result = StorageAdapter.from_dconf_path(db).get_dict()
    assert result[branch] == {'New': 2}, result
    assert result['Software/Example/Manual'] == {'Key': 1}, result
    assert lock.read_text() == '/Software/Example/Policy/New\\n'
    assert foreign.read_bytes() == before[-1]
''')

    def test_binary_registry_policy_round_trip_preserves_each_source_line(self):
        self.run_program('''
from pathlib import Path
from samba.dcerpc import preg
from samba.ndr import ndr_pack, ndr_unpack
from gpoa_lib.storage.dconf_registry import Dconf_registry, load_preg_dconf, create_dconf_ini_file
branch = 'Software/Example/MultiString'
lines = ['rpm [example] https://repo.example.test/custom x86_64 extra',
         'rpm [example] https://repo.example.test/custom noarch extra']
entry = preg.entry()
entry.keyname = branch.replace('/', chr(92))
entry.valuename = 'SourceList'
entry.type = 7
entry.data = ('\\0'.join(lines) + '\\0\\0').encode('utf-16-le')
entry.size = len(entry.data)
policy = preg.file(); policy.entries = [entry]; policy.num_entries = 1
parsed = ndr_unpack(preg.file, ndr_pack(policy))
load_preg_dconf(parsed, 'fixture.pol', 'fixture-policy', None, None)
data = Dconf_registry.global_registry_dict[branch]
assert data['SourceList'] == lines, data
directory = Path('/etc/dconf/db/policy.d'); directory.mkdir()
create_dconf_ini_file(str(directory / 'policy.ini'), {branch: data}, strict=True)
selected = StorageAdapter.from_dconf_db('policy').get_dict()
assert selected[branch]['SourceList'] == lines, selected
assert Dconf_registry.get_dictionary_from_dconf_file_db(strict=True)[branch]['SourceList'] == lines
''')

    def test_reopened_writer_preserves_empty_arrays_and_independent_scalar_types(self):
        self.run_program('''
from gpoa_lib import Dconf_registry
branch = 'Software/Example/Arrays'
expected = {'empty': [], 'lines': ['first', 'second, # quoted', 'кириллица'],
            'text': '007', 'number': 7}
StorageWriter('arrays').write({branch: expected}).compile()
StorageWriter('arrays').write_keys({branch + '/temporary': 'remove'}).compile()
StorageWriter('arrays').delete_keys([branch + '/temporary']).compile()
assert StorageAdapter.from_dconf_db('arrays').get_dict() == {branch: expected}
assert Dconf_registry.get_dictionary_from_dconf_file_db(
    path_bin='/etc/dconf/db/arrays', strict=True) == {branch: expected}
''')

    def test_empty_and_single_terminator_registry_arrays_remain_supported(self):
        self.run_program('''
from samba.dcerpc import preg
from samba.ndr import ndr_pack, ndr_unpack
from gpoa_lib.storage.dconf_registry import Dconf_registry, load_preg_dconf
for text, expected in (('', []), ('\\0', []), ('\\0\\0', []),
                       ('first\\0second\\0', ['first', 'second'])):
    entry = preg.entry(); entry.keyname = 'Software\\\\Example'
    entry.valuename = 'List'; entry.type = 7
    entry.data = text.encode('utf-16-le'); entry.size = len(entry.data)
    policy = preg.file(); policy.entries = [entry]; policy.num_entries = 1
    load_preg_dconf(ndr_unpack(preg.file, ndr_pack(policy)), 'array.pol', 'array', None, None)
    actual = Dconf_registry.global_registry_dict['Software/Example']['List']
    assert actual == expected, (repr(text), actual, expected)
''')

    def test_malformed_binary_multi_string_is_rejected_before_publication(self):
        self.run_program('''
from samba.dcerpc import preg
from samba.ndr import ndr_pack, ndr_unpack
from gpoa_lib.storage.dconf_registry import load_preg_dconf
for data in (b'\\x00', b'\\x00\\xd8\\x00\\x00\\x00\\x00', 'unterminated'.encode('utf-16-le')):
    entry = preg.entry(); entry.keyname = 'Software\\\\Example'
    entry.valuename = 'List'; entry.type = 7; entry.data = data; entry.size = len(data)
    policy = preg.file(); policy.entries = [entry]; policy.num_entries = 1
    try:
        load_preg_dconf(ndr_unpack(preg.file, ndr_pack(policy)), 'bad.pol', 'bad', None, None)
    except (ValueError, UnicodeError):
        pass
    else:
        raise AssertionError('malformed REG_MULTI_SZ was accepted')
''')

    def test_higher_priority_array_replaces_the_whole_value_including_empty(self):
        self.run_program('''
from samba.dcerpc import preg
from samba.ndr import ndr_pack, ndr_unpack
from gpoa_lib.storage.dconf_registry import Dconf_registry, load_preg_dconf
branch = 'Software/Example'
for values in (['obsolete', 'another'], ['second', 'first', 'second'], [], ['final']):
    entry = preg.entry(); entry.keyname = 'Software\\\\Example'
    entry.valuename = 'List'; entry.type = 7
    entry.data = ('\\0'.join(values) + '\\0\\0').encode('utf-16-le')
    entry.size = len(entry.data)
    policy = preg.file(); policy.entries = [entry]; policy.num_entries = 1
    load_preg_dconf(ndr_unpack(preg.file, ndr_pack(policy)), 'array.pol', 'higher', None, None)
    actual = Dconf_registry.global_registry_dict[branch]['List']
    assert actual == values, (actual, values)
''')

    def test_existing_mozilla_multiline_json_policy_keeps_its_object_value(self):
        self.run_program('''
from samba.dcerpc import preg
from samba.ndr import ndr_pack, ndr_unpack
from gpoa_lib.storage.dconf_registry import Dconf_registry, load_preg_dconf, create_dconf_ini_file
from gpoa_lib.storage.registry_profile import RegistryPolicyView
from gpoa_lib.frontend.firefox_applier import create_dict
from pathlib import Path
branch = 'Software/Policies/Mozilla/Firefox'
entry = preg.entry(); entry.keyname = branch.replace('/', chr(92))
entry.valuename = 'ExtensionSettings'; entry.type = 7
entry.data = ('{\\0"*": {"installation_mode": "blocked"}\\0}\\0\\0').encode('utf-16-le')
entry.size = len(entry.data)
policy = preg.file(); policy.entries = [entry]; policy.num_entries = 1
load_preg_dconf(ndr_unpack(preg.file, ndr_pack(policy)), 'firefox.pol', 'firefox', None, None)
expected = {'policies': {'ExtensionSettings': {'*': {'installation_mode': 'blocked'}}}}
assert create_dict(Dconf_registry.filter_hklm_entries(branch), branch) == expected
directory = Path('/etc/dconf/db/policy.d'); directory.mkdir()
create_dconf_ini_file(str(directory/'policy.ini'),
                      {branch: Dconf_registry.global_registry_dict[branch]}, strict=True)
view = RegistryPolicyView(Dconf_registry, contextual=True)
result = create_dict(view.filter_hklm_entries(branch), branch)
assert result == expected, result
''')
