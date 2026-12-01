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

import configparser
from io import StringIO
import os
from pathlib import Path
try:
    from gi.repository import Gio, GLib
except ImportError:
    Gio = None
    GLib = None

from ...util.logging import log
from ...storage.policy_publication import _read

class system_gsetting:
    def __init__(self, schema, path, value, lock, helper_function=None):
        self.schema = schema
        self.path = path
        self.value = value
        self.lock = lock
        self.helper_function = helper_function

    def apply(self, settings, config, locks):
        try:
            config.add_section(self.schema)
        except configparser.DuplicateSectionError as exc:
            log('D291', {'exc': str(exc)})

        value = self.value
        if self.helper_function:
            if _is_variant(value):
                value = value.unpack()
            value = self.helper_function(self.schema, self.path, value)
        result = glib_value(self.schema, self.path, value, settings)
        config.set(self.schema, self.path, str(result))

        if self.lock:
            lock_path = dconf_path(settings, self.path)
            locks.append(lock_path)

class system_gsettings:
    __path_local_dir = '/etc/dconf/db/local.d'
    __path_locks = '/etc/dconf/db/policy.d/locks/policy'
    __path_profile = '/etc/dconf/profile/user'
    __profile_data = 'user-db:user\nsystem-db:policy\nsystem-db:local\n'

    def __init__(self, override_file_path):
        self.gsettings = []
        self.locks = []
        self.override_file_path = override_file_path

    def append(self, schema, path, data, lock, helper):
        if check_existing_gsettings(schema, path):
            self.gsettings.append(system_gsetting(schema, path, data, lock, helper))
        else:
            logdata = {}
            logdata['schema'] = schema
            logdata['path'] = path
            logdata['data'] = data
            logdata['lock'] = lock
            log('D150', logdata)

    @property
    def lock_path(self):
        return Path(self.__path_locks)

    def needs_publication(self, old_override):
        """Do not confuse uninstalled input with an existing managed resource."""
        if getattr(self, 'preserve_unrelated_settings', False):
            return bool(self.gsettings or getattr(self, 'removed_keys', ()) or
                        getattr(self, 'restored_locks', {}))
        previous_settings = False
        for path in (Path(self.override_file_path), Path(old_override)):
            content = _read(path)
            if not content:
                continue
            config = configparser.ConfigParser(interpolation=None)
            config.optionxform = str
            config.read_string(content.decode('utf-8'))
            for schema in config.sections():
                for key in config[schema]:
                    if not check_existing_gsettings(schema, key):
                        raise ValueError('Existing GSettings override schema/key is unavailable')
                    previous_settings = True
        if self.gsettings or previous_settings:
            return True
        locks = (_read(self.lock_path) or b'').decode('utf-8').splitlines()
        if getattr(self, 'preserve_unrelated_locks', False):
            return bool(set(locks).intersection(getattr(self, 'historical_paths', ())))
        return any(line and not line.startswith('#') for line in locks)

    def prepare(self):
        config = configparser.ConfigParser(interpolation=None)
        config.optionxform = str
        override_path = Path(self.override_file_path)
        preserve = getattr(self, 'preserve_unrelated_settings', False)
        if preserve:
            original = _read(override_path)
            if original:
                config.read_string(original.decode('utf-8'))
            for schema, key in getattr(self, 'removed_keys', ()):
                if config.has_section(schema):
                    config.remove_option(schema, key)
                    if not config.items(schema):
                        config.remove_section(schema)
        restored_locks = getattr(self, 'restored_locks', {})
        self.locks = [path for path, locked in restored_locks.items() if locked]
        touched = set(getattr(self, 'historical_paths', ()))
        touched.update(restored_locks)

        for gsetting in self.gsettings:
            logdata = {}
            logdata['gsetting.schema'] = gsetting.schema
            logdata['gsetting.path'] = gsetting.path
            logdata['gsetting.value'] = gsetting.value
            logdata['gsetting.lock'] = gsetting.lock
            settings = Gio.Settings(schema=gsetting.schema)
            touched.add(dconf_path(settings, gsetting.path))
            log('D89', logdata)
            gsetting.apply(settings, config, self.locks)

        override = StringIO()
        config.write(override)
        lock_data = ''.join(lock + '\n' for lock in self.locks)
        previous = _read(self.lock_path)
        if getattr(self, 'preserve_unrelated_locks', False) and previous:
            retained = [line for line in previous.decode('utf-8').splitlines() if line not in touched]
            lock_data = ''.join(line + '\n' for line in sorted(set(retained + self.locks)))
        files = {override_path: override.getvalue().encode('utf-8'),
                  self.lock_path: lock_data.encode('utf-8'),
                  Path(self.__path_profile): self.__profile_data.encode('utf-8')}
        expected = {path: _read(path) for path in files if path not in (override_path, self.lock_path)}
        # Guard the bytes used by the merge, not a later, possibly edited file.
        expected[override_path] = original if preserve else _read(override_path)
        expected[self.lock_path] = previous
        if preserve and expected[Path(self.__path_profile)] is not None:
            files[Path(self.__path_profile)] = expected[Path(self.__path_profile)]
        self.locks_changed = previous != files[self.lock_path]
        return files, expected

    def apply(self):
        files, expected = self.prepare()
        os.makedirs(self.__path_local_dir, mode=0o755, exist_ok=True)
        for path, data in files.items():
            if data != expected[path]:
                path.parent.mkdir(mode=0o755, exist_ok=True, parents=True)
                path.write_bytes(data)

