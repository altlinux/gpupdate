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

import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from backend.samba_backend import effective_user_gpts, samba_backend


class LoopbackOrderTests(unittest.TestCase):
    def test_failed_over_discovery_never_publishes_rejected_membership_or_versions(self):
        from gpoa_lib.storage.dconf_registry import Dconf_registry
        from gpt.gpo_dconf_mapping import GpoInfoDconf
        for rejected_name in ('rejected-only', 'same-guid'):
            with self.subTest(rejected_name=rejected_name), TemporaryDirectory() as temporary, \
                    patch.object(Dconf_registry, 'global_registry_dict', {}), \
                    patch.object(Dconf_registry, '_gpo_name', set()), \
                    patch.object(Dconf_registry, '_gpt_read_flag', True), \
                    patch.object(Dconf_registry, 'get_info', return_value='machine.test'), \
                    patch.object(Dconf_registry, 'get_dictionary_from_dconf_file_db', return_value={}), \
                    patch.object(GpoInfoDconf, '_counter', 0), \
                    patch('backend.samba_backend.get_uid_by_username', return_value=1234), \
                    patch('backend.samba_backend.get_machine_name', return_value='host'):
                back = samba_backend.__new__(samba_backend)
                back._is_machine, back.username, back.sid = False, 'alice', 'fixture-sid'
                back.storage, back.strict_policy_retrieval = Dconf_registry, True
                back.get_policy_mode = lambda: 1
                rows = []
                for dc, name, version in (('dc-a', rejected_name, 1), ('dc-b', 'same-guid', 2)):
                    root = Path(temporary) / dc / name
                    (root / 'User').mkdir(parents=True)
                    rows.append(SimpleNamespace(name=name, display_name=name, version=version,
                        file_sys_path=('//' + dc + '/sysvol/machine.test/Policies/' + name).replace('/', chr(92)),
                        verified_path=str(root)))
                calls = []
                def acquire(*args, **kwargs):
                    calls.append(args[0])
                    if len(calls) > 1:
                        back.sambacreds.selected_dc = 'dc-b'
                    return [rows[0] if len(calls) == 1 else rows[1]]
                back.sambacreds = SimpleNamespace(selected_dc='dc-a', update_gpos=acquire,
                    strict_gpt_path=lambda row: row.verified_path)
                back.retrieve_and_store()
                self.assertEqual(calls, ['host', 'alice', 'host', 'alice'])
                published = [fields for key, fields in Dconf_registry.get_storage().items()
                             if key.startswith(Dconf_registry._GpoPriority + '/')]
                self.assertEqual([(row['name'], row['version'], row['correct_path']) for row in published],
                                 [('same-guid', '2', rows[1].verified_path)])

    def test_domain_origin_survives_preference_parsing_history_and_user_markers(self):
        from gpoa_lib.storage.dconf_registry import Dconf_registry
        from gpoa_lib.storage.gpp_state import GppStateManager, merge_applied_markers
        back = samba_backend.__new__(samba_backend)
        back._is_machine, back.username, back.sid = False, 'alice', 'fixture-sid'
        back.strict_policy_retrieval = True
        with TemporaryDirectory() as temporary, \
                patch.object(Dconf_registry, 'files', []), \
                patch.object(Dconf_registry, 'global_registry_dict', {}), \
                patch.object(Dconf_registry, '_gpo_name', set()), \
                patch.object(Dconf_registry, '_gpt_read_flag', True), \
                patch.object(Dconf_registry, 'get_info', return_value='machine.test'):
            policies = []
            for domain in ('machine.test', 'trusted.test'):
                root = Path(temporary) / domain / 'same-guid'
                preferences = root / 'User/Preferences/Files'
                preferences.mkdir(parents=True)
                (preferences / 'Files.xml').write_text(
                    '<Files><File uid="same-item" removePolicy="1"><Properties action="C" '
                    'fromPath="fixture-source" targetPath="/fixture/' + domain + '"/>'
                    '<Filters><FilterRunOnce/></Filters></File></Files>')
                row = SimpleNamespace(name='same-guid', display_name='Same GPO', version=1,
                    file_sys_path=('//dc/sysvol/' + domain + '/Policies/same-guid').replace('/', chr(92)))
                back.sambacreds = SimpleNamespace(update_gpos=lambda *args, **kwargs: [row],
                    strict_gpt_path=lambda row: str(root))
                policies.extend(back._get_gpts('alice'))
            for policy in effective_user_gpts([policies[0]], [policies[1]], 1):
                policy.merge_user(strict=True)
            own, trusted = Dconf_registry.files
            previous = dict(own, applied='own-stamp')
            Dconf_registry.global_registry_dict['Previous/Software/BaseALT/Policies/Preferences/alice'] = {
                'Files': [previous]}
            state = GppStateManager('alice')
            self.assertFalse(state.should_skip(dict(trusted), 'Files', trusted))
            self.assertTrue(state.should_skip(dict(own), 'Files', own))
            self.assertEqual(state.find_removed('Files', [dict(own), dict(trusted)]), [])
            self.assertIn(previous, state.find_removed('Files', [dict(trusted)]))
            state.mark_applied(dict(trusted), 'Files', trusted)
            expected = trusted.applied
            del trusted.applied
            merge_applied_markers(json.loads(json.dumps(state.applied_markers)))
            self.assertEqual(trusted.applied, expected)
            self.assertEqual(own.applied, 'own-stamp')

    def test_equal_guids_in_different_domains_remain_distinct_after_acquisition(self):
        back = samba_backend.__new__(samba_backend)
        back._is_machine, back.username, back.sid = False, 'fixture', 'fixture-sid'
        back.strict_policy_retrieval = True
        def acquire(domain, server, version):
            policy = SimpleNamespace(name='shared-guid', display_name='same name', version=version,
                file_sys_path=('//' + server + '/sysvol/' + domain + '/Policies/shared-guid').replace('/', chr(92)))
            back.sambacreds = SimpleNamespace(update_gpos=lambda *args, **kwargs: [policy],
                strict_gpt_path=lambda row: '/cache/' + server + '/' + domain + '/' + str(version))
            with patch('backend.samba_backend.Dconf_registry.get_info', return_value='machine.test'), \
                    patch('backend.samba_backend.gpt', side_effect=lambda path, user, info:
                       SimpleNamespace(path=path, gpo_info=info, set_name=lambda name: None)):
                return back._get_gpts('fixture')[0]
        user = acquire('trusted.test', 'trusted-dc', 1)
        computer = acquire('machine.test', 'machine-dc', 2)
        self.assertEqual(effective_user_gpts([user], [computer], 1), [user, computer])
        replica = acquire('machine.test', 'second-dc', 2)
        self.assertEqual(effective_user_gpts([computer], [replica], 1), [replica])
        newer = acquire('machine.test', 'second-dc', 3)
        with self.assertRaisesRegex(ValueError, 'Conflicting GPO versions'):
            effective_user_gpts([computer], [newer], 1)

    def test_shared_policy_keeps_later_precedence_without_duplicate_actions(self):
        a = SimpleNamespace(path='A', value=1)
        b = SimpleNamespace(path='B', value=2)
        for mode, expected in ((0, [a, b]), (1, [b, a]), (2, [a])):
            chain = effective_user_gpts([a, b], [a], mode)
            self.assertEqual(chain, expected)
            self.assertEqual(chain[-1].value, 2 if mode == 0 else 1)
            self.assertEqual(len(chain), len({p.path for p in chain}))

    def test_disjoint_chains_keep_normal_loopback_order(self):
        a, b = SimpleNamespace(path='A'), SimpleNamespace(path='B')
        self.assertEqual(effective_user_gpts([a], [b], 1), [a, b])
        self.assertEqual(effective_user_gpts([a], [b], 2), [b])

    def test_same_gpo_with_conflicting_versions_is_not_merged(self):
        def policy(path, version):
            return SimpleNamespace(path=path, gpo_info=SimpleNamespace(
                name='shared-guid', cache_source='example.test', version=version))
        with self.assertRaisesRegex(ValueError, 'Conflicting GPO versions'):
            effective_user_gpts([policy('v2', 2)], [policy('v1', 1)], 1)
        user, computer = policy('copy-a', 2), policy('copy-b', 2)
        self.assertEqual(effective_user_gpts([user], [computer], 1), [computer])
