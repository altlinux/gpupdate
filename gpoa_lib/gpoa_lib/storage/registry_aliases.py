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

"""Resolve resource aliases through private native dconf projections.

Only opaque origin markers enter the temporary databases. Original values stay
in memory; the active profile, databases and locks are never rewritten here.
"""

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

from .dconf_registry import decode_dconf_path


MAX_LAYER_BYTES = 64 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 128 * 1024 * 1024


@dataclass(frozen=True)
class LayerSnapshot:
    order: tuple
    sources: dict
    privileged_user: bool

    def matches(self, other):
        if (self.order != other.order or self.privileged_user != other.privileged_user or
                self.sources.keys() != other.sources.keys()):
            return False
        for source, content in self.sources.items():
            current = other.sources[source]
            if source[0] == 'user-db':
                if _user_registry(content) != _user_registry(current):
                    return False
            elif content != current:
                return False
        return True


@dataclass(frozen=True)
class AliasChoice:
    path: str
    value: object


_USER_DATABASE_READER = '''
import os, stat, sys
from pathlib import Path
path = Path(os.environ['XDG_CONFIG_HOME']) / 'dconf' / sys.argv[1]
try:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
except FileNotFoundError:
    sys.stdout.buffer.write(b'-')
else:
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or
                info.st_uid not in (0, os.geteuid())):
            raise ValueError('Untrusted user database')
        content = stream.read(64 * 1024 * 1024 + 1)
        if len(content) > 64 * 1024 * 1024:
            raise ValueError('User database exceeds size limit')
    sys.stdout.buffer.write(b'+' + content)
'''


def _read_user_database(name, env, identity, deadline):
    # Open user-controlled paths only after establishing the target identity.
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        done = subprocess.run([sys.executable, '-I', '-B', '-c', _USER_DATABASE_READER, name],
                              env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=errors,
                              timeout=max(0.001, deadline - time.monotonic()), **identity)
        output.seek(0)
        content = output.read(MAX_LAYER_BYTES + 2)
        errors.seek(0)
        if done.returncode or errors.read(1) or len(content) > MAX_LAYER_BYTES + 1:
            raise ValueError('Cannot snapshot the target user database')
    if content == b'-':
        return None
    if not content.startswith(b'+'):
        raise ValueError('Invalid user database snapshot')
    return content[1:]


def capture_layers(lines, uid, env, identity, deadline):
    from .registry_profile import _read_file

    order = tuple(tuple(line.split(':', 1)) for line in lines)
    if len(set(order)) > 64:
        raise ValueError('Too many registry layers for alias resolution')
    sources = {}
    for kind, name in order:
        if (kind, name) in sources:
            continue
        if kind == 'user-db':
            if uid is None:
                raise ValueError('User database without a target identity')
            content = _read_user_database(name, env, identity, deadline)
        elif kind == 'system-db':
            path = Path('/etc/dconf/db') / name
            content = (_read_file(path, MAX_LAYER_BYTES)
                       if path.exists() or path.is_symlink() else None)
        else:
            raise ValueError('Unsupported alias source')
        sources[kind, name] = content
        if sum(len(value) for value in sources.values() if value is not None) > MAX_SNAPSHOT_BYTES:
            raise ValueError('Registry layer snapshots exceed size limit')
    return LayerSnapshot(order, sources, os.geteuid() == 0 and
                         any(kind == 'user-db' for kind, _ in order))


def _table(content):
    import gi
    gi.require_version('Gvdb', '1.0')
    from gi.repository import GLib, Gvdb

    return Gvdb.Table.new_from_bytes(GLib.Bytes.new(content), False)


def _user_registry(content):
    from .registry_profile import _registry_section

    if content is None:
        return {}
    table = _table(content)
    values = {}
    for native in table.get_names():
        if not native.startswith(('/Software/', '/SOFTWARE/')):
            continue
        path = decode_dconf_path(native.strip('/'))
        if not _registry_section(path.rpartition('/')[0]):
            continue
        value = table.get_value(native)
        if value is not None:
            values[native] = value.print_(True)
    return values


