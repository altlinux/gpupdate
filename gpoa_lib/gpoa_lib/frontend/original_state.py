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
    OriginalRequest, OriginalStateError, original_state_error, read_database,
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
SUPPORTED_HANDLERS = ('control', 'gsettings', *BROWSERS)


def _flat(storage, *, effective=True):
    return {section.rstrip('/') + '/' + key: value
            for section, values in storage.get_storage().items()
            for key, value in values.items() if section.casefold().startswith('software/')
            and (not effective or getattr(storage, '_contextual', False) is not True or
                 storage.assignment_active(section.rstrip('/') + '/' + key))}


def _under(path, branch):
    return path.casefold().startswith(branch.casefold().rstrip('/') + '/')


def pending_original_paths(data, previous, *, is_machine):
    """List new policy inputs whose handlers must capture before changing them."""
    branches = [GSETTINGS]
    aliases = set()
    if is_machine:
        branches.extend((CONTROL, GSETTINGS + 'Locks', *(entry[1] for entry in BROWSERS.values())))
    else:
        aliases = {path.casefold() for path in WINDOWS_GSETTINGS}
    historical = {path.casefold() for path in previous}
    pending = set()
    for branch, values in data.items():
        if not isinstance(values, dict) or not branch.casefold().startswith('software/'):
            continue
        for key in values:
            path = branch + '/' + key
            folded = path.casefold()
            if (folded not in historical and
                    (folded in aliases or any(_under(path, candidate) for candidate in branches))):
                pending.add(folded)
    return sorted(pending)


def _variant_string(value):
    from gi.repository import GLib
    return GLib.Variant('s', value)


