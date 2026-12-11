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

"""Explicit OS readers for CLI original-state capture, before applier creation.

Standalone SDK execution/status never invokes this coordinator implicitly.
"""

import configparser
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from .applier_frontend import check_enabled, check_windows_mapping_enabled
from ..storage.original_state import (
    OriginalRequest, OriginalStateError, original_state_error,
)
from ..storage.registry_profile import _identity
from .gsettings_mapping import WINDOWS_GSETTINGS


GSETTINGS = 'Software/BaseALT/Policies/gsettings'
CONTROL = 'Software/BaseALT/Policies/Control'
BROWSERS = {
    'firefox': ('FirefoxApplier', 'Software/Policies/Mozilla/Firefox',
                (('/etc/firefox/policies/policies.json', ''),)),
    'thunderbird': ('ThunderbirdApplier', 'Software/Policies/Mozilla/Thunderbird',
                    (('/etc/thunderbird/policies/policies.json', ''),)),
    'chromium': ('ChromiumApplier', 'Software/Policies/Google/Chrome',
                 (('/etc/chromium/policies/managed/policies.json', ''),
                  ('/etc/chromium/policies/recommended/policies.json', '/Recommended'))),
    'yandex_browser': ('YandexBrowserApplier', 'Software/Policies/YandexBrowser',
                       (('/etc/opt/yandex/browser/policies/managed/policies.json', ''),
                        ('/etc/opt/yandex/browser/policies/recommended/policies.json', '/Recommended'))),
}
SUPPORTED_HANDLERS = ('control', 'gsettings', *BROWSERS, 'kde')


def _flat(storage, *, effective=True):
    return {section.rstrip('/') + '/' + key: value
            for section, values in storage.get_storage().items()
            for key, value in values.items() if section.casefold().startswith('software/')
            and (not effective or getattr(storage, '_contextual', False) is not True or
                 storage.assignment_active(section.rstrip('/') + '/' + key))}


def _under(path, branch):
    return path.casefold().startswith(branch.casefold().rstrip('/') + '/')


def pending_original_paths(data, known, *, is_machine):
    """List new policy inputs whose handlers must capture before changing them."""
    branches = [GSETTINGS]
    aliases = set()
    if is_machine:
        branches.extend((CONTROL, GSETTINGS + 'Locks', *(entry[1] for entry in BROWSERS.values())))
        from .kde_state import KDE, KDE_LOCKS
        branches.extend((KDE, KDE_LOCKS))
    else:
        aliases = {path.casefold() for path in WINDOWS_GSETTINGS}
    from ..storage.managed_scope import registry_identity
    historical = {registry_identity(path) for path in known}
    pending = set()
    for branch, values in data.items():
        if not isinstance(values, dict) or not branch.casefold().startswith('software/'):
            continue
        for key in values:
            path = branch + '/' + key
            folded = path.casefold()
            if is_machine and folded == 'software/basealt/policies/kde/plasma/update':
                continue  # User refresh control, not a Machine configuration entry.
            if (registry_identity(path) not in historical and
                    (folded in aliases or any(_under(path, candidate) for candidate in branches))):
                pending.add(registry_identity(path))
    return sorted(pending)


def _variant_string(value):
    from gi.repository import GLib
    return GLib.Variant('s', value)


class ControlObservationError(OriginalStateError):
    """Only a validated facility and constructed, value-free reason are public."""

    def __init__(self, facility, operation, reason):
        self.diagnostic = 'Control {} {}: {}'.format(facility, operation, reason)
        super().__init__(self.diagnostic)


