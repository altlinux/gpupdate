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

"""Bounded, line-preserving KConfig edits; never serialize a whole INI tree."""

from __future__ import annotations

from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import re
import secrets
import stat
import time


MAX_BYTES = 4 * 1024 * 1024
_SPACE = ' \t\r\n\v\f'
_ESCAPES = {ord('s'): b' ', ord('t'): b'\t', ord('n'): b'\n',
            ord('r'): b'\r', ord('\\'): b'\\'}


def _decode(text):
    raw = text.encode('utf-8')
    output = bytearray()
    index = 0
    while index < len(raw):
        value = raw[index]
        index += 1
        if value != 92:
            output.append(value)
            continue
        if index == len(raw):
            output.append(92)
            break
        escaped = raw[index]
        index += 1
        if escaped in _ESCAPES:
            output.extend(_ESCAPES[escaped])
        elif escaped in (ord(','), ord(';')):
            output.extend((92, escaped))
        elif escaped == ord('x') and re.fullmatch(b'[0-9a-fA-F]{2}', raw[index:index + 2]):
            output.append(int(raw[index:index + 2], 16))
            index += 2
        else:
            raise ValueError('Unsupported KConfig escape')
    return bytes(output)


def _encode(text, *, name=False, group=False):
    if not isinstance(text, str) or '\0' in text:
        raise ValueError('KConfig strings must not contain NUL')
    output = []
    for index, value in enumerate(text):
        if value == '\\':
            output.append('\\\\')
        elif value in '\n\r\t':
            output.append({'\n': '\\n', '\r': '\\r', '\t': '\\t'}[value])
        elif ord(value) < 32 or ord(value) == 127 or name and value in '[]=':
            output.extend('\\x{:02x}'.format(byte) for byte in value.encode('utf-8'))
        elif value == ' ' and not group and index in (0, len(text) - 1):
            output.append('\\s')
        elif name and index == 0 and value == '#':
            output.append('\\x23')
        else:
            output.append(value)
    result = ''.join(output)
    if group and re.fullmatch(r'\$[a-z]{1,9}', text):
        result = '\\x24' + result[1:]
    return result


def _key(text, *, policy=False):
    parts = []
    while text.endswith(']'):
        start = text.rfind('[')
        if start < 0:
            raise ValueError('Malformed KConfig entry name')
        parts.append(text[start + 1:-1])
        text = text[:start]
    if not text or '[' in text or ']' in text:
        raise ValueError('Malformed KConfig entry name')
    flags, locale = set(), None
    for part in reversed(parts):
        if part.startswith('$'):
            if policy or not part[1:] or set(part[1:]) - set('ied'):
                raise ValueError('Unsupported KConfig entry option')
            flags.update(part[1:])
        elif locale is None and re.fullmatch(r'[A-Za-z0-9_@.\-]+', part):
            locale = part
        else:
            raise ValueError('Unsupported KConfig locale')
    name = text if policy else _decode(text).decode('utf-8')
    if not name or '\0' in name:
        raise ValueError('Invalid KConfig entry name')
    return (name, locale), flags


def policy_groups(section):
    if not isinstance(section, str):
        raise ValueError('Invalid KDE group')
    groups = tuple(section.split(')('))
    if any(not group or any(char in group for char in '\0\n\r') for group in groups):
        raise ValueError('Invalid KDE group')
    return groups


