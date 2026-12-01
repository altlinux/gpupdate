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

"""Private originals for the current period of GPO resource ownership.

This database is never a profile layer. A successful restoration removes its
record; a subsequent assignment must observe a new original before changing OS
state. Previous policy values are not an original-state source.
"""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import subprocess
import tempfile
import time
import uuid

from .dconf_registry import decode_dconf_path


MAX_BYTES = 64 * 1024 * 1024
DEFAULT_DIRECTORY = '/var/lib/gpupdate/original-state'
CAPTURE_PENDING = 'GPUpdate/Diagnostics/OriginalCapturePending'
CAPTURE_PENDING_KEY = 'Keys'


class OriginalStateError(RuntimeError):
    """The affected handler must not change its resources."""


def original_state_error(exc):
    """Never put original values or arbitrary exception diagnostics in logs."""
    return type(exc).__name__


def _glib():
    import gi
    gi.require_version('GLib', '2.0')
    gi.require_version('Gvdb', '1.0')
    from gi.repository import GLib, Gvdb
    return GLib, Gvdb


def normalize_key(path):
    path = path.replace('\\', '/').strip('/')
    if not path or any(not part or part.startswith('.') for part in path.split('/')):
        raise ValueError('Invalid original-state registry path')
    return path


def _read_database_table(path, *, missing_ok=False):
    path = Path(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        if missing_ok:
            return None, None
        raise
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022:
        raise OriginalStateError('Untrusted database')
    if os.geteuid() == 0 and info.st_uid != 0:
        raise OriginalStateError('Database is not root-owned')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        content = stream.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise OriginalStateError('Database exceeds size limit')
    GLib, Gvdb = _glib()
    return Gvdb.Table.new_from_bytes(GLib.Bytes.new(content), False), content


def _table_values(table):
    result = {}
    for name in table.get_names():
        value = table.get_value(name)
        if value is not None:
            key = decode_dconf_path(name.strip('/'))
            if key in result:
                raise OriginalStateError('Ambiguous database key')
            result[key] = value
    return result


def read_database(path, *, missing_ok=False):
    """Read typed values; a malformed database is never known absence."""
    table, _ = _read_database_table(path, missing_ok=missing_ok)
    return {} if table is None else _table_values(table)


def previous_keys(data):
    """Legacy policy-history helper, not used by the resource lifecycle."""
    return {normalize_key(section.removeprefix('Previous/') + '/' + key): value
            for section, values in data.items()
            if section.removeprefix('Previous/').casefold().startswith('software/')
            for key, value in values.items()}


@dataclass(frozen=True)
class OriginalRequest:
    path: str
    resource: str
    reader: object
    aliases: tuple = ()


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(',', ':'))


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise OriginalStateError('Duplicate private state field')
        result[key] = value
    return result


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class OriginalStateStore:
    """One root-owned private database per Machine/UID; no dconf INI sources."""

    def __init__(self, uid=None, *, directory=DEFAULT_DIRECTORY, timeout=10):
        if uid is not None and (type(uid) is not int or uid <= 0):
            raise ValueError('Original-state UID must be a positive integer')
        self.uid = uid
        self.root = Path(directory)
        self.directory = self.root / ('machine' if uid is None else 'users/' + str(uid))
        self.path = self.directory / 'state.gvdb'
        self.timeout = timeout

    def _acl(self, directory=False):
        if self.uid is None:
            return None
        entries = ((0x01, 7 if directory else 6, 0xffffffff),
                   (0x02, 5 if directory else 4, self.uid), (0x04, 0, 0xffffffff),
                   (0x10, 5 if directory else 4, 0xffffffff), (0x20, 0, 0xffffffff))
        return struct.pack('<I', 2) + b''.join(struct.pack('<HHI', *item) for item in entries)

    def _check(self, path, *, directory=False, private=True):
        info = path.lstat()
        kind = stat.S_ISDIR if directory else stat.S_ISREG
        if (not kind(info.st_mode) or not directory and info.st_nlink != 1 or info.st_mode & 0o022 or
                info.st_uid not in (0, os.geteuid())):
            raise OriginalStateError('Untrusted private state path')
        if private:
            acl = self._acl(directory)
            if acl is None:
                if info.st_mode & 0o077:
                    raise OriginalStateError('Private state is readable by another identity')
            elif info.st_mode & 0o007 or os.getxattr(path, 'system.posix_acl_access') != acl:
                raise OriginalStateError('Private user state has unexpected access permissions')

    def _check_ancestors(self):
        for parent in (self.directory, *self.directory.parents):
            if parent.is_symlink():
                raise OriginalStateError('Symlink in private state path')
            if parent.exists():
                info = parent.stat()
                if (not stat.S_ISDIR(info.st_mode) or
                        info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX):
                    raise OriginalStateError('Untrusted private state directory')

    def writable(self):
        parent = self.directory
        while not parent.exists() and not parent.is_symlink():
            parent = parent.parent
        return os.access(parent, os.W_OK)

    def _ensure_traversal(self, path):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, os.geteuid()) or
                    info.st_mode & 0o022):
                raise OriginalStateError('Untrusted private state parent')
            mode = stat.S_IMODE(info.st_mode)
            if mode & 0o111 != 0o111:
                os.fchmod(fd, mode | 0o111)
                os.fsync(fd)
        finally:
            os.close(fd)

    @contextmanager
    def _locked(self):
        self._check_ancestors()
        created = [path for path in (*reversed(self.root.parents), self.root) if not path.exists()]
        for path in created:
            path.mkdir(mode=0o711, exist_ok=True)
            self._ensure_traversal(path)
            _sync_directory(path.parent)
        self._check(self.root, directory=True, private=False)
        if self.root == Path(DEFAULT_DIRECTORY):
            # Repair the known service parents created by an earlier restrictive
            # umask, without changing arbitrary existing ancestors or file modes.
            self._ensure_traversal(self.root.parent)
            self._ensure_traversal(self.root)
        if self.uid is not None:
            self._ensure_traversal(self.root)
            parent = self.root / 'users'
            parent.mkdir(mode=0o711, exist_ok=True)
            self._ensure_traversal(parent)
            _sync_directory(self.root)
        if not self.directory.exists():
            # Publish an initialized scope atomically. A failed first reader or
            # compiler must not leave an empty directory masquerading as lost state.
            with tempfile.TemporaryDirectory(prefix='.initialize-', dir=self.directory.parent) as stage:
                stage = Path(stage)
                if self.uid is not None:
                    os.setxattr(stage, 'system.posix_acl_access', self._acl(True))
                self._write({}, directory=stage)
                try:
                    os.rename(stage, self.directory)
                except OSError:
                    if not self.directory.exists():
                        raise
                _sync_directory(self.directory.parent)
        self._check(self.directory, directory=True)
        fd = os.open(self.directory / '.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW |
                     os.O_NONBLOCK | os.O_CLOEXEC, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
                    info.st_nlink != 1 or info.st_mode & 0o077):
                raise OriginalStateError('Untrusted private state lock')
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise OriginalStateError('Private state lock timed out')
                    time.sleep(0.02)
            yield
        finally:
            os.close(fd)

    @staticmethod
    def value(record):
        if record['status'] == 'absent':
            return None
        GLib, _ = _glib()
        value = GLib.Variant.parse(None, record['literal'], None, None)
        if value.get_type_string() != record['type']:
            raise OriginalStateError('Original-state value type mismatch')
        return value

    def records(self):
        """Read without creating directories, acquiring locks or changing state."""
        try:
            self._check_ancestors()
            if not self.directory.exists() and not self.directory.is_symlink():
                return {}
            self._check(self.directory, directory=True)
            self._check(self.path)
            values = read_database(self.path)
            if set(values) != {'gpoa-state/version', 'gpoa-state/records', 'gpoa-state/checksum'}:
                raise OriginalStateError('Incomplete private state database')
            if any(values['gpoa-state/' + name].get_type_string() != kind
                   for name, kind in (('version', 'i'), ('records', 's'), ('checksum', 's'))):
                raise OriginalStateError('Invalid private state envelope types')
            if values['gpoa-state/version'].unpack() != 1:
                raise OriginalStateError('Unsupported private state version')
            payload = values['gpoa-state/records'].get_string()
            if hashlib.sha256(payload.encode()).hexdigest() != values['gpoa-state/checksum'].get_string():
                raise OriginalStateError('Private state checksum mismatch')
            records = json.loads(payload, object_pairs_hook=_unique_fields)
            if type(records) is not dict:
                raise OriginalStateError('Invalid private state records')
            for resource, record in records.items():
                if (type(record) is not dict or record.get('resource') != resource or
                        not isinstance(resource, str) or not 0 < len(resource) <= 1024 or
                        record.get('status') not in ('saved', 'absent') or
                        record.get('source') not in ('local', 'domain') or
                        type(record.get('capture_id')) is not str or
                        uuid.UUID(hex=record['capture_id']).hex != record['capture_id'] or
                        type(record.get('aliases')) is not list or
                        any(type(path) is not str or normalize_key(path) != path
                            for path in (record.get('path'), *record['aliases']))):
                    raise OriginalStateError('Invalid private state record')
                if record['status'] == 'absent' and (record.get('type') is not None or record.get('literal') is not None):
                    raise OriginalStateError('Invalid private absence record')
                self.value(record)
            return records
        except OriginalStateError:
            raise
        except Exception as exc:
            raise OriginalStateError('Cannot read private state: ' + type(exc).__name__) from None

    def _write(self, records, *, directory=None):
        directory = self.directory if directory is None else directory
        GLib, _ = _glib()
        payload = _json(records)
        if len(payload.encode()) > MAX_BYTES // 2:
            raise OriginalStateError('Private state exceeds size limit')
        text = ('[gpoa-state]\nversion=1\nrecords=' + GLib.Variant('s', payload).print_(True) +
                '\nchecksum=' + GLib.Variant('s', hashlib.sha256(payload.encode()).hexdigest()).print_(True) + '\n')
        with tempfile.TemporaryDirectory(prefix='.state-', dir=directory) as temporary:
            root = Path(temporary)
            inputs = root / 'input'
            inputs.mkdir(mode=0o700)
            (inputs / 'records').write_text(text, encoding='utf-8')
            output = root / 'state'
            result = subprocess.run(['/usr/bin/dconf', 'compile', str(output), str(inputs)],
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=self.timeout)
            if result.returncode or result.stderr:
                raise OriginalStateError('Private state compilation failed')
            os.chmod(output, 0o600)
            if self.uid is not None:
                os.setxattr(output, 'system.posix_acl_access', self._acl())
            with output.open('rb') as stream:
                os.fsync(stream.fileno())
            os.replace(output, directory / 'state.gvdb')
            _sync_directory(directory)

    def capture(self, requests, *, source='domain', defer=None):
        requests = tuple(requests)
        if source not in ('local', 'domain'):
            raise ValueError('Invalid original-state source')
        if any(type(request.resource) is not str or not 0 < len(request.resource) <= 1024
               for request in requests):
            raise OriginalStateError('Invalid original-state resource identity')
        if not self.writable():
            records = self.records()
            if any(request.resource not in records for request in requests):
                raise OriginalStateError('An administrator must first preserve this original state')
            if source == 'domain' and any(records[request.resource]['source'] != 'domain'
                                          for request in requests):
                raise OriginalStateError('An administrator must first confirm domain ownership')
            return [copy.deepcopy(records[request.resource]) for request in requests]
        GLib, _ = _glib()
        with self._locked():
            records = self.records()
            changed = False
            for request in requests:
                if request.resource in records:
                    if source == 'domain' and records[request.resource]['source'] == 'local':
                        # Once a complete domain pass owns the resource, a
                        # local-only absence cannot release it in this period.
                        records[request.resource]['source'] = 'domain'
                        changed = True
                    continue
                try:
                    value = request.reader()
                except Exception as exc:
                    if defer is None or defer(request, exc) is not True:
                        raise
                    continue
                if value is not None and not isinstance(value, GLib.Variant):
                    raise TypeError('OS reader must return a GVariant or known absence')
                records[request.resource] = {
                    'resource': request.resource, 'path': normalize_key(request.path),
                    'aliases': sorted({normalize_key(path) for path in request.aliases}),
                    'capture_id': uuid.uuid4().hex, 'status': 'absent' if value is None else 'saved',
                    'type': None if value is None else value.get_type_string(),
                    'literal': None if value is None else value.print_(True), 'source': source,
                }
                changed = True
            if changed:
                self._write(records)
            return [copy.deepcopy(records[request.resource]) for request in requests if request.resource in records]

    def rekey(self, replacements):
        """Change logical identities without replacing any captured original."""
        if not replacements:
            return self.records()
        if not self.writable():
            raise OriginalStateError('An administrator must upgrade private resource identities')
        if len({new for new, _ in replacements.values()}) != len(replacements):
            raise OriginalStateError('Conflicting resource identity upgrade')
        with self._locked():
            records = self.records()
            for old, (new, capture_id) in replacements.items():
                if old not in records or records[old]['capture_id'] != capture_id or new in records:
                    raise OriginalStateError('Conflicting or stale resource identity upgrade')
            for old, (new, _) in replacements.items():
                records[new] = dict(records.pop(old), resource=new)
            self._write(records)
            return records

    def promote_domain(self, captures):
        """Protect accepted domain ownership without observing or recapturing OS state."""
        captures = dict(captures)
        if not captures:
            return {}
        writable = self.writable()
        with self._locked() if writable else nullcontext():
            records = self.records()
            if any(resource not in records or records[resource]['capture_id'] != capture_id
                   for resource, capture_id in captures.items()):
                raise OriginalStateError('Stale original-state ownership promotion')
            changed = any(records[resource]['source'] != 'domain' for resource in captures)
            if changed and not writable:
                raise OriginalStateError('An administrator must first confirm domain ownership')
            if changed:
                for resource in captures:
                    records[resource]['source'] = 'domain'
                self._write(records)
            return {resource: copy.deepcopy(records[resource]) for resource in captures}

    def forget(self, captures):
        """Acknowledge completed restores, never a newer management period."""
        if not captures:
            return
        with self._locked():
            records = self.records()
            for resource, capture_id in captures.items():
                if resource in records and records[resource]['capture_id'] != capture_id:
                    raise OriginalStateError('Stale original-state acknowledgement')
            for resource in captures:
                records.pop(resource, None)
            self._write(records)