def read_control(name):
    from .appliers.control import control, control_subst, encode_control_state
    facility = control_subst(name)
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.+\-]*', facility):
        raise ValueError('Invalid control facility')
    reader = control.__new__(control)
    reader.control_name = facility
    def query(action=None):
        output, error = reader._run_control(action, timeout=3)
        if error or len(output) > 64 * 1024:
            raise OriginalStateError('Control observation is unavailable or oversized')
        return output.decode('utf-8').strip()
    lines = query('list').splitlines()
    available = lines[0].split() if lines else []
    current = query()
    if not available or current not in available:
        raise OriginalStateError('Control did not report a reversible current state')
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
    env, identity = _identity(uid)
    if uid is None:
        env['DCONF_PROFILE'] = 'system'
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
    def __init__(self, storage, store, *, uid=None, previous=()):
        self.storage = storage
        self.store = store
        self.uid = uid
        self.previous = set(previous)
        self._extra_previous = set()
        self._completed = set()
        self._completed_browser_objects = set()
        self.failures = {}


    def _gsettings(self, data):
        selected = {}
        override_entries = set()
        for path in data:
            if _under(path, GSETTINGS):
                schema, _, key = path.rpartition('/')[2].rpartition('.')
                if not schema or not key:
                    raise OriginalStateError('Invalid GSettings policy key')
                selected[(schema, key)] = []
        if self.uid is not None and check_windows_mapping_enabled(self.storage):
            for alias, resource in WINDOWS_GSETTINGS.items():
                if any(path.casefold() == alias.casefold() for path in data):
                    selected.setdefault(resource, []).append(alias)
        # The Machine writer replaces its entire override. Preserve unrelated
        # existing entries too, rather than passing it a truncated original.
        if self.uid is None:
            override = Path('/usr/share/glib-2.0/schemas/zzz_policy.gschema.override')
            if override.exists() or override.is_symlink():
                if override.is_symlink() or not override.is_file():
                    raise OriginalStateError('Untrusted GSettings override')
                config = configparser.ConfigParser(interpolation=None)
                config.optionxform = str
                with override.open() as stream:
                    config.read_file(stream)
                for schema in config.sections():
                    for key in config[schema]:
                        selected.setdefault((schema, key), [])
                        override_entries.add((schema, key))
        requests = []
        from gi.repository import Gio
        source = Gio.SettingsSchemaSource.get_default()
        machine_context = None
        for schema, key in selected:
            definition = source.lookup(schema, False) if source is not None else None
            if definition is None or not definition.has_key(key):
                if (schema, key) in override_entries:
                    raise OriginalStateError('Existing GSettings override schema/key is unavailable')
                # Native appliers ignore uninstalled schemas and missing keys.
                # They cannot change these resources, so there is no original
                # or lock to capture and no reason to block supported settings.
                continue
            aliases = tuple(alias for alias, target in WINDOWS_GSETTINGS.items()
                            if target == (schema, key))
            canonical = GSETTINGS + '/' + schema + '.' + key
            requests.append(OriginalRequest(canonical, 'gsettings:' + schema + ':' + key,
                lambda schema=schema, key=key: read_gsetting(schema, key, self.uid), aliases))
            if self.uid is None:
                from gi.repository import GLib
                if definition.get_path() is None:
                    raise OriginalStateError('GSettings requires an installed fixed-path schema')
                native_path = definition.get_path() + key
                if machine_context is None:
                    lockfile = Path('/etc/dconf/db/policy.d/locks/policy')
                    locks = set()
                    if lockfile.exists() or lockfile.is_symlink():
                        if (lockfile.is_symlink() or not lockfile.is_file() or
                                lockfile.stat().st_size > 1024 * 1024):
                            raise OriginalStateError('Untrusted GSettings locks')
                        locks.update(lockfile.read_text().splitlines())
                    dirty = read_database(self.store.directory / self.store.names[1], missing_ok=True)
                    history = {path.casefold() for path in (*self.previous, *dirty)}
                    machine_context = locks, history
                locks, history = machine_context
                lockpath = 'Software/BaseALT/Policies/GSettingsLocks/' + schema + '.' + key
                if any(alias.casefold() in history for alias in (canonical, *aliases)):
                    self._extra_previous.add(lockpath)
                requests.append(OriginalRequest(lockpath, 'gsettings-lock:' + schema + ':' + key,
                    lambda locked=native_path in locks: GLib.Variant('i', int(locked))))
        return requests

    def _browser(self, handler, data):
        from gi.repository import GLib
        _, branch, files = BROWSERS[handler]
        dirty = read_database(self.store.directory / self.store.names[1], missing_ok=True)
        history = self.previous | set(dirty)
        previously_managed = any(_under(path, branch) for path in history)
        requests = []
        for number, (filename, suffix) in enumerate(files):
            resource = 'browser-file:' + filename
            snapshot_path = 'gpoa-original-files/' + handler + '/file' + str(number)
            original = self.store.capture([OriginalRequest(snapshot_path, resource,
                lambda filename=filename: _json_snapshot(filename, handler))],
                previous=(snapshot_path,) if previously_managed else ())[0]
            target = self.store.names[1] if original['status'] == 'dirty' else self.store.names[0]
            saved = read_database(self.store.directory / target, missing_ok=True).get(snapshot_path)
            payload = {} if saved is None else _browser_payload(bytes(saved.unpack()), handler)
            current_branch = branch + suffix
            configured = {path[len(current_branch) + 1:].split('/')[0]
                          for path in data if _under(path, current_branch)}
            if not suffix:
                configured.discard('Recommended')
            for key in sorted(set(payload) | configured):
                if not _valid_browser_policy_name(key):
                    raise OriginalStateError('Browser policy name cannot be represented in the registry')
                path = current_branch + '/' + key
                observation = (None if key not in payload else GLib.Variant(
                    '(ss)', ('gpoa-json-v1', json.dumps(payload[key], ensure_ascii=False, allow_nan=False))))
                # A whole-file snapshot can contain both old policy output and
                # independent administrator settings. Quarantine known managed
                # top-level objects, not every neighbour in the same JSON file.
                if any(old.casefold() == path.casefold() or _under(old, path)
                       for old in history):
                    self._extra_previous.add(path)
                requests.append(OriginalRequest(path, 'browser:' + handler + suffix + ':' + key,
                                                lambda value=observation: value))
        return requests

    def capture(self):
        data = _flat(self.storage)
        handlers = (('control', 'ControlApplier'), ('gsettings', 'GSettingsApplierUser'
                     if self.uid is not None else 'GSettingsApplier'))
        if self.uid is None:
            handlers += tuple((name, definition[0]) for name, definition in BROWSERS.items())
        for name, flag in handlers:
            if name == 'control' and self.uid is not None:
                continue
            if not check_enabled(self.storage, flag, False):
                continue
            try:
                if name == 'control':
                    from .appliers.control import control_subst
                    aliases = self._control_aliases(self.storage)
                    if getattr(self.storage, '_contextual', False) is True:
                        self.storage.resolve_aliases(aliases)
                    requests, resources = [], set()
                    for path in _flat(self.storage):
                        if not _under(path, CONTROL):
                            continue
                        leaf = path.rpartition('/')[2]
                        facility = control_subst(leaf)
                        if facility in resources:
                            raise OriginalStateError('Ambiguous control aliases')
                        resources.add(facility)
                        requests.append(OriginalRequest(path, 'control:' + facility,
                            lambda name=leaf: read_control(name), aliases[facility][0]))
                elif name == 'gsettings':
                    conflict = self.user_alias_conflict(self.storage)
                    if conflict is not None:
                        raise OriginalStateError(conflict)
                    requests = self._gsettings(_flat(self.storage))
                else:
                    requests = self._browser(name, data)
                if requests:
                    self.store.capture(requests, previous=self.previous | self._extra_previous)
                    for request in requests:
                        self._completed.update(path.casefold() for path in (request.path, *request.aliases))
                        if name in BROWSERS:
                            self._completed_browser_objects.add(request.path.casefold())
            except Exception as exc:
                # OS values, filenames and subprocess diagnostics can be secret.
                self.failures[name] = 'Original-state capture failed: ' + original_state_error(exc)
        return dict(self.failures)

    def completed_pending(self, paths):
        """Keep disabled/unsupported inputs pending, not previously managed."""
        completed = self._completed.intersection(paths)
        for path in paths:
            if path in completed:
                continue
            ancestor = path.rpartition('/')[0]
            while ancestor:
                if ancestor in self._completed_browser_objects:
                    completed.add(path)
                    break
                ancestor = ancestor.rpartition('/')[0]
        return completed

    def historical_gsettings_paths(self):
        from gi.repository import Gio
        source = Gio.SettingsSchemaSource.get_default()
        result = []
        for path in self.previous:
            if _under(path, GSETTINGS):
                schema, _, key = path.rpartition('/')[2].rpartition('.')
                definition = source.lookup(schema, True) if source is not None else None
                if definition is not None and definition.get_path():
                    result.append(definition.get_path() + key)
        return result

    def user_resets(self, storage):
        if self.uid is None:
            return []
        data = {path.casefold() for path in _flat(storage)}
        if not check_windows_mapping_enabled(storage):
            data.difference_update(alias.casefold() for alias in WINDOWS_GSETTINGS)
        result = []
        for resource, record in self.store.records().items():
            if resource.startswith('gsettings:') and record['status'] == 'absent':
                aliases = set(record.get('aliases', ())) | {record['path'].casefold()}
                if not aliases & data:
                    _, schema, key = resource.split(':', 2)
                    result.append((schema, key))
        return result


