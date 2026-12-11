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

"""Detached registry reads from dconf profiles, separate from GPO storage."""

import copy
import math
import os
from pathlib import Path
import pwd
import re
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import time
import uuid

from .branch_filter import FILTER_KEY, without_branch_metadata
from .dconf_registry import (CA_MANIFEST_BRANCH, CA_MANIFEST_VALUE,
                             PregDconf, find_preg_type, decode_dconf_path, decode_dconf_segment,
                             filter_dict_keys, flatten_dictionary, gplist)
from .policy_source import normalize_path, within_branch
from .storage_adapter import StorageAdapter
from .windows_ca_policy import (WINDOWS_CA_TRANSPORT, WINDOWS_CA_VALUE,
                                project_windows_ca_snapshot, without_windows_ca_snapshot)


_EXCLUDED = ('Software/BaseALT/Policies/Preferences',
             'Software/BaseALT/Policies/GpoPriority', FILTER_KEY)
_MAX_DUMP_BYTES = 16 * 1024 * 1024
_MAX_PROFILE_BYTES = 64 * 1024
_MAX_DEFAULT_REQUEST_BYTES = 16 * 1024 * 1024

# Run libdconf only after dropping to the target identity. The process uses
# the native profile (including ALT's mandatory selection) and native locks.
# NUL-terminated records preserve typed literals and distinguish absent values
# (empty records) from empty strings/containers (nonempty literals).
_DEFAULT_READER = r'''
import ctypes as C
import sys

limit = int(sys.argv[1])
request = sys.stdin.buffer.read(limit + 1)
if len(request) > limit or not request.endswith(b'\0'):
    raise ValueError('Invalid dconf defaults request')

library = C.CDLL('libdconf.so.1')

def bind(name, result, *args):
    # GLib and GObject symbols are resolved through libdconf's dependencies.
    function = getattr(library, name)
    function.restype, function.argtypes = result, args
    return function

ptr = C.c_void_p
new = bind('dconf_client_new', ptr)
read = bind('dconf_client_read_full', ptr, ptr, C.c_char_p, C.c_int, ptr)
render = bind('g_variant_print', ptr, ptr, C.c_int)
free = bind('g_free', None, ptr)
unref = bind('g_variant_unref', None, ptr)
close = bind('g_object_unref', None, ptr)
DCONF_READ_DEFAULT_VALUE = 1 << 0

client = new()
if not client:
    raise RuntimeError('Cannot open dconf client')
try:
    for path in request.split(b'\0')[:-1]:
        value = read(client, path, DCONF_READ_DEFAULT_VALUE, None)
        if value:
            text = render(value, True)
            try:
                sys.stdout.buffer.write(C.string_at(text))
            finally:
                free(text)
                unref(value)
        sys.stdout.buffer.write(b'\0')
finally:
    close(client)
'''


def publish_user_profile(uid, content, *, allowed_old=None):
    """Publish a trusted regular profile even under ALT's sticky directory."""
    if type(uid) is not int or uid <= 0:
        raise ValueError('Profile requires a positive user UID')
    directory = Path('/run/dconf/user')
    owner = os.geteuid()
    for path in (*reversed(directory.parents), directory):
        if path in (directory.parent, directory):
            path.mkdir(mode=0o755, exist_ok=True)
        info = path.lstat()
        sticky = path == directory and info.st_mode & stat.S_ISVTX
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, owner) or
                info.st_mode & 0o022 and not sticky):
            raise PermissionError('Untrusted user profile directory')
    target = directory / str(uid)

    def existing():
        try:
            fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or
                    info.st_mode & 0o022 or info.st_nlink != 1):
                raise PermissionError('Untrusted user profile file')
            data = stream.read(_MAX_PROFILE_BYTES + 1)
            if len(data) > _MAX_PROFILE_BYTES:
                raise ValueError('User profile exceeds size limit')
            return info.st_dev, info.st_ino, data

    old = existing()
    data = content.encode('utf-8')
    if len(data) > _MAX_PROFILE_BYTES:
        raise ValueError('User profile exceeds size limit')
    if old is not None:
        if old[2] == data:
            return
        if allowed_old is not None and old[2] not in allowed_old:
            raise ValueError('Custom user profile requires an explicit migration')
    fd, temporary = tempfile.mkstemp(prefix='.gpupdate-profile-', dir=directory)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), 0o644)
            os.fsync(stream.fileno())
        if old is None:
            # Do not overwrite an entry installed after the absence check.
            os.link(temporary, target, follow_symlinks=False)
        else:
            if existing() != old:
                raise RuntimeError('User profile changed during publication')
            os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _registry_section(section):
    return (section.split('/')[0].casefold() == 'software' and
            not any(within_branch(section, branch) for branch in _EXCLUDED))