def _is_variant(value):
    variant_type = getattr(GLib, 'Variant', None)
    return isinstance(variant_type, type) and isinstance(value, variant_type)


def glib_map(value, glib_type):
    if _is_variant(value):
        if value.get_type_string() == glib_type:
            return value
        value = value.unpack()
    result_value = value

    if glib_type == 'i' or glib_type == 'b' or glib_type == 'q':
        result_value = GLib.Variant(glib_type, int(value))
    else:
        result_value = GLib.Variant(glib_type, value)

    return result_value

def dconf_path(settings, path):
    return settings.get_property("path") + path

def glib_value(schema, path, value, settings):
    # Get the key to modify
    key = settings.get_value(path)
    # Query the data type for the key
    glib_value_type = key.get_type_string()
    # Build the new value with the determined type
    return glib_map(value, glib_value_type)

def check_existing_gsettings (schema, path):
    source = Gio.SettingsSchemaSource.get_default()
    sourceSchema = source.lookup(schema, False) if source is not None else None
    if bool(sourceSchema) and sourceSchema.has_key(path):
        return True
    else:
        return False

class user_gsettings:
    def __init__(self):
        self.gsettings = []

    def append(self, schema, path, value, helper=None):
        if check_existing_gsettings(schema, path):
            self.gsettings.append(user_gsetting(schema, path, value, helper))
        else:
            logdata = {}
            logdata['schema'] = schema
            logdata['path'] = path
            logdata['data'] = value
            log('D151', logdata)

    def apply(self):
        for gsetting in self.gsettings:
            logdata = {}
            logdata['gsetting.schema'] = gsetting.schema
            logdata['gsetting.path'] = gsetting.path
            logdata['gsetting.value'] = gsetting.value
            log('D85', logdata)
            gsetting.apply()


class user_gsetting:
    def __init__(self, schema, path, value, helper_function=None):
        self.schema = schema
        self.path = path
        self.value = value
        self.helper_function = helper_function

    def apply(self):
        # Access the current schema
        settings = Gio.Settings(schema=self.schema)
        # Update result with helper function
        value = self.value
        if self.helper_function:
            if _is_variant(value):
                value = value.unpack()
            value = self.helper_function(self.schema, self.path, value)
        # Get typed value by schema
        result = glib_value(self.schema, self.path, value, settings)
        # Set the value
        if not settings.set_value(self.path, result):
            raise RuntimeError('GSettings did not accept the value')
        settings.sync()
        self.applied_value = result
