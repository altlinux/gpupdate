#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2025 BaseALT Ltd.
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

import os
from pathlib import Path
import pwd

try:
    from gi.repository import Gio
except ImportError:
    Gio = None
from ..util.exceptions import NotUNCPathError
from ..util.logging import log

from .applier_frontend import (
    applier_frontend,
    DualContextApplier,
    check_enabled,
    check_windows_mapping_enabled,
)
from .appliers.gsettings import check_existing_gsettings, system_gsettings, user_gsettings
from .gsettings_mapping import WINDOWS_GSETTINGS
from .gsettings_publication import GSettingsPublicationError, publish_gsettings
from ..applier_result import (
    ApplierResult, ItemStatus, STATUS_APPLIED, STATUS_PARTIAL,
    RESULT_SUCCESS, RESULT_FAILED, RESULT_SKIPPED,
)


def uri_fetch(schema, path, value, cache):
    '''
    Function to fetch and cache uri
    '''
    retval = value
    logdata = {'schema': schema, 'path': path, 'src': value}
    try:
        retval = cache.get(value)
        if not retval:
            retval = ''
        logdata['dst'] = retval
        log('D90', logdata)
    except Exception as exc:
        log('D287', {'exc': str(exc)})

    return retval

class gsettings_applier(applier_frontend):
    __module_name = 'GSettingsApplier'
    __module_experimental = False
    __module_enabled = True
    __registry_branch = 'Software\\BaseALT\\Policies\\gsettings\\'
    __registry_locks_branch = 'Software\\BaseALT\\Policies\\GSettingsLocks\\'
    __wallpaper_entry = 'Software/BaseALT/Policies/gsettings/org.mate.background.picture-filename'
    __vino_authentication_methods_entry = 'Software/BaseALT/Policies/gsettings/org.gnome.Vino.authentication-methods'
    __global_schema = '/usr/share/glib-2.0/schemas'
    __override_priority_file = 'zzz_policy.gschema.override'
    __override_old_file = '0_policy.gschema.override'


    def __init__(self, storage, file_cache, *, execution_context=None):
        from ..execution_context import policy_context
        self.execution_context = policy_context(execution_context)
        self.storage = storage
        self.file_cache = file_cache
        gsettings_filter = '{}%'.format(self.__registry_branch)
        gsettings_locks_filter = '{}%'.format(self.__registry_locks_branch)
        self.gsettings_keys = self.storage.filter_hklm_entries(gsettings_filter)
        self.gsettings_locks = self.storage.filter_hklm_entries(gsettings_locks_filter)
        self.override_file = os.path.join(self.__global_schema, self.__override_priority_file)
        self.override_old_file = os.path.join(self.__global_schema, self.__override_old_file)
        self.gsettings = system_gsettings(self.override_file)
        self.locks = {}
        self.__module_enabled = check_enabled(
              self.storage
            , self.__module_name
            , self.__module_experimental
            , execution_context=self.execution_context
        )

    def update_file_cache(self, data):
        try:
            self.file_cache.store(data)
        except Exception as exc:
            logdata = {'exception': str(exc)}
            log('D145', logdata)

    def uri_fetch_helper(self, schema, path, value):
        return uri_fetch(schema, path, value, self.file_cache)

    def run(self):
        items = []
        # Do not interpret locks or fetch resources for uninstalled schemas.
        for lock in self.gsettings_locks:
            valuename = lock.hive_key.rpartition('/')[2]
            self.locks[valuename] = lock.data

        for setting in self.gsettings_keys:
            helper = None
            valuename = setting.hive_key.rpartition('/')[2]
            rp = valuename.rpartition('.')
            schema = rp[0]
            path = rp[2]
            if not check_existing_gsettings(schema, path):
                items.append(ItemStatus(key=valuename, action='skip', result=RESULT_SKIPPED,
                                        detail='GSettings schema or key is not installed'))
                continue
            data = setting.data
            lock = bool(int(self.locks[valuename])) if valuename in self.locks else None
            if setting.hive_key.lower() == self.__wallpaper_entry.lower():
                if not getattr(setting, 'original_value', False):
                    self.update_file_cache(setting.data)
                    helper = self.uri_fetch_helper
            elif setting.hive_key.lower() == self.__vino_authentication_methods_entry.lower():
                if isinstance(data, str):
                    data = [data]
            if not (setting.hive_key.lower() == self.__vino_authentication_methods_entry.lower()
                    and isinstance(setting.data, str)):
                data = getattr(setting, 'native_variant', data)
            self.gsettings.append(schema, path, data, lock, helper)

        restores = getattr(self, 'original_restores', {})
        if restores:
            removed, restored_locks = set(), {}
            source = Gio.SettingsSchemaSource.get_default()
            for (schema, key), (value, locked) in restores.items():
                definition = source.lookup(schema, True) if source else None
                if definition is None or not definition.has_key(key) or not definition.get_path():
                    raise ValueError('Restoration requires the original GSettings schema/key')
                restored_locks[definition.get_path() + key] = locked
                if value is None:
                    removed.add((schema, key))
                else:
                    self.gsettings.append(schema, key, value, locked, None)
            self.gsettings.removed_keys = removed
            self.gsettings.restored_locks = restored_locks

        # An empty snapshot can still mean removal of a previously applied
        # override or lock. Only a genuinely unmanaged target is a no-op.
        if not self.gsettings.needs_publication(self.override_old_file):
            return items
        files, expected = self.gsettings.prepare()
        options = ({'preserve_legacy_override': True}
                   if getattr(self.gsettings, 'preserve_unrelated_settings', False) else {})
        storage = vars(self).get('storage')
        snapshot = None if storage is None else vars(storage).get('_policy_snapshot')
        if snapshot is not None:
            options['policy_snapshot'] = snapshot
        updated = publish_gsettings(Path(self.gsettings.override_file_path), Path(self.override_old_file),
                                    self.gsettings.lock_path, files, expected, **options)
        if snapshot is not None:
            storage._policy_snapshot = updated
        lifecycle = vars(self).get('storage')
        lifecycle = None if lifecycle is None else vars(lifecycle).get('managed_lifecycle')
        if lifecycle is not None:
            items.extend(lifecycle.confirmed_items('gsettings'))
        items.append(ItemStatus(key='schemas', action='set', result=RESULT_SUCCESS))
        return items

    def apply(self):
        if self.__module_enabled:
            log('I20')
            items = []
            metadata = {}
            try:
                items = self.run()
            except Exception as exc:
                items.append(ItemStatus(key='schemas', action='set', result=RESULT_FAILED, detail=str(exc)))
                metadata['policy_diagnostic'] = (
                    exc.diagnostic if isinstance(exc, GSettingsPublicationError) else
                    'Machine GSettings preparation failed; live files were not changed')
            if not items or all(item.result == RESULT_SKIPPED for item in items):
                result = ApplierResult.skipped('gsettings', 'No installed GSettings keys or managed settings to update')
                result.items = items
                return result
            failed = sum(1 for i in items if i.result == RESULT_FAILED)
            status = STATUS_PARTIAL if failed else STATUS_APPLIED
            return ApplierResult(name='gsettings', status=status, items=items, metadata=metadata)
        else:
            log('D81')
            return ApplierResult.skipped('gsettings')