def _identity(uid):
    env = os.environ.copy()
    identity = {}
    if uid is not None:
        if type(uid) is not int or uid <= 0:
            raise ValueError('Registry profile requires a positive user UID')
        if os.getuid() != os.geteuid() or os.geteuid() not in (0, uid):
            raise PermissionError('Cannot read another users registry profile')
        account = pwd.getpwuid(uid)
        env.update(HOME=account.pw_dir, USER=account.pw_name,
                   LOGNAME=account.pw_name, USERNAME=account.pw_name,
                   XDG_CONFIG_HOME=str(Path(account.pw_dir) / '.config'),
                   XDG_CACHE_HOME=str(Path(account.pw_dir) / '.cache'),
                   XDG_DATA_HOME=str(Path(account.pw_dir) / '.local/share'))
        for name in ('XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS'):
            env.pop(name, None)
        runtime = Path('/run/user') / str(uid)
        if runtime.is_dir() and runtime.stat().st_uid == uid:
            env['XDG_RUNTIME_DIR'] = str(runtime)
        identity['cwd'] = account.pw_dir
        if os.geteuid() == 0:
            identity.update(user=uid, group=account.pw_gid,
                            extra_groups=os.getgrouplist(account.pw_name, account.pw_gid))
    return env, identity


def _run_dconf(profile, arguments, deadline, env, identity, *, worker=False):
    return _run_profile_command(
        profile, ['/usr/bin/dconf', *arguments], deadline, env, identity,
        worker=worker,
    ).decode('utf-8')


