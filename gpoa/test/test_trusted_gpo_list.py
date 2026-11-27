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
import unittest
from unittest.mock import Mock, call, patch

import ldb
from samba import NTSTATUSError, ntstatus

from util.ad_identity import AccountIdentityError
from util.trusted_gpo_list import get_trusted_user_gpos


class TrustedGpoListTests(unittest.TestCase):
    domain = 'DC=trusted,DC=test'
    ou = 'OU=Child,' + domain

    def setUp(self):
        self.ldb = ldb.Ldb()
        self.account = ldb.Dn(self.ldb, 'CN=Alice,' + self.ou)
        self.rows = {self.domain: {}, self.ou: {}}
        self.db = Mock()
        self.db.get_default_basedn.return_value = ldb.Dn(self.ldb, self.domain)
        self.db.search.side_effect = self.search
        self.samba_gp = Mock()
        self.samba_gp.get_gpo.side_effect = lambda db, dn: Mock(policy_dn=dn)

    def search(self, *, base, scope, attrs):
        self.assertEqual(scope, ldb.SCOPE_BASE)
        self.assertEqual(set(attrs), {'gPLink', 'gPOptions'})
        value = self.rows[str(base)]
        if isinstance(value, Exception):
            raise value
        return [value]

    def policies(self):
        with patch('util.trusted_gpo_list.auth.user_session', return_value=SimpleNamespace(
                    security_token='fixture token')), \
                patch('util.trusted_gpo_list.ndr_unpack'), \
                patch('util.trusted_gpo_list.access_check') as access:
            access.side_effect = self.access_failure
            return get_trusted_user_gpos(self.db, None, self.account, self.samba_gp)

    access_failure = None

    def test_precedence_and_inheritance_do_not_treat_denials_as_failures(self):
        self.rows[self.ou] = {'gPOptions': [b'1'], 'gPLink': [
            b'[LDAP://CN=enabled;0][LDAP://CN=denied;0][LDAP://CN=disabled;1]']}
        self.rows[self.domain] = {'gPLink': [b'[LDAP://CN=inherited;0][LDAP://CN=forced;2]']}
        self.access_failure = [NTSTATUSError(ntstatus.NT_STATUS_ACCESS_DENIED, 'denied'), None, None]
        local, enabled, forced = self.policies()
        self.assertEqual(local.name, 'Local Policy')
        self.assertEqual([enabled.policy_dn, forced.policy_dn], ['CN=enabled', 'CN=forced'])
        self.assertEqual(self.samba_gp.get_gpo.call_args_list,
                         [call(self.db, dn) for dn in ('CN=denied', 'CN=enabled', 'CN=forced')])

    def test_unavailable_ancestor_never_returns_a_partial_list(self):
        self.rows[self.ou] = {'gPLink': [b'[LDAP://CN=child;0]']}
        self.rows[self.domain] = ldb.LdbError(ldb.ERR_UNAVAILABLE, 'offline')
        with self.assertRaises(ldb.LdbError):
            self.policies()
        self.samba_gp.get_gpo.assert_called_once_with(self.db, 'CN=child')

    def test_malformed_gplink_is_not_an_empty_scope(self):
        self.rows[self.ou] = {'gPLink': [b'[LDAP://CN=child;0]damaged']}
        with self.assertRaisesRegex(AccountIdentityError, 'Malformed'):
            self.policies()
        self.samba_gp.get_gpo.assert_not_called()
