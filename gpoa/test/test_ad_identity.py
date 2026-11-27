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

from types import SimpleNamespace
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import ldb
from samba.dcerpc import security
from samba.ndr import ndr_pack

from gpoa_lib.util import sid
from util.windows import smbcreds


DOMAIN_SID = 'S-1-5-21-1-2-3'
USER_SID = DOMAIN_SID + '-1007'
TRUSTED_DOMAIN_SID = 'S-1-5-21-4-5-6'
TRUSTED_USER_SID = TRUSTED_DOMAIN_SID + '-1007'


class UserPolicyIdentityTests(unittest.TestCase):
    def setUp(self):
        self.lp = Mock(configfile=None)
        self.lp.get.return_value = 'EXAMPLE.TEST'

        def options(obj, *args):
            obj.lp = self.lp

        self.enterContext(patch('util.windows.smbopts.__init__', options))
        self.enterContext(patch('util.windows.Credentials'))
        self.lookup = self.enterContext(patch('util.windows.lookup_dc'))
        self.lookup.side_effect = lambda lp, server=None, **kw: {
            'server': server, 'domain': 'example.test'}
        self.samdb = Mock()
        self.samdb.get_domain_sid.return_value = DOMAIN_SID
        self.samdb.domain_dn.return_value = 'DC=example,DC=test'
        self.samdb.search.return_value = [{
            'sAMAccountName': [b'account-name'],
            'objectSid': [ndr_pack(security.dom_sid(USER_SID))],
        }]
        scanner = SimpleNamespace(samdb=self.samdb,
                                  select_site_servers=lambda: [],
                                  select_all_servers=lambda: [],
                                  select_pdc_emulator_server=lambda: 'pdc.example.test')
        self.scanner = self.enterContext(patch(
            'util.windows.SiteDomainScanner', return_value=scanner))
        self.enterContext(patch('util.windows.check_scroll_enabled', return_value=False))
        self.info = {'machine_name': 'HOST$'}
        registry = self.enterContext(patch('util.windows.Dconf_registry'))
        self.registry = registry
        registry.get_info.side_effect = self.info.get
        registry.set_info.side_effect = lambda key, value: self.info.update({key: value})
        self.read_dconf = registry.get_dictionary_from_dconf_file_db
        self.read_dconf.return_value = {}
        self.uid = self.enterContext(patch('util.windows.get_uid_by_username', return_value=1007))
        self.ads = self.enterContext(patch('util.windows.samba.gpo.ADS_STRUCT'))
        self.ads.return_value.connect.return_value = True
        self.ads.return_value.get_gpo_list.return_value = []
        self.refresh = self.enterContext(patch('util.windows.check_refresh_gpo_list'))
        self.idmap = self.enterContext(patch.object(sid.pysss_nss_idmap, 'getsidbyname'))
        self.idmap.side_effect = lambda name: {name: {'sid': USER_SID}}
        self.wbinfo = self.enterContext(patch.object(
            sid.subprocess, 'check_output', side_effect=AssertionError('unexpected wbinfo')))
        self.enterContext(patch('util.windows.log'))

    def credentials(self, *servers, fallback='none'):
        return smbcreds(dc_list=servers or ('first.example.test',), dc_fallback=fallback)

    def test_qualified_names_use_sid_resolved_sam_and_keep_nss_name(self):
        credentials = self.credentials()
        for username in ('user', r'EXAMPLE\user', r'EXAMPLE.TEST\user',
                         'different-upn@example.test'):
            with self.subTest(username=username):
                self.ads.return_value.get_gpo_list.reset_mock()
                self.uid.reset_mock()
                self.assertEqual(credentials.update_gpos(username), [])
                self.ads.return_value.get_gpo_list.assert_called_once_with('account-name')
                self.uid.assert_called_once_with(username)
                self.read_dconf.assert_called_with(1007, save_dconf_db=True)
                self.assertEqual(self.refresh.call_args.args[0], 'first.example.test')
        self.assertEqual(self.lookup.call_count, 1, 'identity lookup must reuse the selected DC')
        self.wbinfo.assert_not_called()

    def test_stale_trust_metadata_does_not_select_the_sysvol_controller(self):
        self.info.update(trust=True, pdc_dns_name=None)
        credentials = self.credentials()
        self.assertEqual(credentials.update_gpos(r'EXAMPLE\user'), [])
        self.refresh.assert_called_once_with(
            'first.example.test', credentials.lp, credentials.creds, [])

    def test_own_domain_sid_prevents_redirection_even_when_trusted_policies_are_enabled(self):
        self.info.update(trust=True, pdc_dns_name='stale.other.test')
        self.read_dconf.return_value = {
            'Software/BaseALT/Policies/GPUpdate': {'AllowTrustUserPolicy': True}}
        with patch('util.windows.with_privileges') as privileges:
            credentials = self.credentials()
            self.assertEqual(credentials.update_gpos('login@alternate-upn.test'), [])
        privileges.assert_not_called()
        self.ads.return_value.get_gpo_list.assert_called_once_with('account-name')
        self.assertEqual(self.refresh.call_args.args[0], 'first.example.test')

    def test_disabled_trusted_policy_never_queries_a_same_named_local_account(self):
        self.idmap.side_effect = lambda name: {name: {'sid': TRUSTED_USER_SID}}
        with patch('util.windows.with_privileges') as privileges:
            credentials = self.credentials()
            self.assertEqual(credentials.update_gpos(r'TRUSTED\user'), [])
        self.ads.assert_not_called()
        self.samdb.search.assert_not_called()
        self.refresh.assert_not_called()
        privileges.assert_not_called()

    def test_backend_reuses_its_sid_and_keeps_the_full_user_name(self):
        from backend.samba_backend import samba_backend

        username = r'EXAMPLE\user'
        self.lp.get.side_effect = lambda key: (
            '/fixture-cache' if key == 'cache directory' else 'EXAMPLE.TEST')
        self.idmap.side_effect = lambda name: {name: {'sid': (
            DOMAIN_SID + '-1001' if name.endswith('$') else USER_SID)}}
        storage = Mock()
        storage.get_info.return_value = 'example.test'
        storage.get_key_value.return_value = None
        with patch('backend.samba_backend.machine_kinit', return_value=True), \
                patch('backend.samba_backend.machine_kdestroy'), \
                patch('backend.samba_backend.registry_factory', return_value=storage), \
                patch('backend.samba_backend.Dconf_registry', self.registry), \
                patch('backend.samba_backend.get_machine_name', return_value='HOST$'), \
                patch('backend.samba_backend.get_uid_by_username', return_value=1007) as uid:
            credentials = self.credentials()
            backend = samba_backend(credentials, username, 'example.test', False)
            try:
                backend.retrieve_and_store()
                self.assertEqual(backend.username, username)
                uid.assert_called_once_with(username)
                self.assertEqual(self.idmap.call_count, 2, 'resolve machine and user SID only once')
                self.assertEqual([c.args[0] for c in self.ads.return_value.get_gpo_list.call_args_list],
                                 ['HOST$', 'account-name'])
            finally:
                backend.close()

    def test_enabled_trusted_policy_resolves_sid_on_its_own_controller(self):
        self.idmap.side_effect = lambda name: {name: {'sid': TRUSTED_USER_SID}}
        remote = Mock()
        remote.get_domain_sid.return_value = TRUSTED_DOMAIN_SID
        remote.domain_dn.return_value = 'DC=trusted,DC=test'
        remote.search.return_value = [{
            'sAMAccountName': [b'foreign-account'],
            'objectSid': [ndr_pack(security.dom_sid(TRUSTED_USER_SID))],
        }]
        policies = [
            ('different-upn@trusted.test',
             {'Software/BaseALT/Policies/GPUpdate': {'AllowTrustUserPolicy': True}}),
             (r'TRUSTED\user',
              {'Software/Policies/Microsoft/Windows/System':
              {'AllowX-ForestPolicy-and-RUP': True}}),
        ]
        for username, policy in policies:
            with self.subTest(username=username), \
                    patch('util.windows.with_privileges', return_value={
                        'pdc_dns_name': 'dc.trusted.test',
                        'dns_domain': 'trusted.test'}) as privileges, \
                    patch('util.windows.SamDB', return_value=remote), \
                    patch('util.windows.get_gpo_list', return_value=[]) as gpos:
                self.read_dconf.return_value = policy
                credentials = self.credentials()
                self.assertEqual(credentials.update_gpos(username), [])
                gpos.assert_called_once_with(
                    'dc.trusted.test', credentials.creds, credentials.lp, 'foreign-account')
                self.assertEqual(privileges.call_args.args[0], username)
                self.assertEqual(self.refresh.call_args.args[0], 'dc.trusted.test')
        self.ads.assert_not_called()
        self.samdb.search.assert_not_called()

    def test_machine_trust_consent_does_not_replace_the_user_snapshot(self):
        user_policy = {'user data': {}}
        self.idmap.side_effect = lambda name: {name: {'sid': TRUSTED_USER_SID}}

        def read(uid=None, *, save_dconf_db=False, strict=False):
            snapshot = {} if uid is None else user_policy
            if save_dconf_db:
                self.registry._dconf_db = snapshot
            return snapshot

        self.read_dconf.side_effect = read
        self.assertEqual(self.credentials().update_gpos('user@trusted.test'), [])
        self.assertIs(self.registry._dconf_db, user_policy)
        self.assertEqual(self.read_dconf.call_args.kwargs, {'strict': True})

    def test_strict_trusted_retrieval_never_refreshes_a_partial_policy_chain(self):
        self.idmap.side_effect = lambda name: {name: {'sid': TRUSTED_USER_SID}}
        self.read_dconf.return_value = {
            'Software/BaseALT/Policies/GPUpdate': {'AllowTrustUserPolicy': True}}
        identity = SimpleNamespace(dn='trusted-user-dn', sam_account_name='alice')
        credentials = self.credentials()
        credentials.strict_policy_retrieval = True
        with patch('util.windows.with_privileges', return_value={'pdc_dns_name': 'dc.trusted.test'}), \
                patch('util.windows.SamDB'), patch('util.windows.resolve_account', return_value=identity), \
                patch('util.windows.get_gpo_list') as permissive, \
                patch('util.windows.get_trusted_user_gpos', side_effect=ldb.LdbError(
                    ldb.ERR_UNAVAILABLE, 'trusted OU is unavailable')), \
                patch.object(credentials, '_refresh_gpos') as refresh:
            with self.assertRaisesRegex(ValueError, 'trusted OU is unavailable'):
                credentials.update_gpos('alice@trusted.test')
        permissive.assert_not_called()
        refresh.assert_not_called()
        self.assertEqual(self.lookup.call_count, 1)

    def test_identity_ldap_failure_retries_on_the_next_configured_controller(self):
        accounts = self.samdb.search.return_value
        self.samdb.search.side_effect = [
            ldb.LdbError(ldb.ERR_UNAVAILABLE, 'identity LDAP unavailable'), accounts]
        credentials = self.credentials('first.example.test', 'second.example.test')
        self.assertEqual(credentials.update_gpos(r'EXAMPLE\user', account_sid=USER_SID), [])
        self.assertEqual([c.kwargs['server'] for c in self.lookup.call_args_list],
                         ['first.example.test', 'second.example.test'])
        self.assertEqual(self.samdb.search.call_count, 2)
        self.ads.return_value.get_gpo_list.assert_called_once_with('account-name')
        self.assertEqual(self.refresh.call_args.args[0], 'second.example.test')
        self.idmap.assert_not_called()

    def test_exhausted_controllers_preserve_the_original_gpo_error(self):
        failure = RuntimeError('GPO lookup failed for the resolved account')
        self.ads.return_value.get_gpo_list.side_effect = failure
        credentials = self.credentials('first.example.test', 'second.example.test')
        with self.assertRaisesRegex(RuntimeError, 'GPO lookup failed') as caught:
            credentials.update_gpos(r'EXAMPLE\user', account_sid=USER_SID)
        self.assertIs(caught.exception, failure)
        self.assertEqual(self.ads.return_value.get_gpo_list.call_count, 2)
        self.refresh.assert_not_called()

    def test_trusted_controller_must_match_the_account_domain_sid(self):
        self.idmap.side_effect = lambda name: {name: {'sid': TRUSTED_USER_SID}}
        self.read_dconf.return_value = {
            'Software/BaseALT/Policies/GPUpdate': {'AllowTrustUserPolicy': True}}
        with patch('util.windows.with_privileges', return_value={
                'pdc_dns_name': 'wrong-domain.test'}), \
                patch('util.windows.SamDB', return_value=self.samdb), \
                patch('util.windows.get_gpo_list') as gpos:
            credentials = self.credentials()
            with self.assertRaisesRegex(ValueError, 'does not belong'):
                credentials.update_gpos(r'TRUSTED\user')
        self.samdb.search.assert_not_called()
        gpos.assert_not_called()
        self.ads.assert_not_called()
        self.refresh.assert_not_called()

    def test_trusted_discovery_uses_the_shared_time_budget_and_never_refreshes_without_a_dc(self):
        self.idmap.side_effect = lambda name: {name: {'sid': TRUSTED_USER_SID}}
        self.read_dconf.return_value = {
            'Software/BaseALT/Policies/GPUpdate': {'AllowTrustUserPolicy': True}}
        with patch.object(smbcreds, 'discovery_budget', 2.5), \
                patch('util.windows.time.monotonic', return_value=100), \
                patch('util.windows.get_kerberos_domain_info', return_value={}) as discover, \
                patch('util.windows.with_privileges', side_effect=lambda user, fn: fn()):
            credentials = self.credentials(fallback='auto')
            with self.assertRaisesRegex(ValueError, 'No controller for trusted-domain policy'):
                credentials.update_gpos(r'TRUSTED\user')
        discover.assert_called_once_with(timeout=2.5)
        self.ads.assert_not_called()
        self.refresh.assert_not_called()

    def test_trusted_ldap_failure_does_not_fail_over_controllers_of_the_machine_domain(self):
        self.idmap.side_effect = lambda name: {name: {'sid': TRUSTED_USER_SID}}
        self.read_dconf.return_value = {
            'Software/BaseALT/Policies/GPUpdate': {'AllowTrustUserPolicy': True}}
        with patch('util.windows.with_privileges', return_value={
                'pdc_dns_name': 'dc.trusted.test'}), \
                patch('util.windows.SamDB', side_effect=OSError('trusted LDAP offline')):
            credentials = self.credentials('first.example.test', 'second.example.test',
                                           fallback='auto')
            with self.assertRaisesRegex(ValueError, 'trusted LDAP offline'):
                credentials.update_gpos(r'TRUSTED\user')
        self.assertEqual(self.lookup.call_count, 1)
        self.ads.assert_not_called()
        self.refresh.assert_not_called()

    def test_trusted_sysvol_failure_does_not_retry_machine_domain_controllers(self):
        self.idmap.side_effect = lambda name: {name: {'sid': TRUSTED_USER_SID}}
        self.read_dconf.return_value = {
            'Software/BaseALT/Policies/GPUpdate': {'AllowTrustUserPolicy': True}}
        remote = Mock()
        remote.get_domain_sid.return_value = TRUSTED_DOMAIN_SID
        remote.domain_dn.return_value = 'DC=trusted,DC=test'
        remote.search.return_value = [{
            'sAMAccountName': [b'foreign-account'],
            'objectSid': [ndr_pack(security.dom_sid(TRUSTED_USER_SID))],
        }]
        self.refresh.side_effect = OSError('trusted SYSVOL offline')
        with patch('util.windows.with_privileges', return_value={
                'pdc_dns_name': 'dc.trusted.test'}), \
                patch('util.windows.SamDB', return_value=remote), \
                patch('util.windows.get_gpo_list', return_value=[]) as gpos:
            credentials = self.credentials('first.example.test', 'second.example.test',
                                           fallback='auto')
            with self.assertRaisesRegex(OSError, 'trusted SYSVOL offline'):
                credentials.update_gpos(r'TRUSTED\user')
        self.assertEqual(self.lookup.call_count, 1)
        self.assertEqual(gpos.call_count, 1)
        self.assertEqual(self.refresh.call_count, 1)

    def test_invalid_or_fallback_sid_never_reaches_ldap_or_gpo_lookup(self):
        credentials = self.credentials('first.example.test', 'second.example.test')
        for account_sid in ('local-user', '', USER_SID + '*)(objectClass=*)',
                            'S-1-5-21-4294967296-2-3-1007'):
            with self.subTest(account_sid=account_sid):
                with self.assertRaises(ValueError):
                    credentials.update_gpos(r'EXAMPLE\user', account_sid=account_sid)
        self.samdb.search.assert_not_called()
        self.ads.assert_not_called()
        self.refresh.assert_not_called()
        self.assertEqual(self.lookup.call_count, 1)

    def test_missing_ambiguous_or_inconsistent_accounts_fail_without_short_name_fallback(self):
        credentials = self.credentials('first.example.test', 'second.example.test')
        account = self.samdb.search.return_value[0]
        cases = [
            [], [account, account],
            [{'sAMAccountName': [b'account-name']}],
            [dict(account, sAMAccountName=[b''])],
            [dict(account, sAMAccountName=[b'one', b'two'])],
            [dict(account, objectSid=[ndr_pack(security.dom_sid(DOMAIN_SID + '-1008'))])],
            [dict(account, objectSid=[b'invalid NDR'])],
        ]
        for accounts in cases:
            with self.subTest(accounts=accounts):
                self.samdb.search.return_value = accounts
                with self.assertRaises(ValueError):
                    credentials.update_gpos(r'EXAMPLE\user', account_sid=USER_SID)
        self.ads.assert_not_called()
        self.refresh.assert_not_called()
        self.assertEqual(self.lookup.call_count, 1)

    def test_machine_policy_keeps_its_account_name_without_user_identity_lookups(self):
        credentials = self.credentials()
        self.assertEqual(credentials.update_gpos('HOST$'), [])
        self.ads.return_value.get_gpo_list.assert_called_once_with('HOST$')
        self.uid.assert_not_called()
        self.idmap.assert_not_called()
        self.samdb.search.assert_not_called()

    def test_get_gpos_remains_a_list_returning_interface_without_sysvol_refresh(self):
        credentials = self.credentials()
        self.assertEqual(credentials.get_gpos(r'EXAMPLE\user', account_sid=USER_SID), [])
        self.ads.return_value.get_gpo_list.assert_called_once_with('account-name')
        self.refresh.assert_not_called()

    def test_ldap_sid_filter_selects_the_account_instead_of_a_same_named_decoy(self):
        with TemporaryDirectory() as directory:
            database = ldb.Ldb(str(Path(directory) / 'accounts.ldb'))
            database.add({'dn': 'DC=example,DC=test', 'objectClass': b'domain'})
            database.add({
                'dn': 'CN=expected,DC=example,DC=test',
                'objectClass': b'user', 'sAMAccountName': b'account-name',
                'objectSid': ndr_pack(security.dom_sid(USER_SID)),
            })
            database.add({
                'dn': 'CN=decoy,DC=example,DC=test',
                'objectClass': b'user', 'sAMAccountName': b'login',
                'objectSid': ndr_pack(security.dom_sid(DOMAIN_SID + '-2007')),
            })
            self.samdb.search.side_effect = database.search
            credentials = self.credentials()
            self.assertEqual(credentials.get_gpos('login@example.test', account_sid=USER_SID), [])
            self.ads.return_value.get_gpo_list.assert_called_once_with('account-name')

    def test_strict_user_failover_discards_snapshots_from_the_failed_controller(self):
        policy = SimpleNamespace(name='{11111111-1111-1111-1111-111111111111}',
                                 display_name='Fixture policy', version=1,
                                 file_sys_path=r'\\example.test\sysvol\example.test\Policies'
                                               r'\{11111111-1111-1111-1111-111111111111}')
        self.ads.return_value.get_gpo_list.return_value = [policy]
        requests_seen = []

        def snapshots(gp, server, lp, creds, requests):
            requests_seen.append((server, requests))
            if len(requests_seen) == 2:
                from util.samba_gpt import StaleGptError
                raise StaleGptError('first controller SYSVOL is stale')
            path = Path('/fixture/old' if len(requests_seen) == 1 else '/fixture/new')
            return {(relative, version): path for relative, version, _ in requests}

        with patch('util.windows.refresh_gpt_snapshots', side_effect=snapshots):
            credentials = self.credentials('first.example.test', 'second.example.test')
            credentials.strict_policy_retrieval = True
            credentials.update_gpos('HOST$')
            self.assertEqual(credentials.update_gpos(r'EXAMPLE\user', account_sid=USER_SID),
                             [policy])
            self.assertEqual(credentials.strict_gpt_path(policy), Path('/fixture/new'))
        self.assertEqual([server for server, _ in requests_seen],
                         ['first.example.test', 'first.example.test', 'second.example.test'])
        self.assertEqual(requests_seen[-1][1][0][2], {})
        self.assertEqual(self.samdb.search.call_count, 2)
        self.refresh.assert_not_called()
