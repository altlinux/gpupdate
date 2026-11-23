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

"""Private execution boundary for the explicit compliance API.

Read-only is a trusted checker contract. A separate interpreter, bounded
transport and an owned process group do not prevent arbitrary trusted writes.
"""

from dataclasses import asdict
import math
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import time

from . import status_wire as wire
from .plugin_registration import PluginRegistration
from .plugin_status import (PluginStatusResult, STATUS_ERROR, STATUS_NOT_IMPLEMENTED,
                            _selected_status_keys, aggregate_status)
from .storage.policy_source import normalize_path, within_branch


DEFAULT_TIMEOUT = 5.0
MAX_OUTPUT_BYTES = 64 * 1024
CLEANUP_TIMEOUT = 0.25


def _failure(name, detail, keys=None):
    if keys:
        return aggregate_status(name, keys, [], status=STATUS_ERROR, detail=detail)
    return PluginStatusResult(name, STATUS_ERROR, detail=detail)


def _prepare(entry, uid, registry_path, keys, timeout):
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('Invalid status timeout')
    if uid is not None and (type(uid) is not int or uid <= 0):
        raise ValueError('Invalid user UID')
    context = 'machine' if uid is None else 'user'
    if context not in entry.contexts:
        raise ValueError('Unsupported execution context')
    if uid is not None and (os.getuid() != os.geteuid() or os.geteuid() not in (0, uid)):
        raise PermissionError('Invalid user execution identity')
    if registry_path is not None and (type(registry_path) is not str or len(registry_path) > wire.MAX_BYTES):
        raise ValueError('Invalid status registry path')
    branches = [normalize_path(registry_path)] if registry_path is not None else list(entry.branches)
    selected = _selected_status_keys(keys) if keys is not None else None
    if selected and any(not any(within_branch(key, branch) for branch in branches) for key in selected):
        raise ValueError('Status keys outside the selected branches')
    return branches, selected


def observe_in_worker(entry, data, username, branches, keys, *, plugin_dir,
                      builtin_name=None):
    """Invoke only a declared public checker, after worker identity setup."""
    from . import applier_plugin_runner as api
    from .plugin.plugin import plugin as PluginBase

    stage = 'import'
    try:
        api.PLUGIN_DIR = Path(plugin_dir)
        runner = api.ApplierPluginRunner(registrations=[entry])
        if builtin_name is not None:
            import importlib
            from .handler_catalog import builtin_handlers
            spec = builtin_handlers().get(builtin_name)
            if (spec is None or entry.name != spec.name or
                    entry.status_factory != spec.status_factory or
                    entry.branches != spec.branches or
                    entry.contexts != spec.contexts):
                raise ValueError('Invalid built-in checker route')
            module = importlib.import_module('gpoa_lib.builtin_status')
        else:
            module = runner._load_module(entry)
        stage = 'factory'
        factory = getattr(module, entry.status_factory, None)
        if not callable(factory):
            raise TypeError('Missing status factory')
        branch = branches[0] if len(branches) == 1 else None
        obj = factory(data, username=username, registry_path=branch,
                      execution_context=runner.execution_context)
        if not isinstance(obj, PluginBase) or obj.execution_context is not runner.execution_context:
            raise TypeError('Status factory must return a context-aware plugin')
        if obj.file_cache is not None:
            raise TypeError('Status factory must not attach a file cache')
        stage = 'checker'
        result = obj.status()
        if type(result) is not PluginStatusResult:
            raise TypeError('Expected PluginStatusResult')
        stage = 'report'
        result = PluginStatusResult.from_dict(result.to_dict())
        return aggregate_status(entry.name, keys, result.items,
                                status=result.status, detail=result.detail,
                                metadata=result.metadata)
    except (Exception, SystemExit) as exc:
        return _failure(entry.name, 'Status {} failed ({})'.format(
            stage, type(exc).__name__), keys)


