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


import os
import re
import tempfile
from functools import lru_cache
from typing import Optional

try:
    from samba.credentials import Credentials
    from samba.net import Net
    from samba.param import LoadParm
except ImportError:
    Credentials = None
    Net = None
    LoadParm = None

from .logging import log
from .sid import get_sid
from .util import get_homedir, get_machine_name, get_user_info
from .xdg import xdg_get_desktop
from .dc_lookup import lookup_dc


def _sid_domain_for_user(domain, username):
    """Use the local SID namespace only for a matching local/NSS identity."""
    user_info = get_user_info(username)
    try:
        with open('/etc/passwd', encoding='utf-8', errors='surrogateescape') as entries:
            for line in entries:
                fields = line.rstrip('\n').split(':')
                if len(fields) != 7 or fields[0] != username:
                    continue
                try:
                    local_uid = int(fields[2])
                except ValueError:
                    continue
                return None if local_uid == user_info.pw_uid else domain
    except OSError as exc:
        # An unreadable local database is not proof of local identity.
        log('D311', {'exc': str(exc)})
    return domain


class WindowsVarExpander:

    _PATTERN = re.compile(r'%([^%]+)%')

    _NON_PATH_VARS = {'LOGONUSER', 'USERNAME', 'COMPUTERNAME', 'DOMAINNAME',
                      'LDAPUSERSID', 'CURRENTPROCESSID'}

    @classmethod
    def clear_cache(cls) -> None:
        cls._build_map.cache_clear()
        xdg_get_desktop.cache_clear()

    @classmethod
    def expand(cls, text: str, username: Optional[str] = None) -> str:
        if '%' not in text:
            return text

        requested = {match.group(1).upper() for match in cls._PATTERN.finditer(text)}
        include_user_sid = 'LDAPUSERSID' in requested
        include_domain = include_user_sid or 'DOMAINNAME' in requested
        variables = cls._build_map(username, include_user_sid=include_user_sid,
                                   include_domain=include_domain)
        if 'DESKTOPDIR' in requested:
            # XDG may initialize a first-login profile. Ordinary path macros
            # must not trigger it or add its result to the common path cache.
            desktop = xdg_get_desktop(username, variables['HOME'])
            variables = dict(variables, DESKTOPDIR=desktop if desktop.endswith('/') else desktop + '/')
        unknown = []

        def _replace(match: re.Match) -> str:
            key = match.group(1).upper()
            value = variables.get(key, match.group(0))
            if value == match.group(0):
                unknown.append(match.group(0))
            return value

        result = cls._PATTERN.sub(_replace, text)
        return result

    @classmethod
    @lru_cache(maxsize=32)
    def _build_map(cls, username: Optional[str] = None, *,
                   include_user_sid: bool = False, include_domain: bool = False) -> dict[str, str]:
        if username:
            homedir      = get_homedir(username)
            start_menu   = os.path.join(homedir, '.local', 'share', 'applications')
            appdata      = os.path.join(homedir, '.config')
            localappdata = os.path.join(homedir, '.local', 'share')
        else:
            homedir      = '/etc/skel'
            start_menu   = '/usr/share/applications'
            appdata      = '/etc/skel'
            localappdata = '/etc/skel'

        tmp     = os.path.join(tempfile.gettempdir(), username) if username else tempfile.gettempdir()

        info   = get_kerberos_identity() if include_domain else {}
        domain = info.get('dns_domain', '')
        machine_name = get_machine_name()
        if machine_name.endswith('$'):
            machine_name = machine_name[:-1]

        raw: dict[str, str] = {
            'HOME':              homedir,
            'HOMEPATH':          homedir,
            'HOMEDRIVE':         '/',
            'USERPROFILE':       homedir,
            'SYSTEMROOT':        '/',
            'SYSTEMDRIVE':       '/',
            'WINDIR':            '/',
            'STARTMENUDIR':      start_menu,
            'APPDATA':           appdata,
            'LOCALAPPDATA':      localappdata,
            'PROGRAMDATA':       '/var/lib',
            'PROGRAMFILES':      '/usr',
            'PROGRAMFILES(X86)': '/usr/lib',
            'PUBLIC':            '/usr/share',
            'TEMP':              tmp,
            'TMP':               tmp,
            'COMPUTERNAME':      machine_name,
            'DOMAINNAME':        domain,
            'CURRENTPROCESSID':  str(os.getpid()),
        }

        if username:
            raw['LOGONUSER'] = username
            raw['USERNAME']  = username

        # Ordinary path macros must not trigger a domain SID lookup for root.
        if username and include_user_sid:
            try:
                sid_domain = _sid_domain_for_user(domain, username)
                raw['LDAPUSERSID'] = get_sid(sid_domain, username, is_machine=False)
            except Exception as exc:
                log('D311', {'exc': str(exc)})

        result = {}
        for k, v in raw.items():
            if k in cls._NON_PATH_VARS or v.endswith('/'):
                result[k] = v
            else:
                result[k] = v + '/'

        return result


def expand_windows_var(text: str, username: Optional[str] = None) -> str:
    return WindowsVarExpander.expand(text, username)


def transform_windows_path(text):
    result = text

    if text.lower().endswith('.exe'):
        result = text.lower().replace('\\', '/').replace('.exe', '').rpartition('/')[2]

    return result

def get_kerberos_identity():
    """Read the current credential realm without discovering a controller.

    This deliberately has no process-global cache: a privilege or credential
    change can select a different realm, including a trusted user domain.
    """
    if Credentials is None:
        return {'Exception': 'samba libraries not available'}
    try:
        creds = Credentials()
        creds.guess()
        realm = creds.get_realm() or ''
        return {'dns_domain': realm.lower(), 'principal': creds.get_principal()}
    except Exception as exc:
        return {'Exception': type(exc).__name__}


def get_kerberos_domain_info(*, controller=None, timeout=None):
    if Credentials is None or Net is None or LoadParm is None:
        return {'Exception': 'samba libraries not available'}
    try:
        creds = Credentials()
        creds.guess()
        lp = LoadParm()
        lp.load_default()

        realm = creds.get_realm()
        if realm:
            lp.set('realm', realm)
        if timeout is None:
            timeout = 7.0 if controller else 60.0
        info = lookup_dc(lp, server=controller, timeout=timeout)

        return {
            "pdc_dns_name": info['server'],
            "dns_domain": info['domain'],
            "principal": creds.get_principal(),
        }

    except Exception as exc:
        return {'Exception': type(exc).__name__}