def _layer_choices(content, groups, user, deadline):
    table = _table(content) if content is not None else None
    values = {}
    wanted = {path.casefold() for paths, _ in groups.values() for path in paths}
    if table is not None:
        for native in table.get_names():
            if time.monotonic() >= deadline:
                raise TimeoutError('Registry alias resolution deadline exceeded')
            if not native.startswith(('/Software/', '/SOFTWARE/')):
                continue
            path = decode_dconf_path(native.strip('/'))
            folded = path.casefold()
            if folded not in wanted:
                continue
            value = table.get_value(native)
            if value is None:
                continue
            if folded in values:
                raise ValueError('Ambiguous registry alias spelling')
            values[folded] = AliasChoice(path, value)
    locks = table.get_table('.locks') if table is not None and not user else None
    locked = [decode_dconf_path(path.strip('/')).casefold()
              for path in locks.get_names()] if locks is not None else []
    result, lock_keys = {}, []
    for resource, (paths, preferred) in groups.items():
        folded = {path.casefold() for path in paths}
        candidates = [values[path] for path in sorted(folded) if path in values]
        selected = next((choice for choice in candidates if preferred is not None and
                         choice.path.casefold() == preferred.casefold()), None)
        if selected is None and candidates:
            selected = candidates[0]
            if any(not choice.value.equal(selected.value) for choice in candidates[1:]):
                selected = ValueError('Conflicting resource aliases within one layer')
        if selected is not None:
            result[resource] = selected
        if folded.intersection(locked):
            lock_keys.append(resource)
    return result, lock_keys


def resolve_aliases(snapshot, groups, *, timeout=30):
    """Keep native order, repetitions and cross-alias locks for each resource."""
    from gi.repository import GLib
    from .registry_profile import _identity, _run_dconf

    if len(groups) > 1024:
        raise ValueError('Too many resource aliases')
    if not groups:
        return {}
    deadline = time.monotonic() + timeout
    env, identity = _identity(None)
    keys = {resource: 'r' + hashlib.sha256(resource.encode()).hexdigest() for resource in groups}
    token = uuid.uuid4().hex
    choices, files = {}, {}
    with tempfile.TemporaryDirectory(prefix='gpoa-alias-',
                                     dir='/run' if os.geteuid() == 0 else None) as temporary:
        root = Path(temporary)

        def compile_database(name, values, locks=()):
            inputs = root / (name + '.d')
            inputs.mkdir()
            text = '[gpoa-alias]\n' + ''.join(
                key + '=' + GLib.Variant('s', value).print_(True) + '\n'
                for key, value in sorted(values.items()))
            (inputs / 'markers').write_text(text)
            if locks:
                (inputs / 'locks').mkdir()
                (inputs / 'locks/resources').write_text(''.join(
                    '/gpoa-alias/' + key + '\n' for key in locks))
            output = root / name
            done = subprocess.run(['/usr/bin/dconf', 'compile', str(output), str(inputs)],
                                  stdin=subprocess.DEVNULL, capture_output=True, check=True,
                                  timeout=max(0.001, deadline - time.monotonic()))
            if done.stderr:
                raise ValueError('Alias projection compilation reported a diagnostic')
            output.chmod(0o600)
            return 'file-db:' + str(output)

        for number, ((kind, name), content) in enumerate(snapshot.sources.items()):
            selected, locked = _layer_choices(content, groups, kind == 'user-db', deadline)
            markers = {}
            for resource, choice in selected.items():
                marker = str(number) + '-' + keys[resource]
                markers[keys[resource]] = marker
                choices[marker] = choice
            files[kind, name] = compile_database('layer' + str(number), markers,
                                                [keys[resource] for resource in locked])
        probe = compile_database('probe', {'probe': token})

        def read_projection(include_user):
            profile = root / ('full-profile' if include_user else 'system-profile')
            lines = [files[kind, name] for kind, name in snapshot.order
                     if include_user or kind != 'user-db']
            profile.write_text('\n'.join([*lines, probe]) + '\n')
            actual = _run_dconf(profile, ['read', '/gpoa-alias/probe'], deadline, env, identity)
            if not actual.strip() or GLib.Variant.parse(None, actual, None, None).unpack() != token:
                raise PermissionError('Mandatory profile prevents alias resolution; use an administrator')
            text = _run_dconf(profile, ['dump', '/gpoa-alias/'], deadline, env, identity)
            keyfile = GLib.KeyFile()
            keyfile.load_from_data(text, len(text.encode()), GLib.KeyFileFlags.NONE)
            values = {}
            for resource, key in keys.items():
                if key not in keyfile.get_keys('/')[0]:
                    values[resource] = None
                else:
                    marker = GLib.Variant.parse(None, keyfile.get_value('/', key), None, None).unpack()
                    values[resource] = choices[marker]
                    if isinstance(values[resource], Exception):
                        raise values[resource]
            return values

        result = read_projection(True)
        if snapshot.privileged_user:
            defaults = read_projection(False)
            for resource, choice in result.items():
                default = defaults[resource]
                if ((choice is None) != (default is None) or choice is not None and
                        (choice.path.casefold() != default.path.casefold() or
                         not choice.value.equal(default.value))):
                    raise PermissionError('User aliases cannot override privileged resource inputs')
        return result
