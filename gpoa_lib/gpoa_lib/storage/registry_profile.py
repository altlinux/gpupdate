# GPOA - GPO Applier for Linux
# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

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
import time

from .dconf_registry import (decode_dconf_path, decode_dconf_segment,
                             filter_dict_keys, flatten_dictionary, gplist)
from .policy_source import normalize_path, within_branch
from .storage_adapter import StorageAdapter


_EXCLUDED = ('Software/BaseALT/Policies/Preferences',
             'Software/BaseALT/Policies/GpoPriority')
_MAX_DUMP_BYTES = 16 * 1024 * 1024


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
    env = dict(env, DCONF_PROFILE=str(profile))
    output = bytearray()
    diagnostic = False
    size = 0
    failed = True
    with subprocess.Popen(['/usr/bin/dconf', *arguments], env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, start_new_session=not worker,
                          **identity) as process:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                selector.register(process.stderr, selectors.EVENT_READ)
                while selector.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError('Registry profile read deadline exceeded')
                    for key, _ in selector.select(remaining):
                        chunk = os.read(key.fd, 65536)
                        if not chunk:
                            selector.unregister(key.fileobj)
                            continue
                        size += len(chunk)
                        if size > _MAX_DUMP_BYTES:
                            raise ValueError('Registry profile output limit exceeded')
                        if key.fileobj is process.stdout:
                            output.extend(chunk)
                        else:
                            diagnostic = True
            process.wait(timeout=max(0, deadline - time.monotonic()))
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
    return output.decode('utf-8')


def _read_file(path, limit):
    resolved = path.resolve(strict=True)
    for parent in set((*path.parents, *resolved.parents)):
        info = parent.stat()
        if (os.geteuid() == 0 and info.st_uid != 0) or info.st_mode & 0o022:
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
    for raw in _read_file(profile, 64 * 1024).decode('utf-8').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        kind, _, name = line.partition(':')
        if (not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', name) or
                name in ('.', '..') or kind not in ('system-db', 'user-db') or
                (kind == 'user-db' and (uid is None or lines))):
            raise ValueError('Invalid or unsupported registry profile entry')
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
            keyfile.load_from_data(text, len(text.encode('utf-8')), GLib.KeyFileFlags.NONE)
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


def _read_profile(profile, uid, timeout, *, worker=False):
    if type(timeout) not in (int, float) or timeout <= 0 or not math.isfinite(timeout):
        raise ValueError('Registry profile timeout must be positive and finite')
    env, identity = _identity(uid)
    deadline = time.monotonic() + timeout
    lines = _profile_lines(profile, uid)
    literals = _read_literals(profile, deadline, env, identity, worker=worker)
    privileged = os.geteuid() == 0 and any(line.startswith('user-db:') for line in lines)
    from gi.repository import GLib
    result = {}
    try:
        for (section, key), (native_path, literal) in literals.items():
            variant = GLib.Variant.parse(None, literal, None, None)
            if privileged:
                # ALT's mandatory user profile can override DCONF_PROFILE. Read
                # defaults through dconf itself rather than a derived profile.
                default = _run_dconf(profile, ['read', '-d', native_path], deadline, env, identity,
                                     worker=worker)
                if not default.strip() or not variant.equal(
                        GLib.Variant.parse(None, default, None, None)):
                    raise PermissionError('User database overrides cannot feed privileged appliers')
            result.setdefault(section, {})[key] = variant.unpack()
    except GLib.Error:
        raise ValueError('Invalid registry profile value') from None
    return result


def read_registry_profile(uid=None, *, timeout=30, _worker=False):
    """Capture registry parameters without consulting mutable GPO storage.

    Status calls this only after establishing the worker's target identity.
    Its subprocesses must remain in that worker's owned process group.
    """
    profile = (Path('/etc/dconf/profile/system') if uid is None
               else Path('/run/dconf/user') / str(uid))
    return _read_profile(profile, uid, timeout, worker=_worker)


class RegistryProfileView:
    """Read registry values from a fixed profile view; delegate GPP/state unchanged."""

    def __init__(self, storage, uid=None, *, timeout=30):
        self._storage = storage
        self.uid = uid
        self._registry = read_registry_profile(uid, timeout=timeout)

    def __getattr__(self, name):
        return getattr(self._storage, name)

    def get_storage(self, dictionary=None):
        if dictionary is not None:
            return copy.deepcopy(dictionary)
        return self._overlay(self._storage.get_storage())

    def _overlay(self, managed):
        data = {section: copy.deepcopy(values)
                for section, values in managed.items()
                if not _registry_section(section)}
        data.update(copy.deepcopy(self._registry))
        return data

    def get_policy_data(self, uid=None):
        if uid != self.uid:
            # Cross-target GPP/ownership dependencies retain their legacy source.
            return self._storage.get_policy_data(uid)
        managed = self._storage.get_dictionary_from_dconf_file_db(uid, strict=True)
        return self._overlay(managed)

    @property
    def global_registry_dict(self):
        return self.get_storage()

    def filter_entries(self, startswith, registry_dict=None):
        return filter_dict_keys(startswith.rstrip('%/\\'),
                                flatten_dictionary(self.get_storage(registry_dict)))

    def filter_hklm_entries(self, startswith):
        return gplist(StorageAdapter(data=self.get_storage()).filter_hklm_entries(startswith))

    filter_hkcu_entries = filter_hklm_entries

    def get_entry(self, path, dictionary=None, preg=True):
        return StorageAdapter(data=self.get_storage(dictionary)).get_entry(path, preg=preg)

    def get_hklm_entry(self, path, dictionary=None):
        return self.get_entry(path, dictionary)

    get_hkcu_entry = get_hklm_entry

    def get_key_value(self, path):
        return self.get_entry(path, preg=False)

    def check_enable_key(self, path):
        return StorageAdapter(data=self.get_storage()).check_enable_key(path)
