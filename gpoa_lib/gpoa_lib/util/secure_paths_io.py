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

"""Descriptor-anchored content operations for protected preference targets."""

import errno
import os
from pathlib import Path
import secrets
import stat

from .secure_paths import (_directory_descriptor, _protect_descriptor,
                           resolve_secure_settings, reject_extended_acl,
                           is_cron_job, is_cron_table, _cron_file_settings,
                           _cron_table_existing_settings, _check_cron_parent)


def _open_existing(parent, name):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK |
                     os.O_CLOEXEC, dir_fd=parent)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Protected destination must be an unshared regular file')
        reject_extended_acl(fd)
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_secure_file(path):
    """Return checked contents, or None for an absent leaf; never follow links."""
    path = Path(path)
    with _directory_descriptor(path.parent) as parent:
        fd = _open_existing(parent, path.name)
        if fd is None:
            return None
        with os.fdopen(fd, 'rb') as stream:
            return stream.read()


def remove_secure_file(path):
    path = Path(path)
    try:
        with _directory_descriptor(path.parent) as parent:
            fd = _open_existing(parent, path.name)
            if fd is None:
                return False
            try:
                os.unlink(path.name, dir_fd=parent)
            finally:
                os.close(fd)
    except FileNotFoundError:
        return False
    return True


def _protect_existing(fd, path, settings, *, executable=None, read_only=False):
    if is_cron_job(path):
        settings = _cron_file_settings(os.fstat(fd), settings, executable=executable,
                                      read_only=read_only, create=True)
    elif is_cron_table(path):
        settings = _cron_table_existing_settings(os.fstat(fd), settings)
    return _protect_descriptor(fd, path, settings)


def write_secure_file(path, writer, settings, *, create=False, executable=None, read_only=False):
    """Write privately, assign final metadata, then publish in the opened parent.

    ``writer`` receives a binary stream, never a pathname that it could reopen
    with weaker permissions. Create uses an exclusive link, not an overwriting
    rename, and leaves existing content alone even if another creator wins.
    Execution and readonly intent apply only to direct periodic cron jobs.
    """
    path = Path(path)
    settings = resolve_secure_settings(settings)
    cron_job = is_cron_job(path)
    cron_table = is_cron_table(path)
    with _directory_descriptor(path.parent) as parent:
        if cron_job or cron_table:
            _check_cron_parent(parent, settings)
        existing = _open_existing(parent, path.name)
        label = None
        info = None
        if existing is not None:
            try:
                info = os.fstat(existing)
                if create:
                    _protect_existing(existing, path, settings, executable=executable,
                                      read_only=read_only)
                    return False
                try:
                    label = os.getxattr(existing, 'security.selinux')
                except OSError as exc:
                    if exc.errno not in (errno.ENODATA, errno.ENOTSUP, errno.EOPNOTSUPP):
                        raise
            finally:
                os.close(existing)
        if cron_job:
            settings = _cron_file_settings(info, settings, executable=executable, read_only=read_only)
        name = '.gpupdate-' + secrets.token_hex(16)
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                     os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, 'wb') as stream:
                reject_extended_acl(stream.fileno())
                # Do not let the caller's umask change our staging contract.
                os.fchmod(stream.fileno(), 0o600)
                writer(stream)
                stream.flush()
                if label is not None:
                    os.setxattr(stream.fileno(), 'security.selinux', label)
                _protect_descriptor(stream.fileno(), path, settings)
                os.fsync(stream.fileno())
            if create:
                try:
                    os.link(name, path.name, src_dir_fd=parent,
                            dst_dir_fd=parent, follow_symlinks=False)
                except FileExistsError:
                    existing = _open_existing(parent, path.name)
                    if existing is None:
                        raise FileNotFoundError('Concurrent creator removed protected destination')
                    try:
                        _protect_existing(existing, path, settings, executable=executable,
                                          read_only=read_only)
                    finally:
                        os.close(existing)
                    return False
            else:
                # This rename cannot dereference a swapped destination symlink.
                os.replace(name, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
            return True
        finally:
            try:
                os.unlink(name, dir_fd=parent)
            except FileNotFoundError:
                pass
