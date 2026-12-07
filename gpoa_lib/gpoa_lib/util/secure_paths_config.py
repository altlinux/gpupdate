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

"""Trusted administrative additions to the built-in sensitive-path rules."""

from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
import fnmatch
import fcntl
import grp
import os
import pwd
from pathlib import Path
import stat
from types import MappingProxyType

from .gpoa_ini_parsing import GpoaConfigObj


CONFIG_PATH = '/etc/gpupdate/secure-paths.conf'
MAX_CONFIG_BYTES = 1024 * 1024
MAX_RULES = 1024


class SecurePathsError(ValueError):
    """Invalid or untrusted protection rules must not become ordinary writes."""


PROFILES = MappingProxyType({
    'private': (0o600, 0o700),
    'group-readable': (0o640, 0o750),
    'private-readonly': (0o400, 0o700),
    'group-readonly': (0o440, 0o750),
    'private-traverse': (0o600, 0o710),
    'group-readable-traverse': (0o640, 0o710),
    'private-readonly-traverse': (0o400, 0o710),
    'group-readonly-traverse': (0o440, 0o710),
    'private-public-dir': (0o600, 0o755),
    'group-readable-public-dir': (0o640, 0o755),
    'private-readonly-public-dir': (0o400, 0o755),
    'group-readonly-public-dir': (0o440, 0o755),
    'public-readable': (0o644, 0o755),
    'public-readonly': (0o444, 0o755),
})


@dataclass(frozen=True)
class SecurePathRule:
    kind: str
    path: str
    profile: str
    owner: str | None
    group: str | None


class SecurePathPolicy:
    """One operation's detached rules; never changes the built-in tables."""

    def __init__(self, rules=()):
        self.rules = tuple(rules)
        self._accounts = {}
        self._groups = {}

    @classmethod
    def from_text(cls, text):
        if not isinstance(text, str) or len(text.encode('utf-8')) > MAX_CONFIG_BYTES:
            raise SecurePathsError('Secure-path configuration exceeds 1 MiB')
        try:
            config = GpoaConfigObj(text.lstrip('\ufeff').splitlines(), interpolation=False,
                                   unrepr=False, raise_errors=True)
        except Exception as exc:
            raise SecurePathsError('Invalid secure-path INI: ' + type(exc).__name__) from exc
        if config.scalars or len(config.sections) > MAX_RULES:
            raise SecurePathsError('Expected at most 1024 file/directory sections')
        rules = []
        paths = set()
        for section in config.sections:
            kind, separator, path = section.partition(':')
            if not separator or kind not in ('file', 'directory'):
                raise SecurePathsError('Expected a file: or directory: section')
            path = _rule_path(path)
            if path in paths:
                raise SecurePathsError('Duplicate secure path: ' + path)
            paths.add(path)
            values = config[section]
            if (set(values) - {'profile', 'owner', 'group'} or
                    'profile' not in values or
                    any(not isinstance(value, str) or not value or
                        any(ord(char) < 32 or ord(char) == 127 for char in value)
                        for value in values.values())):
                raise SecurePathsError('Expected scalar profile, owner and group values: ' + section)
            profile = values['profile']
            if profile not in PROFILES:
                raise SecurePathsError('Unknown secure-path profile: ' + profile)
            if path.startswith('~/'):
                if 'owner' in values:
                    raise SecurePathsError('Home rules always belong to the target user')
                file_mode, dir_mode = PROFILES[profile]
                group_access = file_mode & 0o070
                if kind == 'directory':
                    group_access |= dir_mode & 0o070
                if group_access and 'group' not in values:
                    raise SecurePathsError('Home rules granting group access require an explicit group')
            elif not {'owner', 'group'} <= set(values):
                raise SecurePathsError('System rules require explicit owner and group')
            _check_builtin_conflict(kind, path)
            rules.append(SecurePathRule(kind, path, values['profile'],
                                        values.get('owner'), values.get('group')))
        return cls(rules)

    def account(self, username):
        if username not in self._accounts:
            try:
                account = pwd.getpwnam(username)
            except (KeyError, OSError) as exc:
                raise SecurePathsError('Cannot resolve secure-path user: ' + username) from exc
            self._accounts[username] = account
        return self._accounts[username]

    def group_id(self, group):
        if group not in self._groups:
            try:
                self._groups[group] = grp.getgrnam(group).gr_gid
            except (KeyError, OSError) as exc:
                raise SecurePathsError('Cannot resolve secure-path group: ' + group) from exc
        return self._groups[group]

    def _expand(self, path, username):
        if not path.startswith('~/'):
            return path
        if username is None:
            return None
        home = self.account(username).pw_dir
        if (not isinstance(home, str) or not home.startswith('/') or
                any(part in ('.', '..') for part in home.split('/'))):
            raise SecurePathsError('Target user has no usable absolute home directory')
        home = '/' + '/'.join(part for part in home.split('/') if part)
        if home == '/':
            raise SecurePathsError('Target user home cannot be the filesystem root')
        return '/' + '/'.join(part for part in (home + path[1:]).split('/') if part)

    def resolve(self, path, username=None, *, directory=False):
        path = self._expand(str(path), username)
        if path is None or not path.startswith('/'):
            return None
        if any(part in ('.', '..') for part in path.split('/')):
            raise SecurePathsError('Protected destinations cannot contain . or ..')
        path = '/' + '/'.join(part for part in path.split('/') if part)
        selected = None
        selected_length = -1
        for rule in self.rules:
            root = self._expand(rule.path, username)
            if root is None:
                continue
            if root == path and (rule.kind == 'directory') != directory:
                raise SecurePathsError('Secure-path object type does not match its rule: ' + path)
            if rule.kind == 'file' and not directory and root == path:
                selected = rule
                break
            if rule.kind == 'directory':
                parent = path if directory else os.path.dirname(path)
                if parent == root or parent.startswith(root + '/'):
                    if len(root) > selected_length:
                        selected = rule
                        selected_length = len(root)
        if selected is None:
            return None
        account = self.account(username if selected.path.startswith('~/') else selected.owner)
        uid = account.pw_uid
        gid = self.group_id(selected.group) if selected.group is not None else account.pw_gid
        file_mode, dir_mode = PROFILES[selected.profile]
        return (dir_mode if directory else file_mode), (uid, gid)


