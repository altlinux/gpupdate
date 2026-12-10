#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2026 BaseALT Ltd.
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
import subprocess
from functools import lru_cache

from ..messages import message_with_code

from .logging import log
from .util import get_user_info


def _get_system_lang():
    try:
        out = subprocess.check_output(['localectl', 'status'], text=True, timeout=15)
        for line in out.splitlines():
            if 'System Locale' in line:
                return line.split('LANG=', 1)[1].strip()
    except Exception as exc:
        log('D273', {'exc': str(exc)})
        return None


def _xdg_environment(homedir, account):
    # Do not expose the privileged caller's credentials or shell/session
    # settings to a process that reads the target user's configuration.
    env = {name: value for name, value in os.environ.items()
           if name in ('LANG', 'LANGUAGE') or name.startswith('LC_')}
    env.update(PATH=os.defpath, HOME=homedir,
               XDG_CONFIG_HOME=os.path.join(homedir, '.config'),
               XDG_CACHE_HOME=os.path.join(homedir, '.cache'),
               XDG_DATA_HOME=os.path.join(homedir, '.local', 'share'),
               XDG_STATE_HOME=os.path.join(homedir, '.local', 'state'))
    if account is not None:
        env.update(USER=account.pw_name, USERNAME=account.pw_name, LOGNAME=account.pw_name)
    return env


@lru_cache(maxsize=32)
def xdg_get_desktop(username, homedir=None):
    account = get_user_info(username) if username else None
    if account is not None:
        homedir = account.pw_dir
    if not homedir:
        msgtext = message_with_code('E18')
        logdata = {}
        log('E18', logdata)
        raise Exception(msgtext)

    identity = {}
    if account is not None:
        uid = os.geteuid()
        if os.getuid() != uid or uid not in (0, account.pw_uid):
            raise PermissionError('Cannot query XDG directories for another user')
        if uid == 0:
            # HOME alone does not change ownership of files created by XDG.
            identity.update(user=account.pw_uid, group=account.pw_gid,
                            extra_groups=os.getgrouplist(account.pw_name, account.pw_gid))

    env = _xdg_environment(homedir, account)
    options = dict(cwd=homedir, check=True, capture_output=True, text=True, timeout=15, **identity)
    user_dirs_conf = os.path.join(env['XDG_CONFIG_HOME'], 'user-dirs.dirs')
    # A machine path lookup must never populate /etc/skel with user directories.
    if account is not None and not os.path.exists(user_dirs_conf):
        lang = _get_system_lang()
        if lang and not lang.startswith('C'):
            update_env = dict(env, LANG=lang, LC_ALL=lang)
            update_env.pop('LANGUAGE', None)
            subprocess.run(['xdg-user-dirs-update'], env=update_env, **options)

    result = subprocess.run(['xdg-user-dir', 'DESKTOP'], env=env, **options)
    desktop = result.stdout.strip()
    if not desktop:
        raise ValueError('XDG desktop directory is empty')
    return desktop
