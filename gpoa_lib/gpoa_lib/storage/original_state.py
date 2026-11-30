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

"""Write-once OS observations and a persistent, non-profile dirty registry.

INI sources are authoritative, including after an interrupted publication.  A
policy value is evidence of previous management, never an OS observation.
"""

from contextlib import contextmanager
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

from .dconf_registry import decode_dconf_path, encode_dconf_path


MAX_BYTES = 64 * 1024 * 1024
_RECORDS = 'gpoa-original-state'
CAPTURE_PENDING = 'GPUpdate/Diagnostics/OriginalCapturePending'
CAPTURE_PENDING_KEY = 'Keys'


class OriginalStateError(RuntimeError):
    """The affected handler must not change its resources."""


def original_state_error(exc):
    """Expose a known structural failure, never arbitrary OS observations."""
    detail = type(exc).__name__
    safe_reasons = ('Cannot extend a database without its INI sources',
                    'Cannot verify an empty database without its INI sources')
    if isinstance(exc, OriginalStateError) and str(exc) in safe_reasons:
        detail += ': ' + str(exc)
    return detail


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
    """Accept the frozen old policy, including its still available Previous."""
    result = {}
    for section, values in data.items():
        section = section.removeprefix('Previous/')
        if not section.lower().startswith('software/'):
            continue
        if section.casefold().startswith(('software/basealt/policies/preferences/',
                                         'software/basealt/policies/gpopriority/')):
            continue
        for leaf, value in values.items():
            result.setdefault(normalize_key(section + '/' + leaf), value)
    return result


@dataclass(frozen=True)
class OriginalRequest:
    path: str
    resource: str
    reader: object
    aliases: tuple = ()