def _rule_path(path):
    if (not path or path != path.strip() or
            any(char in path for char in '\\*?[]%$') or
            any(ord(char) < 32 or ord(char) == 127 for char in path) or
            any(part in ('.', '..') for part in path.split('/'))):
        raise SecurePathsError('Invalid secure path: ' + repr(path))
    home = path.startswith('~/')
    if not home and not path.startswith('/'):
        raise SecurePathsError('Secure paths must be absolute or start with ~/')
    if '~' in (path[2:] if home else path):
        raise SecurePathsError('Only a leading ~/ is supported')
    path = ('~/' if home else '/') + '/'.join(part for part in
            (path[2:] if home else path).split('/') if part)
    if (home and path == '~/') or (not home and not path.startswith('/etc/')):
        raise SecurePathsError('Additional rules must be descendants of /etc/ or ~/')
    if path in (CONFIG_PATH, '/etc/gpupdate/.secure-paths.conf.lock') or (not home and
            (CONFIG_PATH.startswith(path + '/') or path.startswith('/etc/gpupdate/secure-paths.conf/'))):
        raise SecurePathsError('Rules cannot change the secure-path control file or its ancestors')
    return path


def _check_builtin_conflict(kind, path):
    from .secure_paths import CRON_DIRECTORIES, SECURE_DIRECTORIES, SECURE_PERMISSIONS

    for root in (*SECURE_DIRECTORIES, *CRON_DIRECTORIES):
        if path == root or path.startswith(root + '/'):
            raise SecurePathsError('Path already has built-in directory protection: ' + path)
        if kind == 'directory' and root.startswith(path + '/'):
            raise SecurePathsError('Directory contains built-in protected objects: ' + path)
    for pattern in SECURE_PERMISSIONS:
        if fnmatch.fnmatchcase(path, pattern):
            raise SecurePathsError('Path already has built-in file protection: ' + path)
        if kind == 'directory' and not path.startswith('~/'):
            parts = []
            wildcard = False
            for part in pattern.split('/'):
                if any(char in part for char in '*?['):
                    wildcard = True
                    break
                parts.append(part)
            prefix = '/'.join(parts)
            if (prefix.startswith(path + '/') or prefix == path or
                    (wildcard and path.startswith(prefix + '/'))):
                raise SecurePathsError('Directory may contain built-in protected files: ' + path)