def read_control(name):
    from .appliers.control import (
        control, control_subst, encode_control_state, ControlCommandError, ControlUnavailableError,
    )
    facility = control_subst(name)
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.+\-]{0,254}', facility):
        raise ValueError('Invalid control facility')
    reader = control.__new__(control)
    reader.control_name = facility
    def query(action=None):
        operation = action or 'status'
        try:
            output, error = reader._run_control(action, timeout=3)
        except ControlUnavailableError:
            raise
        except ControlCommandError as exc:
            reason = ('timed out after {} seconds'.format(exc.timeout) if exc.timeout is not None else
                      'failed (exit code {})'.format(exc.returncode))
            raise ControlObservationError(facility, operation, reason) from exc
        except Exception as exc:
            raise ControlObservationError(facility, operation, type(exc).__name__) from exc
        if error:
            raise ControlObservationError(facility, operation, 'reported diagnostic output')
        if len(output) > 64 * 1024:
            raise ControlObservationError(facility, operation, 'response exceeds the output limit')
        try:
            return output.decode('utf-8').strip()
        except UnicodeDecodeError as exc:
            raise ControlObservationError(facility, operation, 'invalid UTF-8 response') from exc
    lines = query('list').splitlines()
    available = lines[0].split() if lines else []
    current = query()
    if not available or current not in available:
        raise ControlObservationError(facility, 'status', 'did not report a reversible current state')
    value = encode_control_state(current)
    if isinstance(value, tuple):
        from gi.repository import GLib
        return GLib.Variant('(ss)', value)
    return _variant_string(value)


_GSETTINGS_READER = '''
import json,sys
from gi.repository import Gio
schema,key,user=json.loads(sys.argv[1])
source=Gio.SettingsSchemaSource.get_default()
definition=source.lookup(schema,True) if source is not None else None
if definition is None or not definition.has_key(key):
    print(json.dumps({'supported':False}))
else:
    settings=Gio.Settings.new_full(definition,None,None)
    value=settings.get_user_value(key) if user else settings.get_default_value(key)
    print(json.dumps({'supported':True,'literal':None if value is None else value.print_(True)}))
'''


def read_gsetting(schema, key, uid=None):
    from gi.repository import GLib
    if uid is None:
        env, identity = _identity(uid)
        env['DCONF_PROFILE'] = 'system'
    else:
        # The privileged User writer starts with a clean environment. Observe
        # the same default backend/schema/profile, not the administrator's.
        from .user_gsettings import user_environment
        env, identity = user_environment(uid)
    done = subprocess.run([sys.executable, '-I', '-B', '-c', _GSETTINGS_READER,
                           json.dumps([schema, key, uid is not None])],
                          env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=10, check=True, **identity)
    if done.stderr or len(done.stdout) > 1024 * 1024:
        raise OriginalStateError('Cannot read GSettings original state')
    result = json.loads(done.stdout)
    if not result['supported']:
        raise OriginalStateError('GSettings schema/key is unavailable')
    return (None if result['literal'] is None else
            GLib.Variant.parse(None, result['literal'], None, None))


def _valid_browser_policy_name(key):
    return bool(key) and not key.startswith('.') and not any(char in key for char in '/\\\x00\r\n')


def _browser_payload(content, handler):
    payload = json.loads(content)
    if type(payload) is not dict:
        raise OriginalStateError('Browser original JSON must be an object')
    if handler in ('firefox', 'thunderbird'):
        if any(key != 'policies' for key in payload):
            raise OriginalStateError('Browser file contains unsupported top-level data')
        payload = payload.get('policies', {})
        if type(payload) is not dict:
            raise OriginalStateError('Browser policies must be a JSON object')
    if not all(_valid_browser_policy_name(key) for key in payload):
        raise OriginalStateError('Browser policy name cannot be represented in the registry')
    # The stored values must be usable as UTF-8 JSON by the browser applier.
    json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')
    return payload


def _json_snapshot(filename, handler):
    path = Path(filename)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (not stat.S_ISREG(info.st_mode) or info.st_size > 4 * 1024 * 1024 or
            not info.st_mode & stat.S_IROTH):
        raise OriginalStateError('Browser original is not a bounded public regular file')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        content = stream.read(4 * 1024 * 1024 + 1)
    if len(content) > 4 * 1024 * 1024:
        raise OriginalStateError('Browser original exceeds size limit')
    _browser_payload(content, handler)
    from gi.repository import GLib
    return GLib.Variant('ay', list(content))


