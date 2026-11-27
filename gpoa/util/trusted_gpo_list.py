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

"""Enumerate trusted User GPOs without hiding incomplete LDAP reads."""

import re

import ldb
from samba import NTSTATUSError
from samba import auth, gpo, ntstatus
from samba.dcerpc import security
from samba.ndr import ndr_unpack
from samba.security import access_check

from .ad_identity import AccountIdentityError


_LINK = re.compile(r'\[(LDAP://[^\]\r\n]+);([0-3])\]', re.IGNORECASE)
_FLAGS = (auth.AUTH_SESSION_INFO_DEFAULT_GROUPS | auth.AUTH_SESSION_INFO_AUTHENTICATED |
          auth.AUTH_SESSION_INFO_SIMPLE_PRIVILEGES)
_READ_ACCESS = (security.SEC_STD_READ_CONTROL | security.SEC_ADS_LIST |
                security.SEC_ADS_READ_PROP)


def _links(samdb, dn):
    rows = samdb.search(base=dn, scope=ldb.SCOPE_BASE, attrs=['gPLink', 'gPOptions'])
    if len(rows) != 1:
        raise AccountIdentityError('Cannot establish all trusted-domain GPO links')
    row = rows[0]
    options = row.get('gPOptions', (b'0',))
    values = row.get('gPLink', (b'',))
    if len(options) != 1 or len(values) != 1:
        raise AccountIdentityError('Ambiguous trusted-domain GPO links')
    inherit = not (int(options[0]) & 1)
    text = bytes(values[0]).decode('utf-8')
    if not text or text == '[ ]':
        return (), inherit
    links = list(_LINK.finditer(text))
    if ''.join(match[0] for match in links) != text:
        raise AccountIdentityError('Malformed trusted-domain GPO links')
    return [(match[1][len('LDAP://'):], int(match[2])) for match in links], inherit


def get_trusted_user_gpos(samdb, lp, account_dn, samba_gp):
    """Reuse Samba's GPO decoding and permission check, but propagate errors.

    The trusted route is User-only: visit the OU ancestry and the domain, then
    apply Local, domain, and OUs from outermost to innermost, with forced last.
    """
    domain = samdb.get_default_basedn()
    if account_dn is None or account_dn == domain or not account_dn.is_child_of(domain):
        raise AccountIdentityError('Trusted account has no usable directory ancestry')
    token = auth.user_session(samdb, lp_ctx=lp, dn=account_dn,
                              session_info_flags=_FLAGS).security_token
    normal, forced = [], []
    inherit = True
    dn = account_dn.parent()
    while dn is not None and (dn == domain or dn.is_child_of(domain)):
        is_domain = dn == domain
        if is_domain or str(dn.get_component_name(0)).casefold() == 'ou':
            links, inherit_above = _links(samdb, dn)
            for link, options in reversed(links):
                enforced = bool(options & 2)
                if options & 1 or not (inherit or enforced):
                    continue
                policy = samba_gp.get_gpo(samdb, link)
                descriptor = ndr_unpack(security.descriptor, policy.get_sec_desc_buf())
                try:
                    access_check(descriptor, token, _READ_ACCESS)
                except NTSTATUSError as exc:
                    if exc.args[0] != ntstatus.NT_STATUS_ACCESS_DENIED:
                        raise
                    continue
                policy.link = str(dn)
                policy.link_type = gpo.GP_LINK_DOMAIN if is_domain else gpo.GP_LINK_OU
                (forced if enforced else normal).append(policy)
            inherit = inherit and inherit_above
        if is_domain:
            local = gpo.GROUP_POLICY_OBJECT('Local Policy', 'Local Policy', gpo.GP_LINK_LOCAL)
            return [local, *reversed(normal), *reversed(forced)]
        dn = dn.parent()
    raise AccountIdentityError('Incomplete trusted-domain GPO ancestry')