def _trusted_metadata(info, *, directory=False):
    expected_type = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected_type(info.st_mode) or info.st_uid != 0 or
            info.st_mode & 0o022 or (not directory and info.st_nlink != 1)):
        raise SecurePathsError('Secure-path configuration must be unshared, root-owned and not group/world writable')


@contextmanager
def trusted_config_parent(path):
    """Keep every parent anchored to a checked, non-symlink descriptor."""
    path = _configuration_path(path)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open('/', flags)
    try:
        _trusted_metadata(os.fstat(fd), directory=True)
        for component in path.parent.parts[1:]:
            child = os.open(component, flags, dir_fd=fd)
            try:
                _trusted_metadata(os.fstat(child), directory=True)
            except BaseException:
                os.close(child)
                raise
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def read_secure_paths_text(path=None):
    """Read one checked source; only absence means no additional rules."""
    path = _configuration_path(path)
    # Absence activates no configuration, even in an unused/untrusted parent.
    # Once a leaf exists, every component is checked again through descriptors
    # before any bytes are read. A concurrent creator can only wait for the
    # next snapshot; it cannot bypass those checks.
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    try:
        with trusted_config_parent(path) as parent:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW |
                         os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent)
            try:
                before = os.fstat(fd)
                _trusted_metadata(before)
                chunks = []
                remaining = MAX_CONFIG_BYTES + 1
                while remaining:
                    chunk = os.read(fd, min(remaining, 65536))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                data = b''.join(chunks)
                after = os.fstat(fd)
                fields = ('st_dev', 'st_ino', 'st_mode', 'st_uid', 'st_gid',
                          'st_nlink', 'st_size', 'st_mtime', 'st_ctime',
                          'st_mtime_ns', 'st_ctime_ns')
                if (any(getattr(before, field) != getattr(after, field) for field in fields)
                        or len(data) > MAX_CONFIG_BYTES):
                    raise SecurePathsError('Secure-path configuration changed while reading or exceeds 1 MiB')
            finally:
                os.close(fd)
    except FileNotFoundError:
        return None
    try:
        return data.decode('utf-8-sig')
    except UnicodeError as exc:
        raise SecurePathsError('Secure-path configuration must be UTF-8') from exc


def load_secure_path_policy(path=None):
    text = read_secure_paths_text(path)
    return SecurePathPolicy.from_text(text or '')


def _local_destination(path):
    '''Compare local Linux destinations without following filesystem links.'''
    value = str(path)
    if not value.startswith('/'):
        return None
    # normpath intentionally preserves //, but these are local destinations,
    # not SMB source URIs. Linux resolves all leading separators to the root.
    return '/' + os.path.normpath(value).lstrip('/')


def is_control_path(path, config_path=None):
    '''Recognize reserved destinations even with redundant separators or .. .'''
    value = _local_destination(path)
    return value is not None and value == _local_destination(
        CONFIG_PATH if config_path is None else config_path)


def is_reserved_path(path):
    value = _local_destination(path)
    lock = str(Path(CONFIG_PATH).with_name('.' + Path(CONFIG_PATH).name + '.lock'))
    return value is not None and (is_control_path(value) or value == _local_destination(lock))


def contains_control_file(path):
    value = _local_destination(path)
    return value is not None and (is_reserved_path(value) or
        _local_destination(CONFIG_PATH).startswith(value.rstrip('/') + '/'))


def _configuration_path(path):
    value = str(CONFIG_PATH if path is None else path)
    if not value.startswith('/') or any(part in ('.', '..') for part in value.split('/')):
        raise SecurePathsError('Configuration path must be absolute without traversal')
    return Path(value)


@contextmanager
def config_update_lock(path=None):
    path = _configuration_path(path)
    if os.geteuid() != 0:
        raise PermissionError('Only root may publish secure-path configuration')
    if not path.parent.exists():
        with trusted_config_parent(path.parent) as ancestor:
            try:
                os.mkdir(path.parent.name, 0o755, dir_fd=ancestor)
            except FileExistsError:
                pass
    with trusted_config_parent(path) as parent:
        fd = os.open('.' + path.name + '.lock', os.O_RDWR | os.O_CREAT |
                     os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, 0o600, dir_fd=parent)
        try:
            _trusted_metadata(os.fstat(fd))
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)