class _AliasPreparation:
    @staticmethod
    def _control_aliases(storage):
        from .appliers.control import control_subst

        groups = {}
        for path in _flat(storage, effective=False):
            if not _under(path, CONTROL):
                continue
            facility = control_subst(path.rpartition('/')[2])
            paths = groups.setdefault(facility, set())
            paths.add(path)
            paths.update(CONTROL + '/' + leaf for leaf in (facility, facility.replace('+', '_'))
                         if control_subst(leaf) == facility)
        return {resource: (tuple(sorted(paths)), None) for resource, paths in groups.items()}

    @staticmethod
    def _prepare_gsettings_aliases(storage):
        data = {path.casefold() for path in _flat(storage, effective=False)}
        groups = {}
        for alias, (schema, key) in WINDOWS_GSETTINGS.items():
            canonical = GSETTINGS + '/' + schema + '.' + key
            if {alias.casefold(), canonical.casefold()} & data:
                groups['gsettings:' + schema + ':' + key] = ((canonical, alias), canonical)
        storage.resolve_aliases(groups)

    def prepare_aliases(self, storage):
        """Prepare only enabled supported handlers on a fixed contextual view."""
        if getattr(storage, '_contextual', False) is not True:
            return {}
        failures = {}
        if self.uid is None and check_enabled(storage, 'ControlApplier', False):
            try:
                storage.resolve_aliases(self._control_aliases(storage))
            except Exception as exc:
                failures['control'] = 'Control alias resolution failed: ' + type(exc).__name__
        if (self.uid is not None and check_enabled(storage, 'GSettingsApplierUser', False)
                and check_windows_mapping_enabled(storage)):
            try:
                self._prepare_gsettings_aliases(storage)
            except Exception as exc:
                failures['gsettings'] = 'GSettings alias resolution failed: ' + type(exc).__name__
        return failures

    def user_alias_conflict(self, storage):
        """Resolve supported User aliases before any OS capture or assignment."""
        if self.uid is None or not check_enabled(storage, 'GSettingsApplierUser', False):
            return None
        if (not check_windows_mapping_enabled(storage) or
                getattr(storage, '_contextual', False) is not True):
            return None
        try:
            self._prepare_gsettings_aliases(storage)
        except Exception as exc:
            return 'GSettings alias resolution failed: ' + type(exc).__name__
        return None


