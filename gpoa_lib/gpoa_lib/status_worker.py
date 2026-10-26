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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

"""Private exec bootstrap: establish identity before importing the checker SDK.

Run as a trusted script with -I -B; no preexec_fn, session bus setup or
application factory. This is isolation/lifecycle control, not an OS sandbox.
"""

import importlib.util
import os
from pathlib import Path
import pwd
import sys


def main():
    # Import only the adjacent, stdlib-only codec before identity is established.
    location = Path(__file__).resolve()
    spec = importlib.util.spec_from_file_location('_gpoa_status_wire', location.with_name('status_wire.py'))
    wire = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wire)
    fd = int(sys.argv[1])
    request = wire.decode(sys.stdin.buffer.read(wire.MAX_BYTES + 1))
    entry = request['entry']
    try:
        uid = request['uid']
        if uid is not None:
            if os.getuid() != os.geteuid() or os.geteuid() not in (0, uid):
                raise PermissionError('Invalid user execution identity')
            account = pwd.getpwuid(uid)
            if os.geteuid() == 0:
                groups = os.getgrouplist(account.pw_name, account.pw_gid)
                os.setgroups(groups)
                os.setgid(account.pw_gid)
                os.setuid(uid)
            os.environ['HOME'] = account.pw_dir
            os.environ['USER'] = account.pw_name
            os.environ['USERNAME'] = account.pw_name
            os.environ['LOGNAME'] = account.pw_name
            os.chdir(account.pw_dir)
            username = account.pw_name
        else:
            username = None
    except (Exception, SystemExit) as exc:
        wire.send(fd, [])
        wire.send(fd, {'schema_version': 1, 'name': entry['name'], 'status': 'error', 'items': [],
                       'detail': 'Status identity setup failed ({})'.format(type(exc).__name__),
                       'metadata': {'stage': 'identity'}})
        return
    # SDK imports cannot pull the selected external plugin in through an inherited
    # module cache: this is a new interpreter, now in the final user identity.
    sys.path.insert(0, str(location.parent.parent))
    from gpoa_lib.status_execution import check_in_worker
    check_in_worker(request, username, lambda value: wire.send(fd, value))


if __name__ == '__main__':
    try:
        main()
    except BaseException:
        # Do not print exception text, policy values, paths or tracebacks.
        os._exit(1)
