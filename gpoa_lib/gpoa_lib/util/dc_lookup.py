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

"""Bounded, unauthenticated Samba DC discovery.

Net.finddc has no Python timeout argument and may fork DNS helpers. Run it in
an owned process group, without transporting tickets or account credentials.
LDAP authentication and policy retrieval remain in the calling process.
"""

import json
import math
import os
import signal
import subprocess
import sys


_LOOKUP_SCRIPT = '''
import json
import sys
from samba.dcerpc import nbt
from samba.net import Net
from samba.param import LoadParm

lp = LoadParm()
if sys.argv[1]:
    lp.load(sys.argv[1])
else:
    lp.load_default()
kwargs = {'flags': nbt.NBT_SERVER_LDAP | nbt.NBT_SERVER_DS}
if sys.argv[2]:
    kwargs['domain'] = sys.argv[2]
if sys.argv[3]:
    kwargs['address'] = sys.argv[3]
info = Net(creds=None, lp=lp).finddc(**kwargs)
print(json.dumps({'server': info.pdc_dns_name, 'domain': info.dns_domain}))
'''


def lookup_dc(lp, *, server=None, timeout=7.0):
    """Resolve a specified DC, or discover one, within a real wall-clock limit."""
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('DC lookup timeout must be a positive finite number')
    realm = lp.get('realm') or ''
    command = [sys.executable, '-B', '-c', _LOOKUP_SCRIPT,
               lp.configfile or '', realm, server or '']
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          start_new_session=True) as process:
        try:
            output, _ = process.communicate(timeout=timeout)
        except BaseException as exc:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.communicate()
            if isinstance(exc, subprocess.TimeoutExpired):
                raise TimeoutError('DC discovery timed out') from None
            raise
        # Samba can fork a name-resolution helper; do not leave it behind.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        if process.returncode or len(output) > 4096:
            raise OSError('DC discovery failed')
    try:
        info = json.loads(output)
        if (type(info) is not dict or set(info) != {'server', 'domain'} or
                any(type(value) is not str or not value or len(value) > 253
                    or any(char in value for char in '\x00\r\n/\\')
                    for value in info.values())):
            raise ValueError
        if realm and info['domain'].rstrip('.').casefold() != realm.rstrip('.').casefold():
            raise ValueError
    except (ValueError, UnicodeError):
        raise OSError('DC discovery returned invalid domain information') from None
    return info