class OriginalStateStore:
    """One Machine/UID transaction lock covers both default and dirty_gpoa.

    Only gpupdate.ini is edited. Foreign fragments and locks are included in
    compilation but never rewritten. No dirty database belongs in a profile.
    """

    def __init__(self, uid=None, *, directory='/etc/dconf/db', timeout=10):
        if uid is not None and (type(uid) is not int or uid <= 0):
            raise ValueError('Original-state UID must be a positive integer')
        self.directory = Path(directory)
        self.uid = uid
        suffix = '' if uid is None else str(uid)
        self.names = ('default' + suffix, 'dirty_gpoa' + suffix)
        self.timeout = timeout

    def _check(self, path, *, directory=False):
        info = path.lstat()
        kind = stat.S_ISDIR if directory else stat.S_ISREG
        if (not kind(info.st_mode) or info.st_mode & 0o022 or
                (os.geteuid() == 0 and info.st_uid != 0)):
            raise OriginalStateError('Untrusted original-state source')

    @contextmanager
    def _locked(self):
        for parent in (self.directory, *self.directory.parents):
            if parent.is_symlink():
                raise OriginalStateError('Symlink in original-state path')
        self.directory.mkdir(parents=True, exist_ok=True)
        self._check(self.directory, directory=True)
        lock = self.directory / ('.gpoa-originals-' + self.names[0] + '.lock')
        fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            self._check(lock)
            deadline = time.monotonic() + self.timeout
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise OriginalStateError('Original-state lock timed out')
                    time.sleep(0.02)
            yield
        finally:
            os.close(fd)

    def _sources(self, name):
        root = self.directory / (name + '.d')
        if not root.exists() and not root.is_symlink():
            return {}
        self._check(root, directory=True)
        result = {}
        for path in sorted(root.rglob('*')):
            if path.is_dir() and not path.is_symlink():
                self._check(path, directory=True)
                continue
            self._check(path)
            with path.open('rb') as stream:
                content = stream.read(MAX_BYTES + 1)
            if len(content) > MAX_BYTES or sum(map(len, result.values())) + len(content) > MAX_BYTES:
                raise OriginalStateError('Original-state sources exceed size limit')
            result[str(path.relative_to(root))] = content
        return result

    def _compile(self, root, name, sources):
        inputs = root / (name + '.d')
        inputs.mkdir()
        for relative, content in sources.items():
            target = inputs / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        output = root / name
        done = subprocess.run(['/usr/bin/dconf', 'compile', str(output), str(inputs)],
                              stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=self.timeout, check=True)
        if done.stderr:
            raise OriginalStateError('Original-state compilation reported a diagnostic')
        return output, read_database(output)

    @staticmethod
    def _index(values):
        result = {}
        for key in values:
            folded = key.casefold()
            if folded in result:
                raise OriginalStateError('Ambiguous case-insensitive original-state key')
            result[folded] = key
        return result

    def _load(self, stage):
        sources, values, compiled = {}, {}, {}
        empty_binaries = {}
        for name in self.names:
            sources[name] = self._sources(name)
            binary = self.directory / name
            table, content = None, None
            existing = {}
            if binary.exists() or binary.is_symlink():
                table, content = _read_database_table(binary)
                existing = _table_values(table)
            if not sources[name] and table is not None:
                locks = table.get_table('.locks')
                if existing or (locks is not None and locks.get_names()):
                    values[name] = existing
                    compiled[name] = None
                else:
                    # An empty dconf update can leave a binary before there
                    # are any INI sources, with or without an empty lock table.
                    # GVDB can also read a truncated table as empty: verify
                    # the complete file against a freshly compiled empty DB.
                    empty_sources = {} if locks is None else {'locks/gpupdate': b''}
                    compiled[name], values[name] = self._compile(stage, name, empty_sources)
                    if compiled[name].read_bytes() != content:
                        raise OriginalStateError('Cannot verify an empty database without its INI sources')
                    empty_binaries[name] = content
            else:
                compiled[name], values[name] = self._compile(stage, name, sources[name])
            self._index(values[name])
        return sources, values, compiled, empty_binaries

    @staticmethod
    def _record_key(resource):
        return _RECORDS + '/r' + hashlib.sha256(resource.encode('utf-8')).hexdigest()

    def _records(self, values):
        result = {}
        for key, value in values.items():
            if key.startswith(_RECORDS + '/'):
                record = json.loads(value.get_string())
                if (type(record) is not dict or record.get('version') != 1 or
                        record.get('status') not in ('saved', 'absent', 'dirty') or
                        type(record.get('resource')) is not str or
                        type(record.get('path')) is not str or
                        key != self._record_key(record['resource'])):
                    raise OriginalStateError('Invalid original-state record')
                result[record['resource']] = record
        return result

    def records(self):
        """Read-only metadata; no lock, directory, compilation or capture."""
        return self._records(read_database(self.directory / self.names[1], missing_ok=True))

    def _append(self, sources, additions):
        GLib, _ = _glib()
        result = dict(sources)
        keyfile = GLib.KeyFile()
        if 'gpupdate.ini' in result:
            text = result['gpupdate.ini'].decode('utf-8')
            # Strict duplicate detection before GLib's last-key-wins parser.
            from configparser import ConfigParser
            parser = ConfigParser(interpolation=None, delimiters=('=',), strict=True)
            parser.optionxform = str
            parser.read_string(text)
            keyfile.load_from_data(text, len(text.encode('utf-8')), GLib.KeyFileFlags.KEEP_COMMENTS)
        for path, value in additions.items():
            native = encode_dconf_path(path)
            group, _, leaf = native.rpartition('/')
            if not group or not leaf:
                raise OriginalStateError('Invalid original-state destination')
            if keyfile.has_group(group) and leaf in keyfile.get_keys(group)[0]:
                raise OriginalStateError('Attempt to overwrite an original-state key')
            keyfile.set_value(group, leaf, value.print_(True))
        result['gpupdate.ini'] = keyfile.to_data()[0].encode('utf-8')
        if sum(map(len, result.values())) > MAX_BYTES:
            raise OriginalStateError('Prepared original-state sources exceed size limit')
        return result

    def _publish(self, path, content, mode=0o644):
        acl = None
        if self.uid is not None and os.geteuid() == 0:
            mode = 0o600
            if path.parent == self.directory and path.name in self.names:
                # Root owns the database; the selected UID gets read access only.
                entries = ((0x01, 6, 0xffffffff), (0x02, 4, self.uid),
                           (0x04, 0, 0xffffffff), (0x10, 4, 0xffffffff),
                           (0x20, 0, 0xffffffff))
                acl = struct.pack('<I', 2) + b''.join(struct.pack('<HHI', *entry) for entry in entries)
        matching_permissions = False
        if path.exists():
            matching_permissions = stat.S_IMODE(path.stat().st_mode) == mode
            if acl is not None:
                try:
                    matching_permissions = os.getxattr(path, 'system.posix_acl_access') == acl
                except OSError:
                    matching_permissions = False
        if path.exists() and path.read_bytes() == content and matching_permissions:
            return
        # Even an unfinished publication file must stay outside active *.d
        # sources; another dconf writer must never compile our temporary INI.
        fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '-', dir=self.directory)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(content)
                stream.flush()
                os.fchmod(stream.fileno(), mode)
                if acl is not None:
                    os.setxattr(stream.fileno(), 'system.posix_acl_access', acl)
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            directory = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _transaction(self, operation):
        try:
            with self._locked(), tempfile.TemporaryDirectory(
                    prefix='.gpoa-originals-', dir=self.directory) as temporary:
                root = Path(temporary)
                old = root / 'old'
                old.mkdir()
                sources, values, compiled, empty_binaries = self._load(old)
                additions, result = operation(values)
                prepared = dict(sources)
                new = root / 'new'
                new.mkdir()
                for name in self.names:
                    if additions[name]:
                        if compiled[name] is None:
                            raise OriginalStateError('Cannot extend a database without its INI sources')
                        prepared[name] = self._append(sources[name], additions[name])
                        compiled[name], _ = self._compile(new, name, prepared[name])
                    elif not sources[name] and not (self.directory / name).exists():
                        prepared[name] = {'gpupdate.ini': b''}
                for name in self.names:
                    if self._sources(name) != sources[name]:
                        raise OriginalStateError('Concurrent original-state source change')
                for name, original in empty_binaries.items():
                    binary = self.directory / name
                    self._check(binary)
                    with binary.open('rb') as stream:
                        if stream.read(len(original) + 1) != original:
                            raise OriginalStateError('Concurrent original-state database change')
                # Publish sources first. Recovery compiles these exact observations;
                # it never recaptures an OS resource after an interrupted publish.
                for name in self.names:
                    if prepared[name] != sources[name]:
                        directory = self.directory / (name + '.d')
                        directory.mkdir(mode=0o700 if self.uid is not None else 0o755, exist_ok=True)
                        self._check(directory, directory=True)
                        self._publish(directory / 'gpupdate.ini', prepared[name]['gpupdate.ini'])
                for name in self.names:
                    if compiled[name] is not None and prepared[name]:
                        self._publish(self.directory / name, compiled[name].read_bytes())
                return result
        except OriginalStateError:
            raise
        except Exception as exc:
            raise OriginalStateError('Cannot preserve original state: ' + type(exc).__name__) from exc

    def remember_previous(self, previous):
        """Quarantine old policy keys, including keys removed in this update."""
        GLib, _ = _glib()
        def operation(values):
            clean, dirty = (self._index(values[name]) for name in self.names)
            known_clean = set(clean)
            for record in self._records(values[self.names[1]]).values():
                if record['status'] in ('saved', 'absent'):
                    known_clean.add(record['path'].casefold())
                    known_clean.update(record.get('aliases', ()))
            additions = {name: {} for name in self.names}
            for path, value in previous.items():
                path = normalize_key(path)
                if path.casefold() not in known_clean and path.casefold() not in dirty:
                    if not isinstance(value, GLib.Variant):
                        raise TypeError('Previous policy requires typed GVariant values')
                    additions[self.names[1]][path] = value
                    dirty[path.casefold()] = path
            return additions, None
        return self._transaction(operation)

    def capture(self, requests, *, previous=()):
        """Observe an entire handler before publishing any new observations."""
        requests = tuple(requests)
        if self.directory.exists() and not os.access(self.directory, os.W_OK):
            return self._known_requests(requests)
        GLib, _ = _glib()
        previous = {normalize_key(path).casefold() for path in previous}
        def operation(values):
            clean, dirty = (self._index(values[name]) for name in self.names)
            records = self._records(values[self.names[1]])
            additions = {name: {} for name in self.names}
            result = []
            for request in requests:
                path = normalize_key(request.path)
                aliases = {normalize_key(key).casefold() for key in (path, *request.aliases)}
                if any(key in clean and key in dirty for key in aliases):
                    raise OriginalStateError('Original state is both clean and dirty')
                record = records.get(request.resource)
                if record is not None:
                    if record['status'] == 'saved' and record['path'].casefold() not in clean:
                        raise OriginalStateError('Saved original is missing from default sources')
                    if record['status'] == 'dirty' and record['path'].casefold() in clean:
                        raise OriginalStateError('Dirty original conflicts with a saved default')
                    result.append(record)
                    continue
                if any(key in clean for key in aliases):
                    result.append({'status': 'saved', 'path': path, 'resource': request.resource})
                    continue
                if any(key in dirty for key in aliases):
                    result.append({'status': 'dirty', 'path': path, 'resource': request.resource})
                    continue
                observation = request.reader()
                if observation is not None and not isinstance(observation, GLib.Variant):
                    raise TypeError('OS reader must return a GVariant or known absence')
                status = 'dirty' if aliases & previous else (
                    'absent' if observation is None else 'saved')
                record = {'version': 1, 'status': status, 'path': path,
                          'resource': request.resource, 'aliases': sorted(aliases)}
                if observation is not None:
                    target = self.names[1] if status == 'dirty' else self.names[0]
                    additions[target][path] = observation
                    (dirty if status == 'dirty' else clean)[path.casefold()] = path
                additions[self.names[1]][self._record_key(request.resource)] = GLib.Variant(
                    's', json.dumps(record, ensure_ascii=False, sort_keys=True))
                records[request.resource] = record
                result.append(record)
            return additions, result
        return self._transaction(operation)

    def _known_requests(self, requests):
        """Unprivileged application may use, but never create, root captures."""
        clean_values, dirty_values = (read_database(self.directory / name, missing_ok=True)
                                      for name in self.names)
        clean, dirty = self._index(clean_values), self._index(dirty_values)
        records = self._records(dirty_values)
        result = []
        for request in requests:
            if request.resource in records:
                record = records[request.resource]
                if record['status'] == 'saved' and record['path'].casefold() not in clean:
                    raise OriginalStateError('Saved original is missing from default database')
                result.append(record)
                continue
            aliases = {normalize_key(key).casefold() for key in (request.path, *request.aliases)}
            if aliases & clean.keys():
                result.append({'status': 'saved', 'path': request.path, 'resource': request.resource})
            elif aliases & dirty.keys():
                result.append({'status': 'dirty', 'path': request.path, 'resource': request.resource})
            else:
                raise OriginalStateError('An administrator must first preserve this original state')
        return result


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


class PrivateOriginalStateStore:
    """One root-owned private database per Machine/UID; no dconf INI sources."""

    def __init__(self, uid=None, *, directory='/var/lib/gpupdate/original-state', timeout=10):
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

    @contextmanager
    def _locked(self):
        self._check_ancestors()
        created = [path for path in (*reversed(self.root.parents), self.root) if not path.exists()]
        self.root.mkdir(mode=0o711, parents=True, exist_ok=True)
        self._check(self.root, directory=True, private=False)
        for path in created:
            _sync_directory(path.parent)
        if self.uid is not None:
            parent = self.root / 'users'
            parent.mkdir(mode=0o711, exist_ok=True)
            self._check(parent, directory=True, private=False)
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

    def capture(self, requests, *, source='domain'):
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
                value = request.reader()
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
            return [copy.deepcopy(records[request.resource]) for request in requests]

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