def _check_read_deadline(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Registry profile read deadline exceeded')
    return remaining


def _run_profile_command(profile, command, deadline, env, identity, *,
                         worker=False, request=None, output_limit=None):
    env = dict(env, DCONF_PROFILE=str(profile))
    if output_limit is None:
        output_limit = _MAX_DUMP_BYTES
    output = bytearray()
    diagnostic = False
    size = 0
    failed = True
    _check_read_deadline(deadline)
    with subprocess.Popen(command, env=env, stdout=subprocess.PIPE,
                          stdin=(subprocess.DEVNULL if request is None
                                 else subprocess.PIPE),
                          stderr=subprocess.PIPE, start_new_session=not worker,
                          **identity) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                selector.register(process.stderr, selectors.EVENT_READ)
                if request is not None:
                    pending = memoryview(request)
                    os.set_blocking(process.stdin.fileno(), False)
                    selector.register(process.stdin, selectors.EVENT_WRITE)
                while selector.get_map():
                    remaining = _check_read_deadline(deadline)
                    for key, _ in selector.select(remaining):
                        if key.fileobj is process.stdin:
                            try:
                                written = os.write(key.fd, pending[:65536])
                            except BlockingIOError:
                                continue
                            pending = pending[written:]
                            if not pending:
                                selector.unregister(key.fileobj)
                                process.stdin.close()
                            continue
                        chunk = os.read(key.fd, 65536)
                        if not chunk:
                            selector.unregister(key.fileobj)
                            continue
                        size += len(chunk)
                        if size > output_limit:
                            raise ValueError('Registry profile output limit exceeded')
                        if key.fileobj is process.stdout:
                            output.extend(chunk)
                        else:
                            diagnostic = True
            try:
                process.wait(timeout=_check_read_deadline(deadline))
            except subprocess.TimeoutExpired:
                raise TimeoutError(
                    'Registry profile read deadline exceeded') from None
            if process.returncode or diagnostic:
                raise OSError('Cannot read registry profile through dconf')
            failed = False
        finally:
            if failed or process.poll() is None:
                try:
                    if worker:
                        # The status parent owns the encompassing process group.
                        # Do not escape it or kill the worker from this reader.
                        process.kill()
                    else:
                        os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
    return output


def _read_defaults(profile, paths, deadline, env, identity, *, worker=False):
    if not paths:
        return []
    request = bytearray()
    for path in paths:
        encoded = path.encode('utf-8')
        if not encoded or b'\0' in encoded:
            raise ValueError('Invalid registry profile key for default read')
        if len(request) + len(encoded) + 1 > _MAX_DEFAULT_REQUEST_BYTES:
            raise ValueError('Registry profile default request limit exceeded')
        request.extend(encoded)
        request.append(0)
    command = [sys.executable, '-I', '-S', '-B', '-c', _DEFAULT_READER,
               str(_MAX_DEFAULT_REQUEST_BYTES)]
    # The batch covers both Software roots, each with its own dump limit.
    output = _run_profile_command(
        profile, command, deadline, env, identity, worker=worker,
        request=request, output_limit=2 * _MAX_DUMP_BYTES,
    )
    if not output.endswith(b'\0') or output.count(b'\0') != len(paths):
        raise ValueError('Invalid registry profile default response')
    return output.decode('utf-8').split('\0')[:-1]


def _read_file(path, limit, *, runtime_uid=None):
    resolved = path.resolve(strict=True)
    # ALT creates root-owned per-UID profiles in this shared sticky directory.
    # Only the direct, regular root-owned profile is protected by its sticky
    # bit; do not extend this exception to databases, symlinks or other paths.
    runtime_profile = (runtime_uid is not None and
                       path == Path('/run/dconf/user') / str(runtime_uid) and
                       path == resolved)
    if runtime_profile:
        leaf = path.lstat()
        runtime_profile = (stat.S_ISREG(leaf.st_mode) and leaf.st_uid == 0 and
                           not leaf.st_mode & 0o022)
    for parent in set((*path.parents, *resolved.parents)):
        info = parent.stat()
        protected_runtime = (runtime_profile and parent == Path('/run/dconf/user') and
                             info.st_uid == 0 and info.st_mode & stat.S_ISVTX)
        if ((os.geteuid() == 0 and info.st_uid != 0) or
                info.st_mode & 0o022 and not protected_runtime):
            raise PermissionError('Untrusted registry profile directory')
    path = resolved
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or (os.geteuid() == 0 and info.st_uid != 0) or
                info.st_mode & 0o022):
            raise PermissionError('Registry profile input must be a trusted regular file')
        content = stream.read(limit + 1)
        if len(content) > limit:
            raise ValueError('Registry profile input limit exceeded')
        return content