class KConfigDocument:
    def __init__(self, content=b''):
        if not isinstance(content, bytes) or len(content) > MAX_BYTES or b'\0' in content:
            raise ValueError('Invalid or oversized KConfig document')
        parts = content.decode('utf-8').split('\n')
        self.lines = [line + '\n' for line in parts[:-1]]
        if parts[-1]:
            self.lines.append(parts[-1])
        self.newline = '\r\n' if any(line.endswith('\r\n') for line in self.lines) else '\n'
        self._scan()

    def _scan(self):
        groups = ()
        headers, entries = [], []
        for index, raw in enumerate(self.lines):
            line = raw.strip(_SPACE)
            if not line or line.startswith('#'):
                continue
            if line.startswith('['):
                parts = re.findall(r'\[([^\]]*)\]', line)
                if not parts or ''.join('[' + part + ']' for part in parts) != line:
                    raise ValueError('Malformed KConfig group')
                if parts[-1] == '$i':
                    parts.pop()
                groups = tuple(_decode(part).decode('utf-8') for part in parts)
                if any(not group or '\0' in group for group in groups):
                    raise ValueError('Invalid KConfig group')
                headers.append((index, groups))
            else:
                name, separator, value = line.partition('=')
                identity, flags = _key(name.strip(_SPACE))
                if not separator and 'd' not in flags:
                    raise ValueError('Malformed KConfig entry')
                entries.append((index, groups, identity, flags, value.strip(_SPACE)))
        return headers, entries

    def _ensure_group(self, groups):
        headers, _ = self._scan()
        matching = [index for index, current in headers if current == groups]
        if matching:
            index = matching[-1]
            insertion = next((following for following, _ in headers if following > index), len(self.lines))
            if insertion == len(self.lines) and not self.lines[-1].endswith('\n'):
                self.lines[-1] += self.newline
            return insertion
        if self.lines:
            if not self.lines[-1].endswith('\n'):
                self.lines[-1] += self.newline
        self.lines.append(''.join('[' + _encode(group, name=True, group=True) + ']' for group in groups) + self.newline)
        return len(self.lines)

    def set(self, groups, key, value, *, locked=None):
        groups = tuple(groups)
        identity, _ = _key(key, policy=True)
        _, entries = self._scan()
        matches = [entry for entry in entries if entry[1:3] == (groups, identity)]
        if locked is None and len({'i' in entry[3] for entry in matches}) > 1:
            raise ValueError('Ambiguous lock markers in repeated KConfig entries')
        immutable = (bool(matches and 'i' in matches[-1][3]) if locked is None else bool(locked))
        if (len(matches) == 1 and matches[0][3] == ({'i'} if immutable else set()) and
                _decode(matches[0][4]) == str(value).encode('utf-8')):
            return
        name, locale = identity
        encoded = _encode(name, name=True) + ('' if locale is None else '[' + locale + ']')
        line = encoded + ('[$i]' if immutable else '') + '=' + _encode(str(value)) + self.newline
        if matches:
            self.lines[matches[-1][0]] = line
            for entry in reversed(matches[:-1]):
                self.lines.pop(entry[0])
        else:
            self.lines.insert(self._ensure_group(groups), line)

    def original(self, groups, key):
        identity, _ = _key(key, policy=True)
        _, entries = self._scan()
        return [self.lines[index] for index, current, name, _, _ in entries
                if (current, name) == (tuple(groups), identity)]

    def keys(self):
        _, entries = self._scan()
        result = set()
        for _, groups, (name, locale), _, _ in entries:
            key = name + ('' if locale is None else '[' + locale + ']')
            if groups and _key(key, policy=True)[0] == (name, locale):
                result.add((groups, key))
        return tuple(sorted(result))

    def lock_state(self, groups, key):
        identity, _ = _key(key, policy=True)
        _, entries = self._scan()
        matches = [entry for entry in entries if entry[1:3] == (tuple(groups), identity)]
        if len(matches) > 1:
            raise ValueError('Ambiguous lock-only KDE entry')
        return {'present': bool(matches), 'locked': bool(matches and 'i' in matches[0][3])}

    def set_lock(self, groups, key, locked):
        identity, _ = _key(key, policy=True)
        _, entries = self._scan()
        matches = [entry for entry in entries if entry[1:3] == (tuple(groups), identity)]
        if len(matches) != 1:
            raise ValueError('KDE lock requires one existing entry')
        index, _, (name, locale), flags, value = matches[0]
        if ('i' in flags) == bool(locked):
            return
        flags = (flags - {'i'}) | ({'i'} if locked else set())
        options = ''.join(flag for flag in 'die' if flag in flags)
        self.lines[index] = (_encode(name, name=True) + ('' if locale is None else '[' + locale + ']') +
                             ('[$' + options + ']' if options else '') +
                             ('' if 'd' in flags else '=' + value) + self.newline)

    def restore_lock(self, groups, key, original):
        if (type(original) is not dict or set(original) != {'present', 'locked'} or
                any(type(value) is not bool for value in original.values()) or
                not original['present'] and original['locked']):
            raise ValueError('Invalid original KConfig lock')
        if not self.lock_state(groups, key)['present']:
            if original['present']:
                raise ValueError('Original KDE entry is unavailable for lock restoration')
            return
        self.set_lock(groups, key, original['locked'])

    def original_group(self, groups):
        groups = tuple(groups)
        headers, _ = self._scan()
        return {'present': any(current[:len(groups)] == groups for _, current in headers),
                'headers': [self.lines[index] for index, current in headers if current == groups]}

    def restore_group(self, groups, original):
        groups = tuple(groups)
        if (type(original) is not dict or set(original) != {'present', 'headers'} or
                type(original['present']) is not bool or type(original['headers']) is not list):
            raise ValueError('Invalid original KConfig group')
        for line in original['headers']:
            if not isinstance(line, str):
                raise ValueError('Invalid original KConfig group')
            parsed = KConfigDocument(line.encode('utf-8'))
            headers, entries = parsed._scan()
            if len(parsed.lines) != 1 or entries or headers != [(0, groups)]:
                raise ValueError('Original KConfig group identity mismatch')
        if not original['present'] and original['headers']:
            raise ValueError('Inconsistent original KConfig group')
        headers, entries = self._scan()
        exact = [index for index, current in headers if current == groups]
        if original['present']:
            if not exact and original['headers']:
                self._ensure_group(groups)
                self.lines[-1:] = [line if line.endswith('\n') else line + self.newline
                                  for line in original['headers']]
            return
        if (any(current[:len(groups)] == groups for _, current, *_ in entries) or
                any(current != groups and current[:len(groups)] == groups for _, current in headers)):
            return  # A later unmanaged key or subgroup owns the remaining group.
        for index in reversed(exact):
            end = next((following for following, _ in headers if following > index), len(self.lines))
            if any(line.strip() for line in self.lines[index + 1:end]):
                continue  # Preserve new comments rather than discard user content.
            del self.lines[index:end]

    def restore(self, groups, key, lines, *, preserve_lock=False):
        identity, _ = _key(key, policy=True)
        original_locks = set()
        if not isinstance(lines, list) or any(not isinstance(line, str) for line in lines):
            raise ValueError('Invalid original KConfig entries')
        for line in lines:
            original = KConfigDocument(line.encode('utf-8'))
            headers, entries = original._scan()
            if headers or len(original.lines) != 1 or len(entries) != 1 or entries[0][2] != identity:
                raise ValueError('Original KConfig entry identity mismatch')
            original_locks.add('i' in entries[0][3])
        if self.original(groups, key) == lines:
            return
        _, entries = self._scan()
        old_lock = self.lock_state(groups, key) if preserve_lock else None
        indices = [index for index, current, name, _, _ in entries
                   if (current, name) == (tuple(groups), identity)]
        if indices:
            insertion = indices[0]
            for index in reversed(indices):
                self.lines.pop(index)
        elif lines:
            insertion = self._ensure_group(tuple(groups))
        else:
            return
        restored = [line if line.endswith('\n') or insertion == len(self.lines) and index == len(lines) - 1
                    else line + self.newline for index, line in enumerate(lines)]
        self.lines[insertion:insertion] = restored
        if (restored and old_lock is not None and old_lock['present'] and
                original_locks != {old_lock['locked']}):
            self.set_lock(groups, key, old_lock['locked'])

    def to_bytes(self):
        content = ''.join(self.lines).encode('utf-8')
        if len(content) > MAX_BYTES:
            raise ValueError('KConfig result exceeds size limit')
        return content


