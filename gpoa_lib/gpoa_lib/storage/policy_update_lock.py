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

"""Serialize a complete privileged policy pass for each target."""

from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import stat
import time


class PolicyUpdateBusy(TimeoutError):
    pass


@contextmanager
def policy_update_lock(uid, *, directory=Path('/run/gpupdate'), timeout=5.0):
    if uid is not None and (type(uid) is not int or uid <= 0):
        raise ValueError('Invalid policy update UID')
    Path(directory).mkdir(mode=0o700, exist_ok=True)
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(directory_fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise PermissionError('Untrusted policy update lock directory')
        target = 'machine' if uid is None else f'user-{uid}'
        fd = os.open(target + '.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW |
                     os.O_NONBLOCK | os.O_CLOEXEC, 0o600, dir_fd=directory_fd)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
                    info.st_mode & 0o077 or info.st_nlink != 1):
                raise PermissionError('Untrusted policy update lock')
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise PolicyUpdateBusy(f'A policy update is already running for {target}') from None
                    time.sleep(min(remaining, 0.02))
            yield
        finally:
            os.close(fd)
    finally:
        os.close(directory_fd)