def check_in_worker(request, username, send):
    """Read, select and construct only after worker identity setup."""
    if request.get('batch'):
        from .batch_status import check_batch_in_worker
        check_batch_in_worker(request, username, send)
        return
    from .storage.policy_source import read_policy_data, select_policy_data

    entry = PluginRegistration(**request['entry'])
    keys, sent_keys = None, False
    try:
        profile_timeout = (min(30, request['profile_deadline'] - time.monotonic())
                           if request.get('registry_profile', False) else 30)
        data = select_policy_data(read_policy_data(
            request['data'], request['db_name'], request['uid'],
            db_dir=Path(request['db_dir']), db_path=request.get('db_path'),
            registry_profile=request.get('registry_profile', False),
            profile_timeout=profile_timeout, profile_worker=True,
            profile_branches=request['branches']),
            request['branches'], request['keys'])
        keys = request['keys'] if request['keys'] is not None else [
            section + '/' + leaf for section, values in data.items()
            for leaf in values]
        keys = _selected_status_keys(keys)
        send(keys)
        sent_keys = True
        result = observe_in_worker(
            entry, data, username, request['branches'], keys,
            plugin_dir=request['plugin_dir'],
            builtin_name=request.get('builtin'))
        send(result.to_dict())
    except (Exception, SystemExit) as exc:
        if not sent_keys:
            send([])
        result = _failure(entry.name, 'Status source failed ({})'.format(
            type(exc).__name__), keys)
        send(result.to_dict())


class _Frames:
    def __init__(self):
        self.buffer = bytearray()
        self.values = []

    def feed(self, chunk):
        self.buffer.extend(chunk)
        while len(self.buffer) >= 8:
            size = int.from_bytes(self.buffer[:8], 'big')
            if size > wire.MAX_BYTES or len(self.values) >= 2:
                raise ValueError('Invalid status result frame')
            if len(self.buffer) < size + 8:
                return
            self.values.append(wire.decode(bytes(self.buffer[8:size + 8])))
            del self.buffer[:size + 8]
        if len(self.values) == 2 and self.buffer:
            raise ValueError('Trailing status result data')


def _known_selection(value, branches, selected):
    if type(value) is not list:
        raise ValueError('Invalid status selection')
    if not value:
        return None
    known = _selected_status_keys(value)
    if any(not any(within_branch(key, branch) for branch in branches) for key in known):
        raise ValueError('Foreign status selection')
    if selected is not None and [key.casefold() for key in known] != [key.casefold() for key in selected]:
        raise ValueError('Status selection changed')
    return known


def _live_group(group):
    for path in Path('/proc').iterdir():
        if not path.name.isdecimal():
            continue
        try:
            fields = (path / 'stat').read_text().rsplit(') ', 1)[1].split()
            if int(fields[2]) == group and fields[0] not in ('Z', 'X'):
                return True
        except (OSError, ValueError, IndexError):
            continue
    return False