class GSettingsMapping:
    def __init__(self, hive_key, gsettings_schema, gsettings_key):
        self.hive_key = hive_key
        self.gsettings_schema = gsettings_schema
        self.gsettings_key = gsettings_key

        try:
            self.schema_source = Gio.SettingsSchemaSource.get_default()
            self.schema = self.schema_source.lookup(self.gsettings_schema, True) if self.schema_source else None
            if self.schema is None or not self.schema.has_key(self.gsettings_key):
                raise ValueError('GSettings schema/key is unavailable')
            self.gsettings_schema_key = self.schema.get_key(self.gsettings_key)
            self.gsettings_type = self.gsettings_schema_key.get_value_type()
        except Exception as exc:
            logdata = {'hive_key': self.hive_key,
                       'gsettings_schema': self.gsettings_schema,
                       'gsettings_key': self.gsettings_key}
            log('W6', logdata)

    def preg2gsettings(self):
        '''
        Transform PReg key variant into GLib.Variant. This function
        performs mapping of PReg type system into GLib type system.
        '''
        pass

    def gsettings2preg(self):
        '''
        Transform GLib.Variant key type into PReg key type.
        '''
        pass

class gsettings_applier_user(DualContextApplier):
    __module_name = 'GSettingsApplierUser'
    __module_experimental = False
    __module_enabled = True
    __registry_branch = 'Software\\BaseALT\\Policies\\gsettings\\'
    __wallpaper_entry = 'Software/BaseALT/Policies/gsettings/org.mate.background.picture-filename'
    __vino_authentication_methods_entry = 'Software/BaseALT/Policies/gsettings/org.gnome.Vino.authentication-methods'

    def __init__(self, storage, file_cache, username):
        self.storage = storage
        self.file_cache = file_cache
        self.username = username
        gsettings_filter = '{}%'.format(self.__registry_branch)
        self.gsettings_keys = self.storage.filter_hkcu_entries(gsettings_filter)
        self.gsettings = user_gsettings()
        self.__module_enabled = check_enabled(self.storage, self.__module_name, self.__module_experimental)
        self.__windows_mapping_enabled = check_windows_mapping_enabled(self.storage)

        if getattr(storage, '_contextual', False) is True:
            # Only the fresh User worker may initialize Gio schema/backend caches.
            return
        self.windows_settings = [GSettingsMapping(path, *target)
                                 for path, target in WINDOWS_GSETTINGS.items()]
        self.__windows_settings = {setting.hive_key: setting for setting in self.windows_settings}


    def windows_mapping_append(self):
        for setting_key in self.__windows_settings.keys():
            value = self.storage.get_hkcu_entry(setting_key)
            if value:
                logdata = {'setting_key': setting_key, 'value.data': value.data}
                log('D86', logdata)
                mapping = self.__windows_settings[setting_key]
                try:
                    self.gsettings.append(mapping.gsettings_schema, mapping.gsettings_key, value.data)
                except Exception as exc:
                    log('E86', {'schema': mapping.gsettings_schema,
                                'key': mapping.gsettings_key,
                                'error_type': type(exc).__name__})

    def uri_fetch_helper(self, schema, path, value):
        return uri_fetch(schema, path, value, self.file_cache)

    def run(self):
        if self.__windows_mapping_enabled:
            log('D83')
            self.windows_mapping_append()
        else:
            log('D84')

        resets = getattr(self, 'original_resets', ())
        if resets:
            source = Gio.SettingsSchemaSource.get_default()
            for schema, key in resets:
                definition = source.lookup(schema, True) if source is not None else None
                if definition is None or not definition.get_path() or not definition.has_key(key):
                    continue
                settings = Gio.Settings.new_full(definition, None, None)
                settings.reset(key)
            Gio.Settings.sync()

        # Calculate all configured gsettings
        for setting in self.gsettings_keys:
            valuename = setting.hive_key.rpartition('/')[2]
            rp = valuename.rpartition('.')
            schema = rp[0]
            path = rp[2]
            data = setting.data
            helper = self.uri_fetch_helper if setting.hive_key.lower() == self.__wallpaper_entry.lower() else None
            if getattr(setting, 'original_value', False):
                helper = None
            if setting.hive_key.lower() == self.__vino_authentication_methods_entry.lower():
                if isinstance(data, str):
                    data = [data]
            if not (setting.hive_key.lower() == self.__vino_authentication_methods_entry.lower()
                    and isinstance(setting.data, str)):
                data = getattr(setting, 'native_variant', data)
            self.gsettings.append(schema, path, data, helper)

        # Create GSettings policy with highest available priority
        self.gsettings.apply()
        items = []
        lifecycle = vars(self).get('storage')
        lifecycle = None if lifecycle is None else vars(lifecycle).get('managed_lifecycle')
        if lifecycle is not None:
            source = Gio.SettingsSchemaSource.get_default()
            for resource, record in lifecycle.restorations.items():
                if not resource.startswith('gsettings:'):
                    continue
                schema, _, key = record['path'].rpartition('/')[2].rpartition('.')
                definition = source.lookup(schema, True) if source is not None else None
                if definition is None or not definition.has_key(key) or not definition.get_path():
                    items.append(ItemStatus(resource, 'restore', RESULT_FAILED,
                                            'Original GSettings schema/key is unavailable'))
                    continue
                expected = lifecycle.store.value(record)
                actual = Gio.Settings.new_full(definition, None, None).get_user_value(key)
                restored = actual is None if expected is None else actual is not None and actual.equal(expected)
                items.append(ItemStatus(resource, 'restore', RESULT_SUCCESS if restored else RESULT_FAILED))
        return items

    def user_context_apply(self):
        if self.__module_enabled:
            log('I21')
            items = []
            try:
                if getattr(self.storage, '_contextual', False) is True:
                    from .user_gsettings import apply_in_user_process
                    return apply_in_user_process(self)
                items.extend(self.run())
                items.append(ItemStatus(key='schemas', action='set', result=RESULT_SUCCESS))
            except Exception as exc:
                items.append(ItemStatus(key='schemas', action='set', result=RESULT_FAILED, detail=str(exc)))
            failed = sum(1 for i in items if i.result == RESULT_FAILED)
            status = STATUS_PARTIAL if failed else STATUS_APPLIED
            return ApplierResult(name='gsettings_user', status=status, items=items)
        else:
            log('D88')
            return ApplierResult.skipped('gsettings_user')

    def admin_context_apply(self):
        # Cache files on remote locations
        if not self.__module_enabled:
            return
        try:
            entry = self.__wallpaper_entry
            filter_result = self.storage.get_hkcu_entry(entry)
            if (filter_result and filter_result.data and
                    not getattr(filter_result, 'original_value', False)):
                target = ('org.mate.background', 'picture-filename')
                if getattr(self.storage, '_contextual', False) is True:
                    from .user_gsettings import supported_keys
                    available = target in supported_keys(self.storage.uid, [target])
                else:
                    available = check_existing_gsettings(*target)
                if available:
                    self.file_cache.store(filter_result.data)
        except NotUNCPathError:
            ...
        except Exception as exc:
            logdata = {'exception': str(exc)}
            log('E50', logdata)
