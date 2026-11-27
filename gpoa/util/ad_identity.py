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

"""Resolve AD policy identities without changing the user's NSS name."""

from dataclasses import dataclass
import re

import ldb
from samba.dcerpc import security
from samba.ndr import ndr_pack, ndr_unpack


class AccountIdentityError(ValueError):
    """An account cannot be identified safely on the policy controller."""


def account_domain_sid(sid):
    if not isinstance(sid, str) or not re.fullmatch(r'S-1-5-21-\d+-\d+-\d+-\d+', sid):
        raise AccountIdentityError('A domain user requires a valid AD account SID')
    try:
        domain, _ = security.dom_sid(sid).split()
    except (ValueError, TypeError, OverflowError) as exc:
        raise AccountIdentityError('Invalid AD account SID') from exc
    return str(domain)


@dataclass(frozen=True)
class AdIdentity:
    username: str
    sid: str
    domain_sid: str
    sam_account_name: str
    dn: object = None


def resolve_account(samdb, username, sid):
    """Find exactly this SID in the controller's domain, never a short-name match."""
    domain_sid = account_domain_sid(sid)
    if domain_sid != str(samdb.get_domain_sid()):
        raise AccountIdentityError('Account SID does not belong to the policy controller domain')
    expression = '(&(objectClass=user)(objectSid={}))'.format(
        ldb.binary_encode(ndr_pack(security.dom_sid(sid))))
    accounts = samdb.search(base=samdb.domain_dn(), scope=ldb.SCOPE_SUBTREE,
                           expression=expression, attrs=['sAMAccountName', 'objectSid'])
    if len(accounts) != 1:
        raise AccountIdentityError('Expected one AD account for SID {}'.format(sid))
    try:
        account = accounts[0]
        names, sids = account['sAMAccountName'], account['objectSid']
        if len(names) != 1 or len(sids) != 1:
            raise ValueError('Ambiguous account attributes')
        sam_name = bytes(names[0]).decode('utf-8')
        found_sid = str(ndr_unpack(security.dom_sid, bytes(sids[0])))
        if not sam_name or '\0' in sam_name or found_sid != sid:
            raise ValueError('Account identity mismatch')
    except (KeyError, ValueError, TypeError, RuntimeError) as exc:
        raise AccountIdentityError('Invalid AD account attributes for SID {}'.format(sid)) from exc
    return AdIdentity(username, sid, domain_sid, sam_name, getattr(account, 'dn', None))