def _profile_lines(profile, uid):
    import gi
    gi.require_version('Gvdb', '1.0')
    from gi.repository import GLib, Gvdb

    lines, checked = [], set()
    for raw in _read_file(profile, _MAX_PROFILE_BYTES, runtime_uid=uid).decode('utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        kind, _, name = line.partition(':')
        if (not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', name) or
                name in ('.', '..') or kind not in ('system-db', 'user-db') or
                (kind == 'user-db' and (uid is None or lines))):
            raise ValueError('Invalid or unsupported registry profile entry')
        if kind == 'system-db' and re.fullmatch(r'dirty_gpoa[0-9]*', name):
            raise ValueError('Dirty original-state databases must not enter a profile')
        lines.append(line)
        if kind == 'system-db' and name not in checked:
            checked.add(name)
            path = Path('/etc/dconf/db') / name
            if not path.exists() and not path.is_symlink():
                continue  # dconf permits absent optional system layers.
            content = _read_file(path, 64 * 1024 * 1024)
            try:
                Gvdb.Table.new_from_bytes(GLib.Bytes.new(content), False)
            except GLib.Error:
                raise ValueError('Invalid registry profile database') from None
    if not lines:
        raise ValueError('Registry profile is empty')
    return lines


def _read_literals(profile, deadline, env, identity, *, worker=False):
    from gi.repository import GLib

    result = {}
    for root in ('Software', 'SOFTWARE'):
        text = _run_dconf(profile, ['dump', '/' + root + '/'], deadline, env, identity,
                          worker=worker)
        if not text:
            continue
        keyfile = GLib.KeyFile()
        try:
            # Locale suffixes are literal registry names, not translations of
            # the reader's own settings. Never discard keys in another locale.
            keyfile.load_from_data(text, len(text.encode('utf-8')), GLib.KeyFileFlags.KEEP_TRANSLATIONS)
            for group in keyfile.get_groups()[0]:
                section = decode_dconf_path(normalize_path(root + '/' + group))
                if not _registry_section(section):
                    continue
                for key in keyfile.get_keys(group)[0]:
                    identity_key = section, decode_dconf_segment(key)
                    if identity_key in result:
                        raise ValueError('Ambiguous registry profile key')
                    native_path = '/' + normalize_path(root + '/' + group + '/' + key)
                    result[identity_key] = native_path, keyfile.get_value(group, key)
        except GLib.Error:
            raise ValueError('Invalid registry profile dump') from None
    return result


def _read_profile(profile, uid, timeout, *, worker=False, _variants=None, _layers=None):
    if type(timeout) not in (int, float) or timeout <= 0 or not math.isfinite(timeout):
        raise ValueError('Registry profile timeout must be positive and finite')
    env, identity = _identity(uid)
    deadline = time.monotonic() + timeout
    lines = _profile_lines(profile, uid)
    if _layers is not None:
        from .registry_aliases import capture_layers
        snapshot = capture_layers(lines, uid, env, identity, deadline)
    literals = _read_literals(profile, deadline, env, identity, worker=worker)
    privileged = os.geteuid() == 0 and any(
        line.startswith('user-db:') for line in lines)
    if privileged:
        defaults = _read_defaults(
            profile, [path for path, _ in literals.values()],
            deadline, env, identity, worker=worker,
        )
    from gi.repository import GLib
    result = {}
    try:
        for index, (entry, (_, literal)) in enumerate(literals.items()):
            section, key = entry
            variant = GLib.Variant.parse(None, literal, None, None)
            if privileged:
                _check_read_deadline(deadline)
                default = defaults[index]
                if not default.strip() or not variant.equal(
                        GLib.Variant.parse(None, default, None, None)):
                    raise PermissionError(
                        'User database overrides cannot feed '
                        'privileged appliers'
                    )
            result.setdefault(section, {})[key] = variant.unpack()
            if _variants is not None:
                _variants[section + '/' + key] = variant
    except GLib.Error:
        raise ValueError('Invalid registry profile value') from None
    if privileged:
        _check_read_deadline(deadline)
    if _layers is not None:
        if (lines != _profile_lines(profile, uid) or
                not snapshot.matches(capture_layers(lines, uid, env, identity, deadline))):
            raise ValueError('Registry layers changed while capturing the profile')
        _layers.append(snapshot)
    return result


def _managed_windows_ca():
    """Read only the transport value from the publisher's trusted database."""
    path = Path('/etc/dconf/db/policy')
    if not path.exists() and not path.is_symlink():
        return {}
    from gi.repository import GLib, Gvdb
    contents = _read_file(path, 64 * 1024 * 1024)
    table = Gvdb.Table.new_from_bytes(GLib.Bytes.new(contents), False)
    value = table.get_value('/' + WINDOWS_CA_TRANSPORT + '/' + WINDOWS_CA_VALUE)
    return {} if value is None else {WINDOWS_CA_TRANSPORT: {WINDOWS_CA_VALUE: value.unpack()}}


def read_registry_profile(uid=None, *, timeout=30, _worker=False, _variants=None, _layers=None,
                          _verify_windows_ca=False):
    """Capture registry parameters without consulting mutable GPO storage.

    Status calls this only after establishing the worker's target identity.
    Its subprocesses must remain in that worker's owned process group.
    """
    profile = (Path('/etc/dconf/profile/system') if uid is None
               else Path('/run/dconf/user') / str(uid))
    values = _read_profile(profile, uid, timeout, worker=_worker, _variants=_variants, _layers=_layers)
    if uid is None and _verify_windows_ca:
        # Explicit SDK runs must not use a stale or substituted transport, or
        # bypass the effective opt-in observed by ordinary Machine applies.
        project_windows_ca_snapshot(_managed_windows_ca(), values)
    elif _verify_windows_ca:
        return without_windows_ca_snapshot(values)
    return values


def read_policy_layers(uid=None, *, timeout=30, _variants=None, _layers=None):
    """Resolve only trusted policy layers using dconf, including native locks.

    No user database or session profile is changed. A probe detects ALT mandatory
    profiles which prevent an unprivileged caller from selecting this view.
    """
    if type(timeout) not in (int, float) or timeout <= 0 or not math.isfinite(timeout):
        raise ValueError('Registry policy timeout must be positive and finite')
    if uid is not None and (type(uid) is not int or uid <= 0):
        raise ValueError('Policy view requires a positive user UID')
    env, identity = _identity(None)
    deadline = time.monotonic() + timeout
    names = ['policy'] if uid is None else ['policy', 'policy' + str(uid),
                                          'policy' + str(uid), 'policy']
    layers = []
    for name in names:
        path = Path('/etc/dconf/db') / name
        if path.exists() or path.is_symlink():
            _read_file(path, 64 * 1024 * 1024)
            # Validate every value/type as well as the GVDB header.
            from .original_state import read_database
            read_database(path)
            layers.append('file-db:' + str(path))
    if _layers is not None:
        from .registry_aliases import capture_layers
        lines = ['system-db:' + name for name in names]
        snapshot = capture_layers(lines, None, env, identity, deadline)
        layers = ['file-db:' + str(Path('/etc/dconf/db') / name) for name in names
                  if snapshot.sources['system-db', name] is not None]
    with tempfile.TemporaryDirectory(prefix='gpoa-policy-',
                                     dir='/run' if os.geteuid() == 0 else None) as temporary:
        root = Path(temporary)
        inputs = root / 'probe.d'
        inputs.mkdir()
        token = uuid.uuid4().hex
        (inputs / 'probe').write_text('[gpoa-policy-view]\nprobe=\'' + token + "'\n")
        probe = root / 'probe'
        subprocess.run(['/usr/bin/dconf', 'compile', str(probe), str(inputs)],
                       stdin=subprocess.DEVNULL, capture_output=True, check=True,
                       timeout=max(0.001, deadline - time.monotonic()))
        profile = root / 'profile'
        profile.write_text('\n'.join([*layers, 'file-db:' + str(probe)]) + '\n')
        actual = _run_dconf(profile, ['read', '/gpoa-policy-view/probe'], deadline, env, identity)
        from gi.repository import GLib
        if not actual.strip() or GLib.Variant.parse(None, actual, None, None).unpack() != token:
            raise PermissionError('Mandatory profile prevents an isolated policy view; use an administrator')
        literals = _read_literals(profile, deadline, env, identity)
        result = {}
        for (section, key), (_, literal) in literals.items():
            variant = GLib.Variant.parse(None, literal, None, None)
            result.setdefault(section, {})[key] = variant.unpack()
            if _variants is not None:
                _variants[section + '/' + key] = variant
        if _layers is not None:
            if not snapshot.matches(capture_layers(lines, None, env, identity, deadline)):
                raise ValueError('Registry layers changed while capturing the policy view')
            _layers.append(snapshot)
        return result


class RegistryProfileView:
    """Read registry values from a fixed profile view; delegate GPP/state unchanged."""

    def __init__(self, storage, uid=None, *, timeout=30, contextual=False, managed=None,
                 policy_snapshot=None):
        self._storage = storage
        self.uid = uid
        self._variants = {}
        self._original_values = {}
        self._layers = []
        self._alias_choices = {}
        self._alias_assignments = {}
        self._timeout = timeout
        self._policy_snapshot = self._machine_snapshot = None
        if managed is not None and getattr(storage, 'get_dictionary_from_dconf_file_db', None) is not None:
            from .policy_snapshot import PolicySnapshot
            from .managed_scope import MANIFEST
            self._policy_snapshot = policy_snapshot or PolicySnapshot.read(uid)
            expected_path = Path('/etc/dconf/db/policy' + ('' if uid is None else str(uid)))
            if self._policy_snapshot.path != expected_path:
                raise ValueError('Policy snapshot target does not match registry view')
            self._policy_snapshot.validate()
            if (policy_snapshot is None and MANIFEST in managed and
                    without_windows_ca_snapshot(managed) !=
                    without_windows_ca_snapshot(self._policy_snapshot.data)):
                raise ValueError('Accepted policy changed before profile capture; retry policy')
            managed = self._policy_snapshot.data
            if contextual and uid is not None:
                self._machine_snapshot = PolicySnapshot.read()
                from .branch_filter import check_cached_branch
                check_cached_branch(self._machine_snapshot.data, target='Machine')
        self._registry = (self._read(uid, timeout=timeout, _variants=self._variants, _layers=self._layers)
                           if contextual else self._read(uid, timeout=timeout))
        self._managed = copy.deepcopy(managed)
        self._managed_data = None
        self._scope = None
        if managed is not None:
            from .managed_scope import assignment_paths, resource_aliases, select_registry
            from ..frontend.applier_frontend import check_windows_mapping_enabled
            aliases_uid = uid if check_windows_mapping_enabled(StorageAdapter(data=self._registry)) else None
            self._scope = resource_aliases(assignment_paths(managed), aliases_uid)
            self._registry = select_registry(self._registry, self._scope)
            self._managed_data = copy.deepcopy(managed)
        self._current_registry = copy.deepcopy(self._registry)
        self._registry_flat = flatten_dictionary(self._registry)
        self._contextual = contextual
        self._machine_registry = (self._read(None, timeout=timeout, **(
            {'_layers': []} if contextual else {})) if uid is not None else None)
        self.validate_snapshot()

    def validate_snapshot(self):
        for snapshot in (self._policy_snapshot, self._machine_snapshot):
            if snapshot is not None:
                snapshot.validate()

    def validate_machine_snapshot(self):
        snapshot = self._machine_snapshot if self.uid is not None else self._policy_snapshot
        if snapshot is not None:
            snapshot.validate()

    def machine_policy_context(self):
        """Authority of the fixed Machine dependency, never the User projection."""
        from .managed_scope import assignment_context
        if self.uid is None:
            data = self._managed_data
        elif self._machine_snapshot is not None:
            if self._machine_snapshot.content is None:
                raise ValueError('Machine policy publication is unavailable')
            data = self._machine_snapshot.data
        else:
            raise ValueError('Machine policy authority is unavailable')
        return assignment_context(data)

    @staticmethod
    def _read(uid, *, timeout, _variants=None, _layers=None):
        options = {'_variants': _variants} if _variants is not None else {}
        if _layers is not None:
            options['_layers'] = _layers
        return read_registry_profile(uid, timeout=timeout, **options)

    def resolve_aliases(self, groups):
        """Select one assignment per OS resource without changing plugin inputs."""
        if not self._contextual:
            raise ValueError('Resource aliases require a contextual registry view')
        from .registry_aliases import resolve_aliases
        selected = resolve_aliases(self._layers[0], groups, timeout=self._timeout)
        for resource, (paths, _) in groups.items():
            choice = selected[resource]
            for path in paths:
                self._alias_choices[path.casefold()] = None if choice is None else choice.path.casefold()
                self._alias_assignments.pop(path.casefold(), None)
            if choice is not None:
                self._alias_assignments[choice.path.casefold()] = choice
        return selected

    def assignment_active(self, path):
        from .managed_scope import registry_identity
        path = path.replace('\\', '/').strip('/')
        folded = path.casefold()
        if self._scope is not None and registry_identity(path) not in self._scope and not folded.startswith(
                'software/basealt/policies/gpupdate/'):
            return False
        return self._alias_choices.get(folded, folded) == folded

    def add_restoration(self, path, value):
        """Private CLI input, never included in the plugins' current-GPO snapshot."""
        path = path.replace('\\', '/').strip('/')
        section, _, key = path.rpartition('/')
        if self._scope is not None:
            from .managed_scope import registry_identity
            self._scope = self._scope | {registry_identity(path)}
        self._registry.setdefault(section, {})[key] = value.unpack()
        self._registry_flat = flatten_dictionary(self._registry)
        self._variants[path] = value
        self._original_values[path.casefold()] = value
        self._alias_choices[path.casefold()] = path.casefold()
        self._alias_assignments.pop(path.casefold(), None)

    def handler_required(self, name):
        if self._scope is None:
            return True
        lifecycle = self.__dict__.get('managed_lifecycle')
        if lifecycle is not None and name in ('control', 'gsettings', 'firefox', 'thunderbird',
                                              'chromium', 'yandex_browser'):
            return lifecycle.required(name)
        if lifecycle is not None and name == 'kde' and self.uid is None:
            return lifecycle.required(name)
        from ..handler_catalog import builtin_handlers
        spec = builtin_handlers().get(name)
        branches = spec.branches if spec is not None else ()
        if name == 'laps_applier':
            branches = ('Software/BaseALT/Policies/Laps',
                        'SOFTWARE/Microsoft/Windows/CurrentVersion/Policies/LAPS')
        if name == 'cifs':
            branches = tuple('Software/BaseALT/Policies/GPUpdate/' + field for field in
                              ('DriveMapsHome', 'DriveMapsHomeUser', 'TimeoutAutofs',
                               'TimeoutAutofsUser', 'CifsaclDisable', 'DriveMapsHomeDisableNet',
                               'DriveMapsHomeDisableNetUser', 'DriveMapsName', 'DriveMapsNameUser'))
        current = any(within_branch(path, branch.casefold()) for path in self._scope for branch in branches)
        if name == 'polkit':
            from .managed_scope import assignment_context
            # Empty input must reach the legacy fixed-name cleanup. A partial
            # local view cannot safely replace a shared domain rule file.
            _, complete = assignment_context(self._managed_data)
            return complete
        if current:
            return True
        if (name == 'shortcuts' and self.uid is not None and
                self.get_key_value('/Software/BaseALT/Policies/GPUpdate/ShortcutsMerge')):
            return True
        preference = {'scripts': 'Scripts', 'files': 'Files', 'folders': 'Folders',
                      'ini': 'Inifiles', 'envvar': 'Environmentvariables', 'cifs': 'Drives',
                      'cups': 'Printers', 'shortcuts': 'Shortcuts', 'networkshare': 'Networkshares',
                      'systemd': 'Services'}.get(name)
        if preference is not None:
            from ast import literal_eval
            for section, fields in (self._managed_data or {}).items():
                if section.removeprefix('Previous/').startswith('Software/BaseALT/Policies/Preferences/'):
                    value = fields.get(preference)
                    if isinstance(value, str):
                        try:
                            value = literal_eval(value)
                        except (ValueError, SyntaxError):
                            return True
                    if value:
                        return True
        return False

    def __getattr__(self, name):
        return getattr(self._storage, name)

    def get_storage(self, dictionary=None):
        if dictionary is not None:
            return copy.deepcopy(dictionary)
        return self._overlay(self._managed_data if self._managed_data is not None else self._storage.get_storage())

    def _overlay(self, managed, registry=None):
        data = {section: copy.deepcopy(values)
                for section, values in without_branch_metadata(managed).items()
                if not _registry_section(section)}
        data.update(copy.deepcopy(self._registry if registry is None else registry))
        return data

    def get_policy_data(self, uid=None):
        if uid != self.uid:
            if self._contextual:
                if uid is not None:
                    raise ValueError('Registry view cannot read another user target')
                path = Path('/etc/dconf/db/policy')
                managed = (self._machine_snapshot.data if self._machine_snapshot is not None else
                           self._storage.get_dictionary_from_dconf_file_db(strict=True)
                           if path.exists() or path.is_symlink() else {})
                registry = self._machine_registry
                if self._scope is not None:
                    from .managed_scope import assignment_paths, resource_aliases, select_registry
                    paths = assignment_paths(managed, required=(self._machine_snapshot.content is not None
                                             if self._machine_snapshot is not None else
                                             path.exists() or path.is_symlink()))
                    registry = select_registry(registry, resource_aliases(paths))
                return self._plugin_snapshot(managed, registry)
            # Cross-target GPP/ownership dependencies retain their legacy source.
            return self._storage.get_policy_data(uid)
        managed = (self._managed_data if self._managed_data is not None else
                   self._storage.get_dictionary_from_dconf_file_db(uid, strict=True))
        return self._plugin_snapshot(managed, self._current_registry, machine=uid is None)

    def _plugin_snapshot(self, managed, registry=None, *, machine=True):
        data = self._overlay(managed, registry)
        if vars(self).get('_scope') is not None:
            from .managed_scope import MANIFEST
            data.pop(MANIFEST, None)
        if (CA_MANIFEST_BRANCH in managed and
                data.get(CA_MANIFEST_BRANCH) != managed[CA_MANIFEST_BRANCH]):
            # A lock must not silently downgrade a modern CA snapshot to the
            # legacy flat reader, even when it hides every contribution.
            data[CA_MANIFEST_BRANCH] = {CA_MANIFEST_VALUE: ['invalid']}
        if machine:
            project_windows_ca_snapshot(managed, data)
            return data
        return without_windows_ca_snapshot(data)

    @property
    def global_registry_dict(self):
        return self.get_storage()

    def filter_entries(self, startswith, registry_dict=None):
        return filter_dict_keys(startswith.rstrip('%/\\'),
                                flatten_dictionary(self.get_storage(registry_dict)))

    def filter_hklm_entries(self, startswith):
        # A native array/dictionary is one value, not legacy PReg list entries.
        flat = {section.rstrip('/') + '/' + key: value
                for section, values in self.get_storage().items()
                for key, value in values.items()}
        branch = startswith.rstrip('%/\\')
        selected = filter_dict_keys(branch, flat)
        # A resolved assignment may use a different registry spelling from
        # the caller's branch. Include it exactly once, with its native value.
        selected = {path: value for path, value in selected.items()
                    if path.casefold() not in self._alias_assignments}
        for choice in self._alias_assignments.values():
            if within_branch(choice.path, normalize_path(branch)):
                selected[choice.path] = choice.value.unpack()
        result = gplist()
        for path, value in selected.items():
            if not self.assignment_active(path):
                continue
            entry = PregDconf(path.rpartition('/')[0], path.rpartition('/')[2],
                              find_preg_type(value), copy.deepcopy(value))
            self._decorate_entry(entry, path)
            result.append(entry)
        return result

    def _decorate_entry(self, entry, path):
        choice = self._alias_assignments.get(path.casefold())
        variant = self._variants.get(path) if choice is None else choice.value
        if variant is not None and entry is not None:
            entry.native_variant = variant
            original = self._original_values.get(path.casefold())
            entry.original_value = original is not None and original.equal(variant)

    filter_hkcu_entries = filter_hklm_entries

    def _entry_adapter(self, path, dictionary=None):
        if dictionary is None:
            normalized = path.replace('\\', '/').lstrip('/')
            section, _, name = normalized.rpartition('/')
            if _registry_section(section):
                if normalized in self._registry_flat:
                    value = self._registry_flat[normalized]
                elif name in self._registry.get(section, {}):
                    # Native dictionaries remain readable as one registry value.
                    value = self._registry[section][name]
                else:
                    return StorageAdapter(data={})
                return StorageAdapter(data={section: {name: copy.deepcopy(value)}})
        # GPP/history stay live, and explicit dictionaries retain their contract.
        return StorageAdapter(data=self.get_storage(dictionary))

    def get_entry(self, path, dictionary=None, preg=True):
        normalized = path.replace('\\', '/').strip('/')
        # History is a read-only input for lifecycle/configuration comparisons,
        # not a current assignment. The normal assignment filter stays intact.
        history = normalized.casefold().startswith('previous/')
        if dictionary is None and not history and not self.assignment_active(normalized):
            return None
        choice = self._alias_assignments.get(normalized.casefold()) if dictionary is None else None
        variant = choice.value if choice is not None else None
        if variant is not None:
            value = variant.unpack()
            entry = (PregDconf(normalized.rpartition('/')[0], normalized.rpartition('/')[2],
                               find_preg_type(value), value) if preg else value)
        else:
            entry = self._entry_adapter(path, dictionary).get_entry(path, preg=preg)
        if preg and dictionary is None:
            self._decorate_entry(entry, normalized)
        return entry

    def get_hklm_entry(self, path, dictionary=None):
        return self.get_entry(path, dictionary)

    get_hkcu_entry = get_hklm_entry

    def get_key_value(self, path):
        return self.get_entry(path, preg=False)

    def get_machine_key_value(self, path):
        """Read frozen Machine configuration, never the User projection."""
        if self.uid is None:
            return self.get_key_value(path)
        self.validate_machine_snapshot()
        data = (self.get_policy_data() if self._scope is not None and
                self._machine_snapshot is not None else self._machine_registry)
        return StorageAdapter(data=data).get_key_value(path)

    def check_enable_key(self, path):
        return self._entry_adapter(path).check_enable_key(path)


class RegistryPolicyView(RegistryProfileView):
    """CLI-only policy/policyUID view; standalone SDK defaults are unchanged."""

    @staticmethod
    def _read(uid, *, timeout, _variants=None, _layers=None):
        return read_policy_layers(uid, timeout=timeout, _variants=_variants, _layers=_layers)