class ManagedCapture(_AliasPreparation):
    """Plan current assignments and explicit restores from private state only."""

    def __init__(self, storage, store, *, uid=None, source='domain', complete=True, records=None):
        self.storage, self.store, self.uid = storage, store, uid
        self.source, self.complete = source, complete
        self.records = store.records() if records is None else records
        self.failures = {}
        self.restorations = {}
        self.machine_restores = {}
        self.resets = []
        self._completed = set()
        self._completed_resources = set()
        self.current = set()

    @staticmethod
    def _resource(path, uid=None):
        from .appliers.control import control_subst
        folded = path.casefold()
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
                        return handler, ('browser:' + handler + suffix + ':' + key).casefold()
        return None, None

    @staticmethod
    def _handler(resource):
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
            source = Gio.SettingsSchemaSource.get_default()
            for (schema, key), path in selected.items():
                definition = source.lookup(schema, True) if source else None
                if definition is None or not definition.has_key(key):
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
                    ('browser:' + handler + suffix + ':' + key).casefold(), lambda key=key, observe=observe: observe(key)))
        return requests

    def _restore(self, record):
        resource, path = record['resource'], record['path']
        handler = self._handler(resource)
        value = self.store.value(record)
        if handler == 'gsettings':
            from gi.repository import Gio, GLib
            schema, _, key = path.rpartition('/')[2].rpartition('.')
            source = Gio.SettingsSchemaSource.get_default()
            definition = source.lookup(schema, True) if source else None
            if definition is None or not definition.has_key(key) or not definition.get_path():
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

    def capture(self):
        from ..storage.managed_scope import assignment_paths, plan_resources
        managed = getattr(self.storage, '_managed', None)
        paths = assignment_paths(managed) if managed is not None else tuple(_flat(self.storage, effective=False))
        windows = {key.casefold() for key in WINDOWS_GSETTINGS}
        mapping = self.uid is not None and check_windows_mapping_enabled(self.storage)
        for path in paths:
            handler, resource = self._resource(path, self.uid)
            if handler == 'control' and self.uid is not None:
                continue
            if self.uid is not None and path.casefold() in windows and not mapping:
                continue
            if resource is not None:
                self.current.add(resource)
        self.plan = plan_resources(self.current, self.records, source=self.source, complete=self.complete)
        self.failures.update(self.prepare_aliases(self.storage))
        handlers = [('control', 'ControlApplier'),
                    ('gsettings', 'GSettingsApplierUser' if self.uid is not None else 'GSettingsApplier')]
        if self.uid is None:
            handlers.extend((name, definition[0]) for name, definition in BROWSERS.items())
        for handler, flag in handlers:
            if handler == 'control' and self.uid is not None or handler in self.failures:
                continue
            removed = [self.records[resource] for resource in sorted(self.plan.restore)
                       if self._handler(resource) == handler]
            if not check_enabled(self.storage, flag, False):
                if removed:
                    self.failures[handler] = 'Original-state restoration requires an enabled handler'
                continue
            try:
                requests = self._requests(handler)
                if requests:
                    captured = self.store.capture(requests, source=self.source)
                    self.records.update((record['resource'], record) for record in captured)
                    for request in requests:
                        self._completed_resources.add(request.resource)
                        self._completed.update(path.casefold() for path in (request.path, *request.aliases))
                if removed and not self.store.writable():
                    raise OriginalStateError('An administrator must restore private original state')
                for record in removed:
                    self._restore(record)
            except Exception as exc:
                self.failures[handler] = 'Original-state preparation failed: ' + original_state_error(exc)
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

    def completed_pending(self, paths):
        return {path for path in paths if path.casefold() in self._completed or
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