def _exchange(request, deadline, branches, selected):
    payload = wire.encode(request)
    if time.monotonic() >= deadline:
        raise TimeoutError('Status deadline exceeded')
    rfd, wfd = os.pipe()
    child = None
    streams = []
    known = selected
    try:
        environment = {key: os.environ[key] for key in ('HOME', 'USER', 'LOGNAME', 'LANG', 'LC_ALL')
                       if key in os.environ}
        # Keep a fixed system PATH, including helpers used by control facilities.
        environment.update(PATH='/usr/sbin:/usr/bin:/sbin:/bin',
                           PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1')
        child = subprocess.Popen([sys.executable, '-I', '-B', str(Path(__file__).with_name('status_worker.py')),
                                  str(wfd)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, pass_fds=(wfd,), start_new_session=True,
                                 env=environment, cwd='/')
        os.close(wfd)
        wfd = None
        streams = [child.stdin, child.stdout, child.stderr]
        frames, output_bytes, offset = _Frames(), 0, 0
        with selectors.DefaultSelector() as selector:
            for stream, event, kind in ((child.stdin, selectors.EVENT_WRITE, 'request'),
                                        (child.stdout, selectors.EVENT_READ, 'output'),
                                        (child.stderr, selectors.EVENT_READ, 'output')):
                os.set_blocking(stream.fileno(), False)
                selector.register(stream, event, kind)
            os.set_blocking(rfd, False)
            selector.register(rfd, selectors.EVENT_READ, 'result')
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Status deadline exceeded')
                for key, _events in selector.select(min(remaining, 0.05)):
                    fd = key.fd
                    if key.data == 'request':
                        count = os.write(fd, payload[offset:offset + 65536])
                        offset += count
                        if offset == len(payload):
                            selector.unregister(key.fileobj)
                            child.stdin.close()
                    else:
                        chunk = os.read(fd, 65536)
                        if not chunk:
                            selector.unregister(key.fileobj)
                        elif key.data == 'result':
                            frames.feed(chunk)
                            if frames.values:
                                known = _known_selection(frames.values[0], branches, selected) or selected
                        else:
                            output_bytes += len(chunk)
                            if output_bytes > MAX_OUTPUT_BYTES:
                                raise ValueError('Status worker output limit exceeded')
                # Observe exit without reaping: keep ownership of the PID/PGID
                # until the group is stopped in finally, even after success.
                exited = os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
                if exited is not None:
                    # Descendants can keep pipes readable after worker exit.
                    # Final reads share the original deadline and output budget.
                    while True:
                        if time.monotonic() >= deadline:
                            raise TimeoutError('Status deadline exceeded')
                        try:
                            chunk = os.read(rfd, 65536)
                        except BlockingIOError:
                            break
                        if not chunk:
                            break
                        frames.feed(chunk)
                    for stream in (child.stdout, child.stderr):
                        while True:
                            if time.monotonic() >= deadline:
                                raise TimeoutError('Status deadline exceeded')
                            try:
                                chunk = os.read(stream.fileno(), 65536)
                            except BlockingIOError:
                                break
                            if not chunk:
                                break
                            output_bytes += len(chunk)
                            if output_bytes > MAX_OUTPUT_BYTES:
                                raise ValueError('Status worker output limit exceeded')
                    if exited.si_code != os.CLD_EXITED or exited.si_status != 0 or len(frames.values) != 2:
                        raise ValueError('Status worker exited without a complete report')
                    control, raw = frames.values
                    verified = _known_selection(control, branches, selected)
                    result = PluginStatusResult.from_dict(raw)
                    if result.name != request['entry']['name']:
                        raise ValueError('Status report identity changed')
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Status deadline exceeded')
                    if verified:
                        return aggregate_status(result.name, verified, result.items, status=result.status,
                                                detail=result.detail, metadata=result.metadata)
                    if result.status != STATUS_ERROR or result.items:
                        raise ValueError('Status result has no verified selection')
                    return result
    except (Exception, SystemExit) as exc:
        detail = ('Status deadline exceeded' if isinstance(exc, TimeoutError) else
                  'Status execution failed ({})'.format(type(exc).__name__))
        return _failure(request['entry']['name'], detail, known)
    finally:
        try:
            if child is not None:
                cleanup_deadline = time.monotonic() + CLEANUP_TIMEOUT
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait(timeout=CLEANUP_TIMEOUT)
                while _live_group(child.pid):
                    remaining = cleanup_deadline - time.monotonic()
                    if remaining <= 0:
                        raise RuntimeError('Owned status process group did not stop')
                    time.sleep(min(remaining, 0.01))
        finally:
            for stream in streams:
                stream.close()
            os.close(rfd)
            if wfd is not None:
                os.close(wfd)


def execute_status(entry, data=None, db_name=None, uid=None, registry_path=None,
                   keys=None, *, timeout=DEFAULT_TIMEOUT,
                   plugin_dir=Path('/usr/lib/gpoa/plugins'),
                   db_dir=Path('/etc/dconf/db'), builtin_name=None, db_path=None,
                   registry_profile=False):
    """Private SDK boundary; all plugin code and blocking readers run in exec."""
    started = time.monotonic()
    selected = None
    try:
        branches, selected = _prepare(entry, uid, registry_path, keys, timeout)
        deadline = started + timeout
        if entry.status_factory is None:
            if selected:
                return aggregate_status(
                    entry.name, selected, [], status=STATUS_NOT_IMPLEMENTED,
                    detail='No read-only status factory is declared')
            return PluginStatusResult(entry.name, STATUS_NOT_IMPLEMENTED,
                                      detail='No read-only status factory is registered; source was not read')
        request = {'entry': asdict(entry), 'data': data, 'db_name': db_name,
                   'db_path': db_path,
                   'registry_profile': registry_profile, 'profile_deadline': deadline,
                   'uid': uid, 'branches': branches, 'keys': selected,
                   'plugin_dir': str(plugin_dir), 'db_dir': str(db_dir),
                   'builtin': builtin_name}
        # Registration tuples are trusted metadata, not implicit conversions of
        # policy values. Policy list/dict/scalar types remain exact JSON types.
        request['entry']['branches'] = list(entry.branches)
        request['entry']['contexts'] = list(entry.contexts)
        request['entry']['required_keys'] = list(entry.required_keys)
        return _exchange(request, deadline, branches, selected)
    except (Exception, SystemExit) as exc:
        if isinstance(exc, TimeoutError):
            detail = 'Status deadline exceeded'
        else:
            detail = 'Status execution failed ({})'.format(type(exc).__name__)
        return _failure(entry.name, detail, selected)
