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

"""Opt-in private resource state, never a dconf profile layer."""

from contextlib import contextmanager
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import time


MAX_STATE_BYTES = 8 * 1024 * 1024
_CAPTURE_FIELDS = ('capture_status', 'capture_error', 'baseline')


class StateUnavailable(RuntimeError):
    pass


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


class ResourceStateStore:
    def __init__(self, directory='/var/lib/gpupdate/resource-state', *, timeout=5):
        self.directory = Path(directory)
        self.path = self.directory / 'state.gvdb'
        self.timeout = timeout

    def _check(self, path, directory=False):
        info = path.lstat()
        kind = stat.S_ISDIR if directory else stat.S_ISREG
        if (not kind(info.st_mode) or info.st_uid not in (0, os.geteuid()) or
                info.st_mode & 0o077):
            raise StateUnavailable('Untrusted private state path')

    @contextmanager
    def _locked(self):
        for parent in (self.directory, *self.directory.parents):
            if parent.is_symlink():
                raise StateUnavailable('Symlink in private state path')
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._check(self.directory, directory=True)
        lock = self.directory / '.lock'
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
                        raise StateUnavailable('Private state lock timed out')
                    time.sleep(0.02)
            yield
        finally:
            os.close(fd)

    def _read(self):
        try:
            self._check(self.directory, directory=True)
            self._check(self.path)
        except FileNotFoundError:
            return {}
        import gi
        gi.require_version('Gvdb', '1.0')
        gi.require_version('GLib', '2.0')
        from gi.repository import GLib, Gvdb
        fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            content = stream.read(MAX_STATE_BYTES + 1)
        if len(content) > MAX_STATE_BYTES:
            raise StateUnavailable('Private state exceeds size limit')
        table = Gvdb.Table.new_from_bytes(GLib.Bytes.new(content), False)
        values = {}
        for name in table.get_names():
            variant = table.get_value(name)
            if variant is not None:
                envelope = json.loads(variant.unpack())
                if (type(envelope) is not dict or envelope.get('version') != 1 or
                        type(envelope.get('namespace')) is not str or
                        type(envelope.get('resource')) is not str or
                        type(envelope.get('record')) is not dict):
                    raise StateUnavailable('Invalid private state record')
                identity = envelope['namespace'], envelope['resource']
                if identity in values:
                    raise StateUnavailable('Duplicate private state record')
                values[identity] = envelope['record']
        return values

    def records(self, namespace):
        try:
            return {key: record for (owner, key), record in self._read().items() if owner == namespace}
        except Exception as exc:
            raise StateUnavailable('Cannot read private state: ' + type(exc).__name__) from None

    def _write(self, values):
        import gi
        gi.require_version('GLib', '2.0')
        from gi.repository import GLib
        lines = ['[resources]']
        for (namespace, resource), record in sorted(values.items()):
            key = 'r' + hashlib.sha256(_json([namespace, resource]).encode()).hexdigest()
            text = _json({'version': 1, 'namespace': namespace, 'resource': resource, 'record': record})
            lines.append(key + '=' + GLib.Variant('s', text).print_(True))
        content = '\n'.join(lines) + '\n'
        if len(content.encode()) > MAX_STATE_BYTES:
            raise StateUnavailable('Private state exceeds size limit')
        with tempfile.TemporaryDirectory(prefix='.compile-', dir=self.directory) as temporary:
            root = Path(temporary)
            inputs = root / 'input'
            inputs.mkdir(mode=0o700)
            (inputs / 'state').write_text(content, encoding='utf-8')
            compiled = root / 'compiled'
            subprocess.run(['/usr/bin/dconf', 'compile', str(compiled), str(inputs)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=self.timeout, check=True)
            os.chmod(compiled, 0o600)
            with compiled.open('rb') as stream:
                os.fsync(stream.fileno())
            os.replace(compiled, self.path)
            fd = os.open(self.directory, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def put(self, namespace, resource, record):
        """Update lifecycle metadata without replacing the first capture."""
        try:
            record = json.loads(_json(record))
            if type(record) is not dict:
                raise TypeError('Resource record must be a dictionary')
            with self._locked():
                values = self._read()
                old = values.get((namespace, resource), {})
                for field in _CAPTURE_FIELDS:
                    if field in old:
                        record[field] = copy.deepcopy(old[field])
                values[(namespace, resource)] = record
                self._write(values)
        except Exception as exc:
            raise StateUnavailable('Cannot save private state: ' + type(exc).__name__) from None

    def capture(self, namespace, resource, reader, *, adopted_existing=False):
        with self._locked():
            values = self._read()
            existing = values.get((namespace, resource))
            if existing is not None and 'capture_status' in existing:
                return copy.deepcopy(existing)
            try:
                baseline = json.loads(_json(reader()))
                status = 'adopted_existing' if adopted_existing else 'saved'
                error = None
            except Exception as exc:
                baseline, status, error = None, 'capture_failed', type(exc).__name__
            record = dict(existing or {}, capture_status=status, capture_error=error, baseline=baseline)
            values[(namespace, resource)] = record
            self._write(values)
            return copy.deepcopy(record)