def _metadata(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_uid, info.st_gid,
            info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@dataclass(frozen=True)
class KConfigFile:
    path: Path
    content: bytes
    metadata: tuple | None
    attributes: tuple = ()

    @classmethod
    def read(cls, filename, *, directory='/etc/xdg'):
        if not isinstance(filename, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.\-]*', filename):
            raise ValueError('Invalid KDE configuration filename')
        parent = Path(directory)
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_mode & 0o022 or info.st_uid != os.geteuid():
            raise PermissionError('Untrusted KDE configuration directory')
        path = parent / filename
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except FileNotFoundError:
            return cls(path, b'', None)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o022 or
                    info.st_uid != os.geteuid() or info.st_size > MAX_BYTES):
                raise PermissionError('Untrusted KDE configuration file')
            content = stream.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES or _metadata(os.fstat(stream.fileno())) != _metadata(info):
                raise RuntimeError('KDE configuration changed while reading')
            attributes = tuple((name, os.getxattr(stream.fileno(), name))
                               for name in sorted(os.listxattr(stream.fileno())))
        return cls(path, content, _metadata(info), attributes)

    def publish(self, content, *, timeout=5):
        if content == self.content:
            if self.read(self.path.name, directory=self.path.parent) != self:
                raise RuntimeError('KDE configuration changed during preparation')
            return False
        if not isinstance(content, bytes) or len(content) > MAX_BYTES:
            raise ValueError('Invalid KConfig publication')
        directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        lock, temporary = None, None
        try:
            lock = os.open('.gpupdate-kde.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
                           0o600, dir_fd=directory)
            info = os.fstat(lock)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
                    info.st_mode & 0o077 or info.st_nlink != 1):
                raise PermissionError('Untrusted KDE publication lock')
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError('KDE publication lock timed out')
                    time.sleep(0.02)
            temporary = '.gpupdate-kde-' + secrets.token_hex(12)
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                         0o600, dir_fd=directory)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(content)
                if self.metadata is not None:
                    os.fchown(stream.fileno(), self.metadata[3], self.metadata[4])
                os.fchmod(stream.fileno(), stat.S_IMODE(self.metadata[2]) if self.metadata else 0o644)
                for name, value in self.attributes:
                    os.setxattr(stream.fileno(), name, value)
                stream.flush()
                os.fsync(stream.fileno())
            if self.read(self.path.name, directory=self.path.parent) != self:
                raise RuntimeError('KDE configuration changed during preparation')
            os.replace(temporary, self.path.name, src_dir_fd=directory, dst_dir_fd=directory)
            temporary = None
            os.fsync(directory)
            return True
        finally:
            if temporary is not None:
                os.unlink(temporary, dir_fd=directory)
            if lock is not None:
                os.close(lock)
            os.close(directory)