class OriginalCapture(_AliasPreparation):
    """Plan current assignments and explicit restores from private state only."""

    def __init__(self, storage, store, *, uid=None, source='domain', complete=True, records=None):
        self.storage, self.store, self.uid = storage, store, uid
        self.source, self.complete = source, complete
        self.records = store.records() if records is None else records
        self.failures = {}
        self.restorations = {}
        self.machine_restores = {}
        self.kde_restores = {}
        self.kde_group_restores = {}
        self.resets = []
        self._completed = set()
        self._completed_resources = set()
        self.current = set()
        self.unavailable_controls = set()

    @staticmethod
    def _resource(path, uid=None):
        from .appliers.control import control_subst
        folded = path.casefold()
        if uid is None:
            from .kde_state import KDE, KDE_LOCKS, key_resource
            if _under(path, KDE) or _under(path, KDE_LOCKS):
                if folded == (KDE + '/Plasma/Update').casefold():
                    return None, None
                try:
                    return 'kde', key_resource(path)
                except ValueError:
                    # Preserve handler membership, but let KDE preparation
                    # reject this input without aborting unrelated handlers.
                    return 'kde', 'kde:invalid:' + path
        if _under(path, CONTROL):
            return 'control', 'control:' + control_subst(path.rpartition('/')[2]).casefold()
        if _under(path, GSETTINGS) or _under(path, GSETTINGS + 'Locks'):
            schema, separator, key = path.rpartition('/')[2].rpartition('.')
            if not schema or not separator or not key:
                raise OriginalStateError('Invalid GSettings policy key')
            return 'gsettings', ('gsettings:' + schema + ':' + key).casefold()
        if uid is not None:
            for alias, (schema, key) in WINDOWS_GSETTINGS.items():
                if folded == alias.casefold():
                    return 'gsettings', ('gsettings:' + schema + ':' + key).casefold()
        else:
            for handler, (_, branch, files) in BROWSERS.items():
                for _, suffix in reversed(files):
                    current = branch + suffix
                    if _under(path, current):
                        key = path[len(current) + 1:].split('/')[0]
                        return handler, ('browser:' + handler + suffix + ':').casefold() + key
        return None, None

    @staticmethod
    def _handler(resource):
        if resource.startswith('kde:'):
            return 'kde'
        if resource.startswith('control:'):
            return 'control'
        if resource.startswith('gsettings:'):
            return 'gsettings'
        if resource.startswith('browser:'):
            return resource.split(':', 2)[1].split('/')[0]
        raise OriginalStateError('Unknown private state resource')

    @staticmethod
    def _machine_original(schema, key):
        from gi.repository import Gio, GLib
        definition = Gio.SettingsSchemaSource.get_default().lookup(schema, True)
        if definition is None or not definition.has_key(key) or not definition.get_path():
            raise OriginalStateError('GSettings schema/key is unavailable')
        path = Path('/usr/share/glib-2.0/schemas/zzz_policy.gschema.override')
        config = configparser.ConfigParser(interpolation=None)
        config.optionxform = str
        if path.exists() or path.is_symlink():
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
                raise OriginalStateError('Untrusted GSettings override')
            config.read_string(path.read_text())
        present = config.has_option(schema, key)
        value = GLib.Variant.parse(None, config.get(schema, key), None, None) if present else None
        locks = Path('/etc/dconf/db/policy.d/locks/policy')
        locked = False
        if locks.exists() or locks.is_symlink():
            if locks.is_symlink() or not locks.is_file() or locks.stat().st_size > 1024 * 1024:
                raise OriginalStateError('Untrusted GSettings locks')
            locked = definition.get_path() + key in locks.read_text().splitlines()
        return GLib.Variant('(bssb)', (present, '' if value is None else value.get_type_string(),
                                     '' if value is None else value.print_(True), locked))

    def _requests(self, handler):
        data = _flat(self.storage)
        if handler == 'kde':
            from .kde_state import assignments, observe, observe_group, observe_lock
            snapshots = {}
            requests, groups = [], {}
            current = getattr(self, '_kde_current', None)
            if current is None:
                current = assignments(self.storage, self.records)
            for resource, (target, _, _) in current.items():
                is_lock = resource.startswith('kde:lock:')
                reader = observe_lock if is_lock else observe
                requests.append(OriginalRequest(target.path, resource,
                    lambda target=target, reader=reader: reader(target, snapshots),
                    (target.lock_path,) if is_lock else ()))
                for group in target.group_targets:
                    groups.setdefault(group.resource, (group, target.path))
            requests.extend(OriginalRequest(path, resource,
                lambda group=group: observe_group(group, snapshots))
                for resource, (group, path) in groups.items())
            return requests
        if handler == 'control':
            from .appliers.control import control_subst
            aliases = self._control_aliases(self.storage)
            if getattr(self.storage, '_contextual', False) is True:
                self.storage.resolve_aliases(aliases)
            return [OriginalRequest(path, 'control:' + control_subst(path.rpartition('/')[2]).casefold(),
                                    lambda leaf=path.rpartition('/')[2]: read_control(leaf),
                                    aliases[control_subst(path.rpartition('/')[2])][0])
                    for path in _flat(self.storage) if _under(path, CONTROL)]
        if handler == 'gsettings':
            from gi.repository import Gio
            selected = {}
            for path in data:
                if _under(path, GSETTINGS):
                    schema, _, key = path.rpartition('/')[2].rpartition('.')
                    selected[(schema, key)] = path
                elif self.uid is not None and check_windows_mapping_enabled(self.storage):
                    for alias, target in WINDOWS_GSETTINGS.items():
                        if path.casefold() == alias.casefold():
                            selected.setdefault(target, path)
            requests = []
            isolated = self.uid is not None and getattr(self.storage, '_contextual', False) is True
            if isolated:
                from .user_gsettings import supported_keys
                supported = supported_keys(self.uid, selected)
            source = None if isolated else Gio.SettingsSchemaSource.get_default()
            for (schema, key), path in selected.items():
                definition = source.lookup(schema, True) if source else None
                available = ((schema, key) in supported if isolated else
                             definition is not None and definition.has_key(key))
                if not available:
                    continue
                canonical = GSETTINGS + '/' + schema + '.' + key
                aliases = tuple(alias for alias, target in WINDOWS_GSETTINGS.items()
                                if target == (schema, key))
                if self.uid is None:
                    aliases += (GSETTINGS + 'Locks/' + schema + '.' + key,)
                reader = (lambda schema=schema, key=key: self._machine_original(schema, key)
                          if self.uid is None else read_gsetting(schema, key, self.uid))
                requests.append(OriginalRequest(canonical, ('gsettings:' + schema + ':' + key).casefold(),
                                                reader, aliases))
            return requests
        from gi.repository import GLib
        _, branch, files = BROWSERS[handler]
        requests = []
        for filename, suffix in files:
            current = branch + suffix
            keys = {path[len(current) + 1:].split('/')[0] for path in data if _under(path, current)}
            if not suffix:
                keys.discard('Recommended')
            if not keys:
                continue
            cache = []
            def observe(key, filename=filename, cache=cache):
                if not cache:
                    snapshot = _json_snapshot(filename, handler)
                    cache.append({} if snapshot is None else _browser_payload(bytes(snapshot.unpack()), handler))
                payload = cache[0]
                return (None if key not in payload else GLib.Variant('(ss)',
                        ('gpoa-json-v1', json.dumps(payload[key], ensure_ascii=False, allow_nan=False))))
            for key in keys:
                requests.append(OriginalRequest(current + '/' + key,
                    ('browser:' + handler + suffix + ':').casefold() + key, lambda key=key, observe=observe: observe(key)))
        return requests

    def _restore(self, record):
        resource, path = record['resource'], record['path']
        handler = self._handler(resource)
        value = self.store.value(record)
        if handler == 'kde':
            from .kde_state import original, original_group, original_lock
            if resource.startswith('kde:group:'):
                self.kde_group_restores[resource] = original_group(value, resource)
            elif resource.startswith('kde:lock:'):
                self.kde_restores[resource] = original_lock(value, resource)
            else:
                self.kde_restores[resource] = original(value, resource)
        elif handler == 'gsettings':
            from gi.repository import Gio, GLib
            schema, _, key = path.rpartition('/')[2].rpartition('.')
            isolated = self.uid is not None and getattr(self.storage, '_contextual', False) is True
            if isolated:
                from .user_gsettings import supported_keys
                supported = (schema, key) in supported_keys(self.uid, [(schema, key)])
            else:
                source = Gio.SettingsSchemaSource.get_default()
                definition = source.lookup(schema, True) if source else None
                supported = definition is not None and definition.has_key(key) and definition.get_path()
            if not supported:
                raise OriginalStateError('Restoration requires the original GSettings schema/key')
            if self.uid is None:
                if value is None or value.get_type_string() != '(bssb)':
                    raise OriginalStateError('Invalid Machine GSettings original')
                present, kind, literal, locked = value.unpack()
                original = GLib.Variant.parse(None, literal, None, None) if present else None
                if original is not None and original.get_type_string() != kind:
                    raise OriginalStateError('Invalid Machine GSettings original type')
                self.machine_restores[schema, key] = original, locked
            elif value is None:
                self.resets.append((schema, key))
            else:
                self.storage.add_restoration(path, value)
        elif handler in BROWSERS and value is None:
            removals = getattr(self.storage, 'browser_removals', None)
            if not isinstance(removals, dict):
                removals = {}
                self.storage.browser_removals = removals
            removals.setdefault(handler, set()).add(path)
        elif value is not None:
            self.storage.add_restoration(path, value)
        else:
            raise OriginalStateError('This resource cannot restore a missing value')
        self.restorations[resource] = record

    def _capture_controls(self, requests):
        from .appliers.control import ControlUnavailableError
        def defer(request, exc):
            if not isinstance(exc, ControlUnavailableError) or request.resource != 'control:' + exc.facility.casefold():
                return False
            self.unavailable_controls.add(request.resource)
            return True
        captured = self.store.capture(requests, source=self.source, defer=defer)
        return [request for request in requests if request.resource not in self.unavailable_controls], captured

    @classmethod
    def assignment_resources(cls, paths, uid=None, *, windows_mapping=True, records=None):
        """Classify accepted targets without constructing handlers or reading OS state."""
        windows = {key.casefold() for key in WINDOWS_GSETTINGS}
        resources = set()
        for path in paths:
            handler, resource = cls._resource(path, uid)
            if handler == 'control' and uid is not None:
                continue
            if uid is not None and path.casefold() in windows and not windows_mapping:
                continue
            if resource is not None:
                resources.add(resource)
                if handler == 'kde' and not resource.startswith('kde:invalid:'):
                    from .kde_state import KDE, KdeTarget
                    if _under(path, KDE):
                        target = KdeTarget.from_path(path)
                        resources.update(group.resource for group in target.group_targets)
        if uid is None:
            from .kde_state import KdeTarget
            for resource, record in (records or {}).items():
                if resource.startswith(('kde:key:', 'kde:lock:')) and resource in resources:
                    target = KdeTarget.from_path(record['path'])
                    resources.update(group.resource for group in target.group_targets)
        return frozenset(resources)

    def capture(self):
        from ..storage.managed_scope import assignment_paths, plan_resources, registry_identity
        replacements = {}
        for resource, record in self.records.items():
            if resource.startswith('browser:'):
                _, canonical = self._resource(record['path'])
                if canonical is not None and canonical != resource:
                    replacements[resource] = canonical, record['capture_id']
        if replacements:
            try:
                self.records = self.store.rekey(replacements)
            except Exception as exc:
                for resource in replacements:
                    self.failures[self._handler(resource)] = 'Browser identity upgrade failed: ' + original_state_error(exc)
        managed = getattr(self.storage, '_managed', None)
        paths = assignment_paths(managed) if managed is not None else tuple(_flat(self.storage, effective=False))
        self.current.update(self.assignment_resources(paths, self.uid,
                            windows_mapping=check_windows_mapping_enabled(self.storage), records=self.records))
        if self.uid is None and check_enabled(self.storage, 'KdeApplier', True):
            try:
                from .kde_state import assignments
                self._kde_current = assignments(self.storage, self.records)
                self.current.update(group.resource for target, _, _ in self._kde_current.values()
                                    for group in target.group_targets)
            except Exception as exc:
                self.failures['kde'] = 'KDE target preparation failed: ' + original_state_error(exc)
        if self.source == 'domain' and self.complete:
            promotions = {resource: self.records[resource]['capture_id']
                          for resource in self.current & self.records.keys()
                          if self.records[resource]['source'] != 'domain'}
            try:
                self.records.update(self.store.promote_domain(promotions))
            except Exception as exc:
                for resource in promotions:
                    self.failures[self._handler(resource)] = (
                        'Domain ownership preparation failed; administrator confirmation required: ' +
                        original_state_error(exc))
        self.plan = plan_resources(self.current, self.records, source=self.source, complete=self.complete)
        self.failures.update(self.prepare_aliases(self.storage))
        handlers = [('control', 'ControlApplier'),
                    ('gsettings', 'GSettingsApplierUser' if self.uid is not None else 'GSettingsApplier')]
        if self.uid is None:
            handlers.extend((name, definition[0]) for name, definition in BROWSERS.items())
            handlers.append(('kde', 'KdeApplier'))
        for handler, flag in handlers:
            if handler == 'control' and self.uid is not None or handler in self.failures:
                continue
            removed = [self.records[resource] for resource in sorted(self.plan.restore)
                       if self._handler(resource) == handler]
            if not check_enabled(self.storage, flag, handler == 'kde'):
                if removed:
                    self.failures[handler] = 'Original-state restoration requires an enabled handler'
                continue
            try:
                requests = self._requests(handler)
                if handler == 'control' or requests:
                    if handler == 'control':
                        requests, captured = self._capture_controls(requests)
                    else:
                        captured = self.store.capture(requests, source=self.source)
                    self.records.update((record['resource'], record) for record in captured)
                    for request in requests:
                        self._completed_resources.add(request.resource)
                        if request.resource.startswith('kde:group:'):
                            continue  # Group presence does not capture an entry value.
                        paths = (request.aliases if request.resource.startswith('kde:lock:') else
                                 (request.path, *request.aliases))
                        self._completed.update(registry_identity(path) for path in paths)
                if removed and not self.store.writable():
                    raise OriginalStateError('An administrator must restore private original state')
                for record in removed:
                    self._restore(record)
            except Exception as exc:
                detail = exc.diagnostic if isinstance(exc, ControlObservationError) else original_state_error(exc)
                self.failures[handler] = 'Original-state preparation failed: ' + detail
        self.storage.managed_lifecycle = self
        return dict(self.failures)

    def required(self, handler):
        return any(self._handler(resource) == handler for resource in
                   self.current | self.restorations.keys())

    def historical_gsettings_paths(self):
        from gi.repository import Gio
        source = Gio.SettingsSchemaSource.get_default()
        result = []
        for resource, record in self.records.items():
            if resource.startswith('gsettings:') and resource in self.plan.apply | self.plan.restore:
                schema, _, key = record['path'].rpartition('/')[2].rpartition('.')
                definition = source.lookup(schema, True) if source else None
                if definition is not None and definition.get_path():
                    result.append(definition.get_path() + key)
        return result

    def user_resets(self, storage=None):
        return tuple(self.resets)

    def prepared_gsettings(self):
        """Freeze User writes to keys whose original was prepared this pass."""
        prepared = self._completed_resources | self.restorations.keys()
        return frozenset((record['path'].rpartition('/')[2].rpartition('.')[0],
                          record['path'].rpartition('/')[2].rpartition('.')[2])
                         for resource, record in self.records.items()
                         if resource.startswith('gsettings:') and resource in prepared)

    def completed_pending(self, paths):
        from ..storage.managed_scope import registry_identity
        return {path for path in paths if registry_identity(path) in self._completed or
                self._resource(path, self.uid)[1] in self._completed_resources}

    def confirmed_items(self, handler):
        """For handlers which publish all prepared tasks as one verified batch."""
        from ..applier_result import ItemStatus
        return [ItemStatus(resource, 'restore', 'success') for resource in self.restorations
                if self._handler(resource) == handler and handler not in self.failures]

    def finish(self, results):
        completed = {}
        for result in results:
            handler = 'gsettings' if result.name == 'gsettings_user' else result.name
            if result.error or result.status not in ('applied', 'partial'):
                continue
            for resource, record in self.restorations.items():
                if self._handler(resource) != handler or handler in self.failures:
                    continue
                succeeded = any(item.action == 'restore' and item.key == resource and
                                item.result == 'success' for item in result.items)
                if succeeded:
                    completed[resource] = record['capture_id']
        self.store.forget(completed)
        return tuple(completed)
