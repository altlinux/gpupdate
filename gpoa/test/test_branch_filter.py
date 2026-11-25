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

"""Per-GPT filtering with binary Registry.pol and private dconf databases."""

from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import rpm
from samba.dcerpc import preg
from samba.ndr import ndr_pack

from gpoa_lib.storage import branch_filter as selector
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.test import test_storage_writer_native as native
from gpt.gpt import gpt


SETTINGS = 'Software/Example/BranchFixture'
IDENTIFIER = '{58CF5384-CCEF-45FC-A53C-4E2EEA82A661}'
RELEASE_READER = 'gpoa_lib.storage.registry_profile._read_file'


def binary_policy(root, scope, entries):
    path = Path(root) / scope / 'Registry.pol'
    path.parent.mkdir(parents=True, exist_ok=True)
    policy = preg.file()
    records = []
    for key, name, kind, value in entries:
        entry = preg.entry()
        entry.keyname, entry.valuename = key.replace('/', '\\'), name
        entry.type, entry.data = kind, value
        entry.size = 4 if kind == 4 else len(value.encode('utf-16-le')) + 2
        records.append(entry)
    policy.entries, policy.num_entries = records, len(records)
    path.write_bytes(ndr_pack(policy))
    return path


def filter_entries(*branches, enabled=1):
    yield selector.FILTER_KEY, 'Enabled', 4, enabled
    yield selector.BRANCH_LIST_KEY, '**delvals.', 1, ' '
    for index, branch in enumerate(branches, 1):
        yield selector.BRANCH_LIST_KEY, f'Branch{index}', 1, branch


def domain_policy(path):
    info = SimpleNamespace(counter=1, name=IDENTIFIER, display_name='Fixture',
                           cache_source='example.test', version=42)
    policy = gpt(str(path), 'fixture-user', info)
    policy.set_name('Fixture')
    return policy


class BranchFilterTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        Dconf_registry.reset()
        self.addCleanup(Dconf_registry.reset)

    def test_each_gpo_is_selected_before_merge_and_keeps_its_cached_files(self):
        lower = self.root / 'lower'
        high = self.root / 'high'
        binary_policy(lower, 'Machine', [(SETTINGS, 'Number', 4, 1)])
        entries = [*filter_entries('p11', 'Sisyphus'),
                   (SETTINGS, 'Number', 4, 2)]
        pol = binary_policy(high, 'Machine', entries)
        share = high / 'Machine/Preferences/NetworkShares/NetworkShares.xml'
        share.parent.mkdir(parents=True)
        share.write_text('''<NetworkShareSettings>
          <NetShare uid="{FIXTURE}" changed="2026-11-20 00:00:00">
            <Properties name="fixture" path="/var/tmp/fixture" action="C"/>
          </NetShare></NetworkShareSettings>''')
        before = (pol.read_bytes(), share.read_bytes())
        for branch, number, shares in (('p10', 1, []), ('p11', 2, ['fixture'])):
            with self.subTest(branch=branch):
                Dconf_registry.reset()
                detect = patch.object(selector, 'current_branch',
                                      return_value=branch)
                with detect:
                    gpt(str(lower)).merge_machine(strict=True)
                    domain_policy(high).merge_machine(strict=True)
                observed = Dconf_registry.get_storage()
                self.assertEqual(observed[SETTINGS], {'Number': number})
                self.assertNotIn(selector.FILTER_KEY, observed)
                self.assertNotIn(selector.BRANCH_LIST_KEY, observed)
                self.assertEqual([s.name for s in Dconf_registry.networkshares],
                                 shares)
                self.assertEqual((pol.read_bytes(), share.read_bytes()), before)

    def test_machine_filter_does_not_target_the_user_hive(self):
        binary_policy(self.root, 'Machine', [*filter_entries('p11'),
                                             (SETTINGS, 'Machine', 4, 1)])
        binary_policy(self.root, 'User', [*filter_entries('p10'),
                                          (SETTINGS, 'User', 4, 1)])
        with patch.object(selector, 'current_branch', return_value='p10'):
            domain_policy(self.root).merge_machine(strict=True)
            self.assertNotIn(SETTINGS, Dconf_registry.get_storage())
            Dconf_registry.reset()
            domain_policy(self.root).merge_user(strict=True)
            observed = Dconf_registry.get_storage()
            self.assertEqual(observed[SETTINGS], {'User': 1})

    def test_unconfigured_or_disabled_filter_does_not_need_os_metadata(self):
        for entries in ((), tuple(filter_entries('invalid', enabled=0))):
            binary_policy(self.root, 'Machine', [*entries,
                                                (SETTINGS, 'Number', 4, 1)])
            with patch.object(selector, 'current_branch') as detect:
                gpt(str(self.root)).merge_machine(strict=True)
                detect.assert_not_called()
            observed = Dconf_registry.get_storage()
            self.assertEqual(observed[SETTINGS], {'Number': 1})

    def test_invalid_filter_is_an_error_even_in_legacy_mode(self):
        for entries in (filter_entries(), filter_entries('stable'),
                        filter_entries('p11', enabled=2),
                        [*filter_entries('p11'),
                         (selector.BRANCH_LIST_KEY, 'BRANCH1', 1, 'p12')]):
            binary_policy(self.root, 'Machine', [*entries,
                                                (SETTINGS, 'Number', 4, 1)])
            with self.assertRaises(selector.BranchFilterError):
                gpt(str(self.root)).merge_machine()
            self.assertNotIn(SETTINGS, Dconf_registry.get_storage())

    def test_branch_uses_alt_identifier_not_the_product_version(self):
        packaged = b'ID=altlinux\nVERSION_ID=11.1\nALT_BRANCH_ID="p10"\n'
        with (patch(RELEASE_READER, side_effect=[b'VERSION_ID=12\n', packaged]),
              patch('platform.machine', return_value='x86_64'),
              patch('rpm.TransactionSet') as rpm_db):
            self.assertEqual(selector.current_branch(), 'p10')
            rpm_db.assert_not_called()
        with (patch(RELEASE_READER, return_value=b'VERSION_ID=11\n'),
              patch('platform.machine', return_value='x86_64'),
              patch('rpm.TransactionSet') as rpm_db):
            rpm_db.return_value.dbMatch.return_value = []
            with self.assertRaises(selector.BranchFilterError) as error:
                selector.current_branch()
            self.assertIn('ALT_BRANCH_ID', str(error.exception))
        with (patch(RELEASE_READER, return_value=packaged + b'ALT_BRANCH_ID=p11\n'),
              patch('rpm.TransactionSet') as rpm_db):
            with self.assertRaises(selector.BranchFilterError):
                selector.current_branch()
            rpm_db.assert_not_called()

    def test_release_metadata_and_installed_rpm_distinguish_alt_branches(self):
        for system_id, machine, package_arch, disttag, expected in (
                ('sisyphus', 'x86_64', 'x86_64', 'sisyphus+438060.100.3.1', 'sisyphus'),
                ('sisyphus', 'e2k', 'e2kv6', 'sisyphus_e2k+76070.100.1.1', 'sisyphus_e2k'),
                ('sisyphus', 'riscv64', 'riscv64', 'sisyphus_riscv64+147491.100.1.1',
                 'sisyphus_riscv64'),
                ('sisyphus', 'loongarch64', 'loongarch64', 'sisyphus_loongarch64+147493.100.1.1',
                 'sisyphus_loongarch64'),
                ('p11', 'x86_64', 'x86_64', 'p11+418689.100.2.1', 'p11'),
                ('p11', 'loongarch64', 'loongarch64', 'p11_loongarch64+128451.100.1.1',
                 'p11_loongarch64'),
                (None, 'x86_64', 'x86_64', 'p10+308150.100.4.1', 'p10'),
                (None, 'ppc64le', 'ppc64le', 'p9+254187.340.9.1', 'p9'),
                (None, 'aarch64', 'aarch64', 'c10f2+330532.100.1.1', 'c10f2'),
                (None, 'i686', 'i586', 'c9f2+270341.100.1.1', 'c9f2'),
                ('p12', 'x86_64', 'x86_64', None, 'p12')):
            release = 'ID=altlinux\nVERSION_ID=99\n'
            if system_id is not None:
                release += f'ALT_BRANCH_ID="{system_id}"\n'
            with (self.subTest(expected=expected),
                  patch(RELEASE_READER, return_value=release.encode()),
                  patch('platform.machine', return_value=machine),
                  patch('rpm.TransactionSet') as rpm_db):
                rpm_db.return_value.dbMatch.return_value = [
                    {'arch': package_arch.encode(),
                     'disttag': disttag.encode() if disttag is not None else None},
                ]
                self.assertEqual(selector.current_branch(), expected)
                if system_id != expected:
                    rpm_db.return_value.dbMatch.assert_called_once_with('name', 'rpm')

    def test_port_with_an_exact_os_release_id_does_not_need_rpm_db(self):
        with (patch(RELEASE_READER, return_value=b'ALT_BRANCH_ID=sisyphus_riscv64\n'),
              patch('platform.machine', return_value='riscv64'),
              patch('rpm.TransactionSet') as rpm_db):
            self.assertEqual(selector.current_branch(), 'sisyphus_riscv64')
            rpm_db.assert_not_called()

    def test_filter_never_guesses_the_branch_on_inconclusive_rpm_metadata(self):
        cases = (
            ('p10', 'e2kv4', [('e2k', '')]),
            (None, 'e2k', [('e2k', 'p10_e2k+123.1.1.1')]),
            ('sisyphus', 'e2k', [('e2k', 'sisyphus+123.1.1.1')]),
            ('p11', 'loongarch64', [('loongarch64', 'sisyphus_loongarch64+123.1.1.1')]),
            ('sisyphus', 'riscv64', [('loongarch64', 'sisyphus_riscv64+123.1.1.1')]),
            (None, 'x86_64', [('x86_64', 'p10')]),
            (None, 'x86_64', [('x86_64', 'p10+123.1.1.1'), ('i586', 'p9+456.1.1.1')]),
        )
        for system_id, machine, headers in cases:
            release = f'ALT_BRANCH_ID={system_id}\n'.encode() if system_id else b''
            with (self.subTest(system_id=system_id, machine=machine, headers=headers),
                  patch(RELEASE_READER, return_value=release),
                  patch('platform.machine', return_value=machine),
                  patch('rpm.TransactionSet') as rpm_db):
                rpm_db.return_value.dbMatch.return_value = [
                    {'arch': arch, 'disttag': tag} for arch, tag in headers
                ]
                with self.assertRaises(selector.BranchFilterError):
                    selector.current_branch()

    def test_unreadable_rpm_db_is_an_explicit_branch_error(self):
        with (patch(RELEASE_READER, side_effect=FileNotFoundError),
              patch('rpm.TransactionSet', side_effect=rpm.error('fixture failure'))):
            with self.assertRaisesRegex(selector.BranchFilterError, 'installed RPM'):
                selector.current_branch()

    def test_filter_accepts_exact_branch_names_and_future_platform_numbers(self):
        branches = ('sisyphus', 'sisyphus_e2k', 'sisyphus_riscv64', 'sisyphus_loongarch64',
                    'p11', 'p11_loongarch64', 'p10', 'p9', 'c10f2', 'c9f2',
                    'p12', 'p13_loongarch64', 'c11f1')
        for branch in branches:
            with self.subTest(branch=branch):
                Dconf_registry.reset()
                binary_policy(self.root, 'Machine', [*filter_entries(branch),
                                                     (SETTINGS, 'Number', 4, 2)])
                with patch.object(selector, 'current_branch', return_value=branch):
                    domain_policy(self.root).merge_machine(strict=True)
                    data = Dconf_registry._branch_filter_metadata
                    self.assertEqual(data[selector.SNAPSHOT], {'Branch': branch})
                    selector.check_cached_branch(data)
                self.assertEqual(Dconf_registry.get_storage()[SETTINGS], {'Number': 2})

    def test_filter_does_not_accept_p10_e2k(self):
        binary_policy(self.root, 'Machine', [*filter_entries('p10_e2k'),
                                             (SETTINGS, 'Number', 4, 2)])
        with self.assertRaisesRegex(selector.BranchFilterError, 'Invalid GPO branch'):
            domain_policy(self.root).merge_machine()
        with (patch(RELEASE_READER, return_value=b'ALT_BRANCH_ID=p10_e2k\n'),
              patch('rpm.TransactionSet') as rpm_db,
              self.assertRaisesRegex(selector.BranchFilterError, 'Invalid ALT_BRANCH_ID')):
            selector.current_branch()
        rpm_db.assert_not_called()

    def test_base_filter_and_cached_stamp_do_not_match_an_architecture_port(self):
        binary_policy(self.root, 'Machine', [*filter_entries('sisyphus'),
                                             (SETTINGS, 'Machine', 4, 1)])
        binary_policy(self.root, 'User', [*filter_entries('sisyphus_riscv64'),
                                          (SETTINGS, 'User', 4, 1)])
        with (patch(RELEASE_READER, return_value=b'ALT_BRANCH_ID=sisyphus\n'),
              patch('platform.machine', return_value='riscv64'),
              patch('rpm.TransactionSet') as rpm_db):
            rpm_db.return_value.dbMatch.return_value = [
                {'arch': 'riscv64', 'disttag': 'sisyphus_riscv64+147491.100.1.1'},
            ]
            with self.assertRaisesRegex(selector.BranchFilterError, 'another ALT branch'):
                selector.check_cached_branch({selector.SNAPSHOT: {'Branch': 'sisyphus'}})
            domain_policy(self.root).merge_machine(strict=True)
            self.assertNotIn(SETTINGS, Dconf_registry.get_storage())
            Dconf_registry.reset()
            domain_policy(self.root).merge_user(strict=True)
            self.assertEqual(Dconf_registry.get_storage()[SETTINGS], {'User': 1})

    def test_user_pass_refuses_stale_machine_policy_before_apply(self):
        from test.test_exit_propagation import load_script

        cli = load_script('gpoa')
        controller = cli.gpoa_controller.__new__(cli.gpoa_controller)
        controller.username = 'fixture-user'
        controller.is_machine, controller.noupdate = False, True
        controller._gpoa_controller__args = SimpleNamespace(dc=None)
        machine = self.root / 'policy'
        machine.touch()
        data = {selector.SNAPSHOT: {'Branch': 'sisyphus'}}
        with (patch.object(Dconf_registry, '_path_bin_system', str(machine)),
              patch.object(Dconf_registry, 'get_dictionary_from_dconf_file_db',
                           return_value=data),
              patch.object(cli, 'get_policy_uid', return_value=1007),
              patch.object(cli, 'is_root', return_value=True),
              patch.object(selector, 'current_branch', return_value='sisyphus_riscv64'),
              patch.object(controller, 'prepare_original_history') as prepare,
              patch.object(controller, 'start_frontend') as apply):
            with self.assertRaises(selector.BranchFilterError) as failure:
                controller.start_backend()
            message = str(failure.exception)
            self.assertIn('Machine policy is for another', message)
            prepare.assert_not_called()
            apply.assert_not_called()


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class NativeBranchFilterTests(unittest.TestCase):
    def test_diagnostics_and_cache_transition_are_isolated_by_uid(self):
        native.StorageWriterNativeTests.run_program(self, '''
            from pathlib import Path
            import sys
            from unittest.mock import patch
            import gpoa_lib
            from gpoa_lib.storage import branch_filter as selector
            from gpoa_lib.storage.dconf_registry import Dconf_registry
            from gpoa_lib.storage.registry_profile import RegistryProfileView
            source = Path(gpoa_lib.__file__).resolve().parents[2]
            sys.path[:0] = [str(source / 'gpoa'), str(source)]
            from backend import save_dconf, save_dconf_without_previous
            from gpt.cached import load_cached_policy
            from test.test_branch_filter import (SETTINGS, binary_policy,
                                                 domain_policy, filter_entries)

            Dconf_registry.reset()
            root = Path('/tmp/filtered-GPT')
            pol = binary_policy(root, 'User', [*filter_entries('p11'),
                                               (SETTINGS, 'Setting', 4, 7)])
            original_gpt = pol.read_bytes()
            StorageWriter('policy').write({SETTINGS: {'Machine': 5}}).compile()
            machine = Path('/etc/dconf/db/policy').read_bytes()
            uid = 1007
            StorageWriter('policy', uid=uid).write({
                SETTINGS: {'Retired': 3},
                selector.SNAPSHOT: {'Branch': 'p10'},
            }).compile()
            read = Dconf_registry.get_dictionary_from_dconf_file_db
            read(uid, save_dconf_db=True, strict=True)
            with patch.object(selector, 'current_branch', return_value='p10'):
                domain_policy(root).merge_user(strict=True)
                save_dconf('fixture-user', False, uid=uid, update_profile=False)
                observed = read(uid, strict=True)
                skipped = [entry for path, entry in observed.items()
                           if path.startswith(selector.SKIPPED_GPOS + '/')]
                assert skipped == [{'AllowedBranches': ['p11'], 'Version': '42',
                                    'Reason': 'branch-mismatch',
                                    'CurrentBranch': 'p10'}], skipped
                assert SETTINGS not in observed, observed
                assert observed.get('Previous/' + SETTINGS) == {'Retired': 3}
                assert not any(p.startswith('Previous/GPUpdate/')
                               for p in observed)
                visible = Dconf_registry.get_policy_data(uid)
                assert not any(p.startswith('GPUpdate/') for p in visible)
                load_cached_policy('fixture-user', uid, False)
                assert not any(p.startswith('GPUpdate/') for p in
                               Dconf_registry.get_storage())
            with patch.object(RegistryProfileView, '_read', return_value={}):
                view = RegistryProfileView(Dconf_registry, uid)
            visible = view.get_policy_data(uid)
            assert not any(p.startswith('GPUpdate/') for p in visible)
            with patch.object(selector, 'current_branch', return_value='p11'):
                try:
                    load_cached_policy('fixture-user', uid, False)
                except selector.BranchFilterError:
                    pass
                else:
                    raise AssertionError('Old branch cache was accepted')
                Dconf_registry.reset()
                read(uid, save_dconf_db=True, strict=True)
                domain_policy(root).merge_user(strict=True)
                save_dconf_without_previous('fixture-user', False, uid=uid,
                                            update_profile=False)
                observed = read(uid, strict=True)
                assert observed[SETTINGS] == {'Setting': 7}, observed
                assert not any(p.startswith(selector.SKIPPED_GPOS + '/')
                               for p in observed)
            assert Path('/etc/dconf/db/policy').read_bytes() == machine
            assert pol.read_bytes() == original_gpt
        ''')
