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

"""Fresh User Gio processes: forked administrator caches are not user settings."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def user_environment(uid, *, writer=False):
    from gpoa_lib.storage.registry_profile import _identity
    env, identity = _identity(uid)
    names = ('HOME', 'USER', 'USERNAME', 'LOGNAME', 'LANG', 'LC_CTYPE',
             'XDG_CONFIG_HOME', 'XDG_CACHE_HOME', 'XDG_DATA_HOME', 'XDG_RUNTIME_DIR')
    env = {name: env[name] for name in names if name in env}
    if writer and os.environ.get('DBUS_SESSION_BUS_ADDRESS'):
        env['DBUS_SESSION_BUS_ADDRESS'] = os.environ['DBUS_SESSION_BUS_ADDRESS']
    return env, identity


def _call(uid, action, payload):
    env, identity = user_environment(uid, writer=action == 'apply')
    request = json.dumps(payload).encode('utf-8')
    limit = 16 * 1024 * 1024
    if len(request) > limit:
        raise ValueError('User GSettings request exceeds the limit')
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        done = subprocess.run([sys.executable, '-I', '-B', str(Path(__file__).resolve()),
                               action, str(Path(__file__).resolve().parents[2])],
                              input=request, env=env, stdout=output, stderr=errors,
                              timeout=60, **identity)
        output.seek(0)
        content = output.read(limit + 1)
        if done.returncode or len(content) > limit:
            raise RuntimeError('User GSettings worker did not complete')
        errors.seek(0)
        if errors.read(1):
            raise RuntimeError('User GSettings worker reported diagnostics')
    return json.loads(content)


def supported_keys(uid, keys):
    return {tuple(key) for key in _call(uid, 'inspect', list(keys))}


def apply_in_user_process(applier):
    from gpoa_lib.applier_result import ApplierResult, ItemStatus
    from gpoa_lib.frontend.gsettings_mapping import WINDOWS_GSETTINGS

    storage = applier.storage
    lifecycle = vars(storage).get('managed_lifecycle')
    eligible = None if lifecycle is None else lifecycle.prepared_gsettings()
    skipped = []
    def prepared(schema, key):
        if eligible is None or (schema, key) in eligible:
            return True
        skipped.append(ItemStatus('gsettings:' + schema.casefold() + ':' + key.casefold(),
                                  'set', 'skipped', 'Original GSettings state is not prepared'))
        return False
    rows = []
    for entry in applier.gsettings_keys:
        schema, _, key = entry.hive_key.rpartition('/')[2].rpartition('.')
        if not prepared(schema, key):
            continue
        native = getattr(entry, 'native_variant', None)
        rows.append({'hive_key': entry.hive_key, 'data': entry.data if native is None else None,
                     'literal': None if native is None else native.print_(True),
                     'original_value': getattr(entry, 'original_value', False)})
    data = {}
    for path, target in WINDOWS_GSETTINGS.items():
        value = storage.get_key_value(path)
        if value is not None and prepared(*target):
            section, _, key = path.rpartition('/')
            data.setdefault(section, {})[key] = value
    branch = 'Software/BaseALT/Policies/GPUpdate'
    data[branch] = {key: storage.get_key_value(branch + '/' + key)
                   for key in ('GSettingsApplierUser', 'WindowsPoliciesMapping')}
    response = _call(os.getuid(), 'apply', {
        'rows': rows, 'data': data, 'username': applier.username,
        'cache': applier.file_cache is not None,
        'resets': getattr(applier, 'original_resets', ()),
        'restorations': {} if lifecycle is None else lifecycle.restorations})
    result = response['result']
    expected = response['expected']
    observed = _call(os.getuid(), 'observe', [row[:2] for row in expected]) if expected else []
    if observed != expected:
        return ApplierResult.failed('gsettings_user', 'User GSettings write was not confirmed')
    return ApplierResult(result['name'], result['status'],
        items=[ItemStatus(**item) for item in result['items']] + skipped,
        error=result['error'], metadata=result['metadata'])


def _apply(request):
    from types import SimpleNamespace
    from gi.repository import GLib
    from gpoa_lib.storage.storage_adapter import StorageAdapter
    from gpoa_lib.storage.original_state import OriginalStateStore
    from gpoa_lib.frontend.gsettings_applier import gsettings_applier_user

    rows = []
    for row in request['rows']:
        literal = row.pop('literal')
        if literal is not None:
            value = GLib.Variant.parse(None, literal, None, None)
            row.update(data=value.unpack(), native_variant=value)
        rows.append(SimpleNamespace(**row))

    class Source(StorageAdapter):
        def filter_hkcu_entries(self, startswith):
            return rows

    storage = Source(data=request['data'])
    storage.managed_lifecycle = SimpleNamespace(restorations=request['restorations'], store=OriginalStateStore)
    cache = None
    if request['cache']:
        from gpoa_lib.storage.fs_file_cache import fs_file_cache
        cache = fs_file_cache('file_cache', request['username'])
    applier = gsettings_applier_user(storage, cache, request['username'])
    applier.original_resets = request['resets']
    result = applier.user_context_apply()
    expected = {(schema, key): None for schema, key in request['resets']}
    for setting in applier.gsettings.gsettings:
        value = getattr(setting, 'applied_value', None)
        if value is not None:
            expected[setting.schema, setting.path] = value.print_(True)
    return {'result': result.to_dict(), 'expected': [[schema, key, value]
            for (schema, key), value in expected.items()]}


if __name__ == '__main__':
    import logging
    # SDK items travel through the typed reply. Reserve stderr for native Gio
    # diagnostics, rather than warnings about unrelated, unavailable aliases.
    logging.getLogger().addHandler(logging.NullHandler())
    sys.path.insert(0, sys.argv[2])
    request = json.loads(sys.stdin.buffer.read(16 * 1024 * 1024 + 1))
    if sys.argv[1] in ('inspect', 'observe'):
        from gi.repository import Gio
        source = Gio.SettingsSchemaSource.get_default()
        result = []
        for schema, key in request:
            definition = source.lookup(schema, True) if source is not None else None
            if definition is not None and definition.has_key(key) and definition.get_path():
                if sys.argv[1] == 'inspect':
                    result.append((schema, key))
                else:
                    value = Gio.Settings.new_full(definition, None, None).get_user_value(key)
                    result.append((schema, key, None if value is None else value.print_(True)))
    else:
        result = _apply(request)
    print(json.dumps(result))
