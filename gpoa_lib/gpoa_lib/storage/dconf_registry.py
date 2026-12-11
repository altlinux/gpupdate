#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2026 BaseALT Ltd.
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
import hashlib
import threading
from collections import OrderedDict
import itertools
from pathlib import Path
import re
import subprocess

REG_SZ = 1
REG_DWORD = 4
REG_MULTI_SZ = 7
DCONF_LOCK_ENABLED = 1
DCONF_DB_DIR_SUFFIX = '.d/'
INI_EXTENSION = '.ini'
POL_EXTENSION = '.pol'


class _MultiString(list):
    """One ordered registry value, not a mergeable legacy ADMX list."""


_DCONF_NUMERIC_SEGMENT_PREFIX = 'gpupdate-numseg-'
_DCONF_ESCAPED_SEGMENT_PREFIX = 'gpupdate-escseg-'
_DCONF_LITERAL_SEGMENT_PREFIX = _DCONF_ESCAPED_SEGMENT_PREFIX + 'hex-'

from .branch_filter import reserved_registry_key, without_branch_metadata
from .dynamic_attributes import RegistryKeyMetadata
from .policy_source import validate_db_path
from .windows_ca_policy import (WINDOWS_CA_TRANSPORT, collect_windows_ca, publish_windows_ca_snapshot,
                                reserved_windows_ca_key, stage_windows_cas,
                                without_windows_ca_snapshot)
from ..util.constants import TRUE_STRINGS
from ..util.browser_policy import is_browser_json_value
from ..util.ini_writer import write_ini_sections
from ..util.logging import log
from ..util.paths import get_dconf_config_path
from ..util.util import (
    add_prefix_to_keys,
    clean_data,
    get_uid_by_username,
    remove_keys_with_prefix,
    string_to_literal_eval,
    touch_file,
    try_dict_to_literal_eval,
)
from ..util.gpp_lifecycle import element_to_dict
from ..util.check_filters import FilterChecker

try:
    import gi
    gi.require_version("Gvdb", "1.0")
    gi.require_version("GLib", "2.0")
    from gi.repository import GLib, Gvdb
except (ImportError, ValueError):
    gi = None
    GLib = None
    Gvdb = None


class PregDconf():
    def __init__(self, keyname, valuename, type_preg, data):
        self.keyname = keyname
        self.valuename = valuename
        self.hive_key = '{}/{}'.format(self.keyname, self.valuename)
        self.type = type_preg
        self.data = data


class gplist(list):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

    def first(self):
        if self:
            return self[0]
        else:
            return None

    def count(self):
        return len(self)

class Dconf_registry():
    '''
    A class variable that represents a global registry dictionary shared among instances of the class
    '''
    _GpoPriority = 'Software/BaseALT/Policies/GpoPriority'
    _gpo_name = set()
    global_registry_dict = {_GpoPriority:{}}
    _branch_filter_metadata = {}
    previous_global_registry_dict = {}
    __template_file = '/usr/share/dconf/user_mandatory.template'
    _policies_path = 'Software/'
    _policies_win_path = 'SOFTWARE/'
    _gpt_read_flag = False
    _force = False
    __dconf_dict_flag = False
    __dconf_dict = {}
    _dconf_db = {}
    _dict_gpo_name_version_cache = {}
    _username = None
    _uid = None
    _envprofile = None
    _path_bin_system = "/etc/dconf/db/policy"

    list_keys = []
    _info = {}
    _counter_gpt = itertools.count(0)

    shortcuts = []
    folders = []
    files = []
    drives = []
    scheduledtasks = []
    environmentvariables = []
    inifiles = []
    services = []
    printers = []
    scripts = []
    networkshares = []

    _lock = threading.Lock()

    _true_strings = TRUE_STRINGS

    @classmethod
    def reset(cls):
        with cls._lock:
            cls._gpo_name = set()
            cls.global_registry_dict = {cls._GpoPriority: {}}
            cls._branch_filter_metadata = {}
            cls.previous_global_registry_dict = {}
            cls._gpt_read_flag = False
            cls._force = False
            cls.__dconf_dict_flag = False
            cls.__dconf_dict = {}
            cls._dconf_db = {}
            cls._dict_gpo_name_version_cache = {}
            cls._username = None
            cls._uid = None
            cls._envprofile = None
            cls.list_keys = []
            cls._info = {}
            cls._counter_gpt = itertools.count(0)
            cls.shortcuts = []
            cls.folders = []
            cls.files = []
            cls.drives = []
            cls.scheduledtasks = []
            cls.environmentvariables = []
            cls.inifiles = []
            cls.services = []
            cls.printers = []
            cls.scripts = []
            cls.networkshares = []

    @classmethod
    def set_info(cls, key , data):
        cls._info[key] = data


    @classmethod
    def get_info(cls, key):
        return cls._info.setdefault(key, None)

    @staticmethod
    def get_next_number():
        return next(Dconf_registry._counter_gpt)

    @staticmethod
    def get_matching_keys(path):
        if path[0] != '/':
            path = '/' + path
        logdata = {}
        envprofile = get_dconf_envprofile()
        try:
            with subprocess.Popen(['dconf', 'list', path],
                                       env=envprofile, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
                logdata['path'] = path
                log('D204', logdata)
                output, error = process.communicate(timeout=10)
            if not output and not error:
                return []
            if not error:
                keys = output.strip().split('\n')
                for key in keys:
                    Dconf_registry.get_matching_keys(f'{path}{key}')
            else:
                Dconf_registry.list_keys.append(path)
            return Dconf_registry.list_keys
        except Exception as exc:
            logdata['exc'] = exc
            log('E69', logdata)
            return []

    @staticmethod
    def get_key_values(keys):
        key_values = {}
        for key in (keys or []):
            key_values[key] = Dconf_registry.get_key_value(key)
        return key_values

    @staticmethod
    def get_key_value(key):
        logdata = {}
        envprofile = get_dconf_envprofile()
        try:
            with subprocess.Popen(['dconf', 'read', key],
                                       env=envprofile, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
                logdata['key'] = key
                output, error = process.communicate(timeout=10)

            if not error:
                return string_to_literal_eval(string_to_literal_eval(output))
            else:
                logdata['error'] = error
                log('D327', logdata)
        except Exception as exc:
            logdata['exc'] = exc
            log('E70', logdata)

        result = None
        try:
            keys = key.lstrip('/').split('/')
            reg_key = '/'.join(keys[:-1])
            reg_val = keys[-1]
            db = Dconf_registry._dconf_db
            if db and reg_key in db and reg_val in db[reg_key]:
                result = db[reg_key][reg_val]
        except Exception as exc:
            log('D328', {'key': key, 'exc': exc})
        return result

    @staticmethod
    def dconf_update(uid=None, db_name=None, strict=False, *, db_path=None):
        logdata = {}
        db_path = validate_db_path(db_path, db_name)
        if db_path is not None:
            path_dconf_config = db_path + '.d/'
            db_file = db_path
        elif db_name:
            path_dconf_config = f'/etc/dconf/db/{db_name}.d/'
            db_file = f'/etc/dconf/db/{db_name}'
        else:
            path_dconf_config = get_dconf_config_path(uid)
            db_file = path_dconf_config.removesuffix(DCONF_DB_DIR_SUFFIX)
        try:
            process = subprocess.run(['dconf', 'compile', db_file, path_dconf_config],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     text=True, timeout=30)
        except Exception as exc:
            logdata['exc'] = exc
            log('E72', logdata)
            if strict:
                raise
            return

        if process.stderr or process.returncode:
            logdata['error'] = process.stderr or f'dconf compile exited with status {process.returncode}'
            log('E71', logdata)
        else:
            logdata['output'] = process.stdout
            log('I16', logdata)
        if strict:
            process.check_returncode()

    @classmethod
    def check_profile_template(cls):
        if Path(cls.__template_file).exists():
            return True
        else:
            return None

    @classmethod
    def update_dict_to_previous(cls):
        from .original_state import CAPTURE_PENDING, CAPTURE_PENDING_KEY
        pending = cls._dconf_db.get(CAPTURE_PENDING, {}).get(CAPTURE_PENDING_KEY)
        previous = without_windows_ca_snapshot(without_branch_metadata(cls._dconf_db))
        dict_clean_previous = remove_keys_with_prefix(previous)
        if isinstance(pending, list) and all(type(key) is str for key in pending):
            pending = set(pending)
            dict_clean_previous = {
                branch: {key: value for key, value in fields.items()
                         if (branch + '/' + key).casefold() not in pending}
                for branch, fields in dict_clean_previous.items()
            }
        dict_with_previous = add_prefix_to_keys(dict_clean_previous)
        cls.global_registry_dict.update(dict_with_previous)

    @classmethod
    def apply_template(cls, uid, *, preserve_existing=False):
        logdata = {}
        if uid and cls.check_profile_template():
            with open(cls.__template_file, "r") as f:
                template = f.read()
            # Replace the "{uid}" placeholder with the actual UID value
            content = template.replace("{{uid}}", str(uid))

        elif uid:
            content = f"user-db:user\n" \
              f"system-db:distr\n" \
              f"system-db:policy\n" \
              f"system-db:policy{uid}\n" \
              f"system-db:local\n" \
              f"system-db:default\n" \
              f"system-db:local\n" \
              f"system-db:policy{uid}\n" \
              f"system-db:policy\n" \
              f"system-db:distr\n"
        else:
            logdata['uid'] = uid
            log('W24', logdata)
            return

        original = content
        lines = content.splitlines()
        if any(line.strip().startswith('system-db:dirty_gpoa') for line in lines):
            raise ValueError('dirty_gpoa must never be included in a dconf profile')
        legacy = (f'user-db:user\nsystem-db:distr\nsystem-db:policy\n'
                  f'system-db:policy{uid}\nsystem-db:local\nsystem-db:default\n'
                  f'system-db:local\nsystem-db:policy{uid}\nsystem-db:policy\nsystem-db:distr\n')
        from .registry_profile import publish_user_profile
        allowed = (original.encode('utf-8'), legacy.encode('utf-8')) if preserve_existing else None
        publish_user_profile(uid, content, allowed_old=allowed)


    @classmethod
    def get_policies_from_dconf(cls):
        return cls.get_dictionary_from_dconf(cls._policies_path, cls._policies_win_path)


    @classmethod
    def get_dictionary_from_dconf(cls, *startswith_list):
        output_dict = {}
        for startswith in startswith_list:
            dconf_dict = cls.get_key_values(cls.get_matching_keys(startswith))
            for key, value in dconf_dict.items():
                keys_tmp = key.split('/')
                section = decode_dconf_path('/'.join(keys_tmp[:-1])[1:])
                keyname = decode_dconf_segment(keys_tmp[-1])
                update_dict(output_dict.setdefault(section, {}), {keyname: str(value)})

        log('D207', {'keys': len(output_dict)})
        return output_dict


    @classmethod
    def get_dictionary_from_dconf_file_db(cls, uid=None, path_bin=None, save_dconf_db=False, strict=False):
        logdata = {}
        error_skip = None
        if path_bin:
            error_skip = True
        elif not uid:
            path_bin = cls._path_bin_system
        else:
            path_bin = cls._path_bin_system + str(uid)
        output_dict = {}
        try:
            contents = GLib.file_get_contents(path_bin)
            if contents[0]:
                bytes1 = GLib.Bytes.new(contents[1])
                table = Gvdb.Table.new_from_bytes(bytes1, True)

                name_list = Gvdb.Table.get_names(table)
                for name in name_list:
                    value = Gvdb.Table.get_value(table, name)
                    if value is None:
                        continue
                    list_path = name.split('/')
                    section = decode_dconf_path('/'.join(list_path[1:-1]))
                    keyname = decode_dconf_segment(list_path[-1])
                    if value.is_of_type(GLib.VariantType('s')):
                        part = output_dict.setdefault(section, {})
                        part[keyname] = value.get_string()
                    elif value.is_of_type(GLib.VariantType('i')):
                        part = output_dict.setdefault(section, {})
                        part[keyname] = value.get_int32()
                    elif value.is_of_type(GLib.VariantType('as')):
                        part = output_dict.setdefault(section, {})
                        part[keyname] = value.unpack()
        except Exception as exc:
            logdata['exc'] = exc
            logdata['path_bin'] = path_bin
            if strict:
                raise
            if not error_skip:
                log('W56', logdata)
            else:
                log('D217', logdata)
        if save_dconf_db:
            Dconf_registry._dconf_db = output_dict
        return output_dict


    @classmethod
    def get_policy_data(cls, uid=None):
        """Read a policy target; profile views override only their own target."""
        data = cls.get_dictionary_from_dconf_file_db(uid)
        return without_branch_metadata(data)

    @classmethod
    def filter_entries(cls, startswith, registry_dict = None):
        if registry_dict is None:
            registry_dict = cls.global_registry_dict
        if startswith[-1] == '%':
            startswith = startswith[:-1]
            if startswith[-1] == '/' or startswith[-1] == '\\':
                startswith = startswith[:-1]
            return filter_dict_keys(startswith, flatten_dictionary(registry_dict))
        return filter_dict_keys(startswith, flatten_dictionary(registry_dict))


    @classmethod
    def filter_hklm_entries(cls, startswith):
        pregs = cls.filter_entries(startswith)
        list_entiers = list()
        for keyname, value in pregs.items():
            if isinstance(value, dict):
                for valuename, data in value.items():
                    list_entiers.append(PregDconf(
                        keyname, convert_string_dconf(valuename), find_preg_type(data), data))
            elif isinstance(value, list):
                for data in value:
                    list_entiers.append(PregDconf(
                        keyname, data, find_preg_type(data), data))
            else:
                list_entiers.append(PregDconf(
                        '/'.join(keyname.split('/')[:-1]), convert_string_dconf(keyname.split('/')[-1]), find_preg_type(value), value))


        return gplist(list_entiers)


    @classmethod
    def filter_hkcu_entries(cls, startswith):
        return cls.filter_hklm_entries(startswith)


    @classmethod
    def get_storage(cls,dictionary = None):
        if dictionary:
            result = dictionary
        elif Dconf_registry._gpt_read_flag:
            result = Dconf_registry.global_registry_dict
        else:
            if Dconf_registry.__dconf_dict_flag:
                result = Dconf_registry.__dconf_dict
            else:
                Dconf_registry.__dconf_dict = Dconf_registry.get_policies_from_dconf()
                result = Dconf_registry.__dconf_dict
                Dconf_registry.__dconf_dict_flag = True
        return result


    @classmethod
    def filling_storage_from_dconf(cls):
        Dconf_registry.global_registry_dict = Dconf_registry.get_storage()


    @classmethod
    def get_entry(cls, path, dictionary = None, preg = True):
        logdata = {}
        result = Dconf_registry.get_storage(dictionary)

        keys = path.split("\\") if "\\" in path else path.split("/")
        key = '/'.join(keys[:-1]) if keys[0] else '/'.join(keys[:-1])[1:]

        if isinstance(result, dict) and key in result.keys():
            data = result.get(key).get(keys[-1])
            return PregDconf(
                key, convert_string_dconf(keys[-1]), find_preg_type(data), data) if preg else data
        else:
            logdata['path'] = path
            log('D208', logdata)
            return None

    @classmethod
    def check_enable_key(cls ,key):
        data = cls.get_entry(key, preg = False)
        if data:
            if isinstance(data, str):
                return True if data in cls._true_strings else False
            elif isinstance(data, int):
                return bool(data)
            else:
                return False
        return False

    @classmethod
    def get_hkcu_entry(cls, hive_key, dictionary = None):
        return cls.get_hklm_entry(hive_key, dictionary)


    @classmethod
    def get_hklm_entry(cls, hive_key, dictionary = None):
        return cls.get_entry(hive_key, dictionary)

    @classmethod
    def get_single_entry(cls, path):
        """Read one legacy registry entry without loading both Software trees."""
        if cls._gpt_read_flag or cls.__dconf_dict_flag:
            return cls.get_entry(path)
        normalized = path.replace('\\', '/').lstrip('/')
        key, _, name = normalized.rpartition('/')
        value = cls._dconf_db.get(key, {}).get(name)
        try:
            process = subprocess.run(
                ['dconf', 'read', '/' + encode_dconf_path(normalized)],
                env=get_dconf_envprofile(), stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, timeout=10)
            if process.stderr or process.returncode:
                error = process.stderr or f'dconf read exited with status {process.returncode}'
                log('D327', {'key': path, 'error': error})
            else:
                if not process.stdout.strip():
                    return None
                value = str(string_to_literal_eval(string_to_literal_eval(process.stdout)))
        except Exception as exc:
            log('E70', {'key': path, 'exc': exc})
        if value is None:
            return None
        # The legacy full-profile reader exposes dconf values as strings.
        value = str(value)
        return PregDconf(key, convert_string_dconf(name), find_preg_type(value), value)



    @classmethod
    def add_shortcut(cls, sc_obj, policy_name, policy_guid=None):
        sc_obj.policy_name = policy_name
        sc_obj.policy_guid = policy_guid
        with cls._lock:
            cls.shortcuts.append(sc_obj)


    @classmethod
    def add_printer(cls, pobj, policy_name, policy_guid=None):
        pobj.policy_name = policy_name
        pobj.policy_guid = policy_guid
        with cls._lock:
            cls.printers.append(pobj)


    @classmethod
    def add_drive(cls, dobj, policy_name, policy_guid=None):
        dobj.policy_name = policy_name
        dobj.policy_guid = policy_guid
        with cls._lock:
            cls.drives.append(dobj)


    @classmethod
    def add_folder(cls, fobj, policy_name, policy_guid=None):
        fobj.policy_name = policy_name
        fobj.policy_guid = policy_guid
        with cls._lock:
            cls.folders.append(fobj)


    @classmethod
    def add_envvar(cls, evobj, policy_name, policy_guid=None):
        evobj.policy_name = policy_name
        evobj.policy_guid = policy_guid
        with cls._lock:
            cls.environmentvariables.append(evobj)


    @classmethod
    def add_script(cls, scrobj, policy_name, policy_guid=None):
        scrobj.policy_name = policy_name
        scrobj.policy_guid = policy_guid
        with cls._lock:
            cls.scripts.append(scrobj)


    @classmethod
    def add_file(cls, fileobj, policy_name, policy_guid=None):
        fileobj.policy_name = policy_name
        fileobj.policy_guid = policy_guid
        with cls._lock:
            cls.files.append(fileobj)


    @classmethod
    def add_ini(cls, iniobj, policy_name, policy_guid=None):
        iniobj.policy_name = policy_name
        iniobj.policy_guid = policy_guid
        with cls._lock:
            cls.inifiles.append(iniobj)


    @classmethod
    def add_networkshare(cls, networkshareobj, policy_name, policy_guid=None):
        networkshareobj.policy_name = policy_name
        networkshareobj.policy_guid = policy_guid
        with cls._lock:
            cls.networkshares.append(networkshareobj)


    @classmethod
    def get_shortcuts(cls, username=None):
        '''Get shortcuts filtered by computer/domain filters.

        Args:
            username (str, optional): Username for future user filters

        Returns:
            list: Filtered list of shortcuts
        '''
        return _filter_objects(cls.shortcuts, username)


    @classmethod
    def get_printers(cls, username=None):
        '''Get printers filtered by computer/domain filters.

        Args:
            username (str, optional): Username for future user filters

        Returns:
            list: Filtered list of printers
        '''
        return _filter_objects(cls.printers, username)


    @classmethod
    def get_drives(cls, username=None):
        '''Get drives filtered by computer/domain filters.

        Args:
            username (str, optional): Username for future user filters

        Returns:
            list: Filtered list of drives
        '''
        return _filter_objects(cls.drives, username)

    @classmethod
    def get_folders(cls, username=None):
        '''Get folders filtered by computer/domain filters.

        Args:
            username (str, optional): Username for future user filters

        Returns:
            list: Filtered list of folders
        '''
        return _filter_objects(cls.folders, username)


    @classmethod
    def get_envvars(cls, username=None):
        '''Get environment variables filtered by computer/domain filters.

        Args:
            username (str, optional): Username for future user filters

        Returns:
            list: Filtered list of environment variables
        '''
        return _filter_objects(cls.environmentvariables, username)


    @classmethod
    def get_scripts(cls, action):
        action_scripts = list()
        for part in cls.scripts:
            if action == 'LOGON' and part.action == 'LOGON':
                action_scripts.append(part)
            elif action == 'LOGOFF' and part.action == 'LOGOFF':
                action_scripts.append(part)
            elif action == 'STARTUP' and part.action == 'STARTUP':
                action_scripts.append(part)
            elif action == 'SHUTDOWN' and part.action == 'SHUTDOWN':
                action_scripts.append(part)
        return action_scripts


    @classmethod
    def get_files(cls, username=None):
        '''Get files filtered by computer/domain filters.

        Args:
            username (str, optional): Username for future user filters

        Returns:
            list: Filtered list of files
        '''
        return _filter_objects(cls.files, username)


    @classmethod
    def get_networkshare(cls, username=None):
        '''Get network shares filtered by computer/domain filters.

        Args:
            username (str, optional): Username for future user filters

        Returns:
            list: Filtered list of network shares
        '''
        return _filter_objects(cls.networkshares, username)


    @classmethod
    def get_ini(cls, username=None):
        '''Get ini files filtered by computer/domain filters.

        Args:
            username (str, optional): Username for future user filters

        Returns:
            list: Filtered list of ini files
        '''
        return _filter_objects(cls.inifiles, username)


    @classmethod
    def wipe_user(cls):
        cls.wipe_hklm()


    @classmethod
    def wipe_hklm(cls):
        with cls._lock:
            cls.global_registry_dict = {cls._GpoPriority: {}}
            cls._branch_filter_metadata = {}
            cls.list_keys = []


def filter_dict_keys(starting_string, input_dict):
    result = dict()
    for key in input_dict:
        key_list = remove_empty_values(re.split(r'\\|/', key))
        start_list = remove_empty_values(re.split(r'\\|/', starting_string))
        if key_list[:len(start_list)] == start_list:
            result[key] = input_dict.get(key)

    return result


FILTER_RUN_ONCE = 'FilterRunOnce'

def _evaluate_filters(filters, username=None):
    '''Evaluate filter list for current context.

    Args:
        filters (list[Filter]): List of filter objects
        username (str, optional): Username for future user filters

    Returns:
        bool: True if all filters pass
    '''
    if not filters:
        return True

    filter_handlers = FilterChecker._get_handlers()

    first_result = True
    for i, filter_obj in enumerate(filters):
        filter_type = filter_obj.filter_type

        if filter_type == FILTER_RUN_ONCE:
            continue

        handler = filter_handlers.get(filter_type)

        if handler:
            filter_result = handler(filter_obj, username)
            # Get negate attribute for known filters
            negate = getattr(filter_obj, 'negate', False)
            if isinstance(negate, str):
                negate = negate.lower() in ('true', '1', 'yes')
        else:
            logdata = {'filter_type': filter_type}
            log('W48', logdata)
            filter_result = False
            # Unknown filters always block, ignore negate
            negate = False

        if negate:
            filter_result = not filter_result

        if i == 0:
            first_result = filter_result
        else:
            operator = getattr(filter_obj, 'bool', 'AND')
            if isinstance(operator, str):
                operator = operator.upper()
            else:
                operator = 'AND'

            if operator == 'OR':
                first_result = first_result or filter_result
            else:
                first_result = first_result and filter_result

    return first_result


def _filter_objects(objects, username=None):
    '''Filter objects by evaluating their filters.

    Args:
        objects (list): List of objects with optional 'filters' attribute
        username (str, optional): Username for future user filters

    Returns:
        list: Filtered list of objects
    '''
    filtered = []
    for obj in objects:
        filters = getattr(obj, 'filters', [])
        if _evaluate_filters(filters, username):
            filtered.append(obj)

    return filtered


def find_preg_type(argument):
    if isinstance(argument, int):
        return REG_DWORD
    else:
        return REG_SZ


def update_dict(dict1, dict2, save_key=None):
    '''
    Updates dict1 with the key-value pairs from dict2
    '''
    for key, value in dict2.items():
        if key in dict1:
            # If both values are dictionaries, recursively call the update_dict function
            if isinstance(dict1[key], dict) and isinstance(value, dict):
                save_key = key
                update_dict(dict1[key], value, save_key)
            elif isinstance(dict1[key], _MultiString) or isinstance(value, _MultiString):
                dict1[key] = value
            # Legacy ADMX lists retain their existing additive semantics.
            elif isinstance(dict1[key], list):
                dict1[key].extend(set(value) - set(dict1[key]))
            else:
                # If the value in dict1 is not a dictionary or the value in dict2 is not a dictionary,
                # replace the value in dict1 with the value from dict2
                if save_key and save_key.startswith('Source'):
                    value.reloaded_with_policy_key = [dict1[key].policy_name]
                    if dict1[key].reloaded_with_policy_key:
                        value.reloaded_with_policy_key += dict1[key].reloaded_with_policy_key
                    dict1[key] = value
                else:
                    dict1[key] = value
        else:
            # If the key does not exist in dict1, add the key-value pair from dict2 to dict1
            dict1[key] = value


def add_to_dict(string, username, gpo_info):
    if gpo_info:
        counter = gpo_info.counter
        display_name = gpo_info.display_name
        name = gpo_info.name
        version = gpo_info.version
    else:
        counter = 0
        display_name = 'Local Policy'
        name = None
        version = None

    if username is None or username == 'Machine':
        machine= '{}/Machine/{}'.format(Dconf_registry._GpoPriority, counter)
        dictionary = Dconf_registry.global_registry_dict.setdefault(machine, dict())
    else:
        origin = getattr(gpo_info, 'policy_origin', None)
        identity = (origin, name) if origin else name
        if identity in Dconf_registry._gpo_name:
            return
        user = '{}/User/{}'.format(Dconf_registry._GpoPriority, counter)
        dictionary = Dconf_registry.global_registry_dict.setdefault(user, dict())
        Dconf_registry._gpo_name.add(identity)

    dictionary['display_name'] = display_name
    dictionary['name'] = name
    dictionary['version'] = str(version)
    dictionary['correct_path'] = string
    if gpo_info and getattr(gpo_info, 'cache_source', None):
        dictionary['cache_source'] = gpo_info.cache_source
    if gpo_info and getattr(gpo_info, 'policy_origin', None):
        dictionary['policy_origin'] = gpo_info.policy_origin

def get_mod_previous_value(key_source, key_valuename):
    missing = object()
    stored = (Dconf_registry._dconf_db
            .get(key_source, {})
            .get(key_valuename, missing))
    if stored is missing:
        return None
    previous_source = try_dict_to_literal_eval(stored)
    if previous_source is None:
        # Unlike browser values, a present Source record must be a dictionary.
        # Parser exception text can contain policy data; report only its key.
        log('D274', {'key': f'{key_source}/{key_valuename}',
                     'exc': 'Expected a serialized dictionary'})
        return None
    return previous_source.get('mod_previous_value')

def get_previous_value(key_source, key_valuename):
    previous = key_source.replace('Source', 'Previous')
    return (Dconf_registry._dconf_db
            .get(previous, {})
            .get(key_valuename, None))

_SOURCE_POLICY_BRANCH = 'Software/BaseALT/Policies/Sources'
SOURCE_REPOSITORY_BRANCH = _SOURCE_POLICY_BRANCH + '/ByPolicy'
SOURCE_REPOSITORY_VALUE = 'RepositoryParameters'
SOURCE_REPOSITORY_FORMAT = '2'  # Legacy URL/vendor/directory form.
SOURCE_LIST_FORMAT = '3'
SOURCE_LIST_REGISTRY_KEY = _SOURCE_POLICY_BRANCH + '/Entries'
SOURCE_LIST_MAX_ROWS = 64
SOURCE_LIST_MAX_LINE_CHARS = 4096
APT_VENDORS_BRANCH = 'Software/BaseALT/Policies/APTVendors'
APT_VENDORS_VALUE = 'VendorParameters'
APT_VENDORS_FORMAT = '1'
APT_TRANSPORT_BRANCH = 'Software/BaseALT/Policies/APTTransport'
APT_TRANSPORT_VALUE = 'ProtocolParameters'
APT_TRANSPORT_FORMAT = '1'
APT_EXTRA_PROTOCOLS = frozenset({'http', 'ftp', 'rsync'})
_CA_BRANCH = 'Software/BaseALT/Policies/Certificates/TrustedCA'
CA_RECORD_BRANCH = 'Software/BaseALT/Policies/Certificates/ByPolicy'
CA_RECORD_VALUE = 'AnchorParameters'
CA_RECORD_FORMAT = '1'
CA_MANIFEST_BRANCH = 'Software/BaseALT/Policies/Certificates/Transport'
CA_MANIFEST_VALUE = 'Contributions'


def _source_repository_root(path):
    path = path.replace('\\', '/').strip('/').casefold()
    if path == _SOURCE_POLICY_BRANCH.casefold() or path.startswith(_SOURCE_POLICY_BRANCH.casefold() + '/'):
        return _SOURCE_POLICY_BRANCH
    return None


def source_repository_key(name, source=None):
    """Stable domain-scoped GPO identity, never its display name or link order."""
    return _gpo_record_key(SOURCE_REPOSITORY_BRANCH, name, source)


def _gpo_record_key(branch, name, source):
    identity = gpo_cache_key(name, source)
    if identity is None:
        return None
    domain, identifier = identity
    scope = hashlib.sha256(domain.encode('utf-8')).hexdigest()
    return branch + '/gpo-' + scope + '-' + identifier


def _load_source_repository(entry, records):
    """Keep ADMX list entries, or legacy form fields, together for this GPO."""
    path = entry.keyname.replace('\\', '/').strip('/')
    root = _source_repository_root(path)
    if root is None:
        return False
    values = records.setdefault(root, {})
    if entry.valuename.casefold().startswith('**del'):
        return True
    suffix = path[len(root):].casefold()
    if path.casefold() == SOURCE_LIST_REGISTRY_KEY.casefold():
        rows = values.setdefault('Entries', {})
        match = re.fullmatch(r'entry([1-9][0-9]?)', entry.valuename, re.ASCII | re.IGNORECASE)
        number = int(match[1]) if match else 0
        if (not 1 <= number <= SOURCE_LIST_MAX_ROWS or number in rows or entry.type != REG_SZ or
                type(entry.data) is not str):
            values['Invalid'] = 1
        elif len(entry.data) > SOURCE_LIST_MAX_LINE_CHARS:
            # A placeholder preserves the row's position without storing its
            # contents. The enabled list parser rejects the empty line.
            rows[number] = ''
        else:
            rows[number] = entry.data
    elif suffix == '/directories':
        rows = values.setdefault('Directories', _MultiString())
        if entry.type != REG_SZ or type(entry.data) is not str:
            values['Invalid'] = 1
        else:
            rows.extend((entry.valuename, entry.data))
    elif not suffix:
        field = {'enabled': 'Enabled', 'listenabled': 'ListEnabled',
                 'url': 'URL', 'vendor': 'Vendor'}.get(entry.valuename.casefold())
        expected, value_type = ((REG_DWORD, int) if field in ('Enabled', 'ListEnabled')
                                else (REG_SZ, str))
        if field is None or entry.type != expected or type(entry.data) is not value_type:
            values['Invalid'] = 1
        elif field in values:
            values['Invalid'] = 1
        else:
            values[field] = entry.data
    else:
        values['Invalid'] = 1
    return True


def _record_location(branch, policy_name, gpo_info, pathfile):
    if gpo_info is not None:
        root = _gpo_record_key(branch, getattr(gpo_info, 'name', None),
            getattr(gpo_info, 'cache_source', None) or Dconf_registry.get_info('domain'))
    else:
        root = branch + '/local' if policy_name == 'Local Policy' else None
    if root is not None:
        return root, True
    # Unknown origins must stay visible rather than silently removing policy.
    token = hashlib.sha256(str(pathfile).encode('utf-8')).hexdigest()
    return branch + '/invalid-' + token, False


def _put_gpo_record(target, root, value, parameters, policy_name):
    source = 'Source/' + root
    old_fields = next((fields for key, fields in target.items()
                       if key.casefold() == source.casefold() and isinstance(fields, dict)), {})
    previous = get_previous_value(root, value)
    original = previous if previous != parameters else get_mod_previous_value(source, value)
    item = RegistryKeyMetadata(policy_name, REG_MULTI_SZ, mod_previous_value=original)
    old = old_fields.get(value)
    if isinstance(old, RegistryKeyMetadata):
        item.reloaded_with_policy_key = [old.policy_name] + (old.reloaded_with_policy_key or [])
    target[root] = {value: parameters}
    target[source] = {value: item}


def _load_apt_vendor(entry, values):
    path = entry.keyname.replace('\\', '/').strip('/').casefold()
    branch = APT_VENDORS_BRANCH.casefold()
    if path != branch and not path.startswith(branch + '/'):
        return False
    if entry.valuename.casefold().startswith('**del'):
        return True
    if path == branch + '/definitions' and entry.type == REG_SZ and type(entry.data) is str:
        values.setdefault('Definitions', []).extend((entry.valuename, entry.data))
    elif (path == branch and entry.valuename.casefold() == 'enabled' and
          entry.type == REG_DWORD and type(entry.data) is int and 'Enabled' not in values):
        values['Enabled'] = entry.data
    else:
        values['Invalid'] = True
    return True


def _merge_apt_vendors(target, values, policy_name, gpo_info, pathfile):
    if values:
        root, known = _record_location(APT_VENDORS_BRANCH + '/ByPolicy', policy_name,
                                       gpo_info, pathfile)
        parameters = _MultiString([
            APT_VENDORS_FORMAT if known and not values.get('Invalid') else 'invalid',
            str(values.get('Enabled', '')), *values.get('Definitions', [])])
        _put_gpo_record(target, root, APT_VENDORS_VALUE, parameters, policy_name)


def _load_apt_transport(entry, values):
    path = entry.keyname.replace('\\', '/').strip('/').casefold()
    branch = APT_TRANSPORT_BRANCH.casefold()
    if path != branch and not path.startswith(branch + '/'):
        return False
    if values is None or entry.valuename.casefold().startswith('**del'):
        return True
    if (path == branch and entry.valuename.casefold() == 'enabled' and
            entry.type == REG_DWORD and type(entry.data) is int and
            entry.data in (0, 1) and 'Enabled' not in values):
        values['Enabled'] = entry.data
    elif path == branch + '/protocols':
        rows = values.setdefault('Protocols', {})
        match = re.fullmatch(r'protocol([1-3])', entry.valuename, re.ASCII | re.IGNORECASE)
        if (match and match[1] not in rows and entry.type == REG_SZ and
                type(entry.data) is str and entry.data in APT_EXTRA_PROTOCOLS and
                entry.data not in rows.values()):
            rows[match[1]] = entry.data
        else:
            values['Invalid'] = True
    else:
        values['Invalid'] = True
    return True


def _merge_apt_transport(target, values, policy_name):
    if not values:
        return  # Deletion-only entries do not configure this singleton policy.
    enabled = values.get('Enabled')
    rows = values.get('Protocols', {})
    if values.get('Invalid') or enabled is None or (enabled == 1 and not rows):
        parameters = _MultiString(['invalid'])
    else:
        parameters = _MultiString([APT_TRANSPORT_FORMAT, str(enabled)])
        if enabled:
            parameters.extend(rows[index] for index in sorted(rows))
    # GPOs are loaded in precedence order. Replace the entire previous list.
    _put_gpo_record(target, APT_TRANSPORT_BRANCH, APT_TRANSPORT_VALUE, parameters, policy_name)


def _collect_ca_entry(entry, values):
    path = entry.keyname.replace('\\', '/').strip('/').casefold()
    branch = _CA_BRANCH.casefold()
    if path == branch or path.startswith(branch + '/'):
        if entry.valuename.casefold().startswith('**del'):
            return
        if path == branch and entry.type == REG_SZ and type(entry.data) is str:
            # Copying a one-line Base64 value can include its final line ending.
            # Leave embedded breaks and other characters for strict validation.
            ending = '\r\n' if entry.data.endswith('\r\n') else '\n'
            values.setdefault('anchors', []).extend((entry.valuename, entry.data.removesuffix(ending)))
        else:
            values['invalid'] = True


def _merge_ca_entries(target, values, policy_name, gpo_info, pathfile):
    if values:
        root, known = _record_location(CA_RECORD_BRANCH, policy_name, gpo_info, pathfile)
        parameters = _MultiString([
            CA_RECORD_FORMAT if known and not values.get('invalid') else 'invalid',
            *values.get('anchors', [])])
        _put_gpo_record(target, root, CA_RECORD_VALUE, parameters, policy_name)
        manifest = target.setdefault(CA_MANIFEST_BRANCH, {}).setdefault(
            CA_MANIFEST_VALUE, _MultiString(['1']))
        origin = root.rsplit('/', 1)[-1]
        if origin not in manifest:
            manifest.append(origin)
            manifest[1:] = sorted(manifest[1:])


def _merge_source_repositories(target, records, policy_name, gpo_info, pathfile):
    """Collect one complete Source contribution per GPO.

    Keep the same dconf value for both formats so a native lock or fallback
    selects a whole record. Never combine old fields with complete APT lines.
    """
    for values in records.values():
        root, known_origin = _record_location(SOURCE_REPOSITORY_BRANCH, policy_name,
                                              gpo_info, pathfile)
        if not values:
            # Deletion directives alone withdraw this contribution, not other
            # GPOs' records. Do not publish a new incomplete repository.
            target.pop(root, None)
            target.pop('Source/' + root, None)
            continue
        valid = known_origin and not values.get('Invalid')
        if 'ListEnabled' in values or 'Entries' in values:
            if {'Enabled', 'URL', 'Vendor', 'Directories'} & values.keys():
                parameters = _MultiString(['mixed-formats'])
            elif not valid:
                parameters = _MultiString(['invalid'])
            else:
                rows = values.get('Entries', {})
                parameters = _MultiString([
                    SOURCE_LIST_FORMAT, str(values.get('ListEnabled', '')),
                    *(rows[index] for index in sorted(rows))])
        else:
            parameters = _MultiString([
                SOURCE_REPOSITORY_FORMAT if valid else 'invalid',
                str(values.get('Enabled', '')), values.get('URL', ''), values.get('Vendor', ''),
                *values.get('Directories', [])])
        _put_gpo_record(target, root, SOURCE_REPOSITORY_VALUE, parameters, policy_name)


def load_preg_dconf(pregfile, pathfile, policy_name, username, gpo_info):
    '''
    Loads the configuration from preg registry into a dictionary
    '''
    # Prefix for storing key data
    source_pre = "Source"
    dd = dict()
    repositories = {}
    vendors = {}
    transport = {} if username is None else None
    certificates = {}
    windows_cas = [] if username is None else None
    for i in pregfile.entries:
        if reserved_registry_key(i.keyname) or reserved_windows_ca_key(i.keyname):
            continue
        if windows_cas is not None and collect_windows_ca(i, windows_cas):
            continue
        if (_load_source_repository(i, repositories) or _load_apt_vendor(i, vendors) or
                _load_apt_transport(i, transport)):
            continue
        # Keep the flat projection for readers that predate CA records.
        _collect_ca_entry(i, certificates)
        # Skip this entry if the valuename starts with '**del'
        if i.valuename.lower().startswith('**del'):
            continue
        valuename = i.valuename
        data = check_data(i.data, i.type, i.keyname)
        if i.valuename != i.data and i.valuename:
            key_registry_source = f"{source_pre}/{i.keyname}".replace('\\', '/')
            key_registry = f"{i.keyname}".replace('\\', '/')
            key_valuename = convert_string_dconf(valuename.replace('\\', '/'))
            if i.keyname.replace('\\', '/') in dd:
                # If the key exists in dd, update its value with the new key-value pair
                dd[i.keyname.replace('\\', '/')].update({key_valuename:data})
                mod_previous_value = get_mod_previous_value(key_registry_source, key_valuename)
                previous_value = get_previous_value(key_registry, key_valuename)
                if previous_value != data:
                    (dd[key_registry_source]
                     .update({key_valuename:RegistryKeyMetadata(policy_name, i.type, mod_previous_value=previous_value)}))
                else:
                    (dd[key_registry_source]
                     .update({key_valuename:RegistryKeyMetadata(policy_name, i.type, mod_previous_value=mod_previous_value)}))
            else:
                # If the key does not exist in dd, create a new key-value pair
                dd[i.keyname.replace('\\', '/')] = {key_valuename:data}
                mod_previous_value = get_mod_previous_value(key_registry_source, key_valuename)
                previous_value = get_previous_value(key_registry, key_valuename)
                if previous_value != data:
                    dd[key_registry_source] = {key_valuename:RegistryKeyMetadata(policy_name, i.type, mod_previous_value=previous_value)}
                else:
                    dd[key_registry_source] = {key_valuename:RegistryKeyMetadata(policy_name, i.type, mod_previous_value=mod_previous_value)}

        elif not i.valuename:
            keyname_tmp = i.keyname.replace('\\', '/').split('/')
            keyname = '/'.join(keyname_tmp[:-1])
            mod_previous_value = get_mod_previous_value(f"{source_pre}/{keyname}", keyname_tmp[-1])
            previous_value = get_previous_value(f"{keyname}", keyname_tmp[-1])
            if keyname in dd:
                # If the key exists in dd, update its value with the new key-value pair
                dd[keyname].update({keyname_tmp[-1]:data})
                if previous_value != data:
                    dd[f"{source_pre}/{keyname}"].update({keyname_tmp[-1]:RegistryKeyMetadata(policy_name, i.type, mod_previous_value=previous_value)})
                else:
                    dd[f"{source_pre}/{keyname}"].update({keyname_tmp[-1]:RegistryKeyMetadata(policy_name, i.type, mod_previous_value=mod_previous_value)})
            else:
                # If the key does not exist in dd, create a new key-value pair
                dd[keyname] = {keyname_tmp[-1]:data}
                if previous_value != data:
                    dd[f"{source_pre}/{keyname}"] = {keyname_tmp[-1]:RegistryKeyMetadata(policy_name, i.type, mod_previous_value=previous_value)}
                else:
                    dd[f"{source_pre}/{keyname}"] = {keyname_tmp[-1]:RegistryKeyMetadata(policy_name, i.type, mod_previous_value=mod_previous_value)}

        else:
            # If the value name is the same as the data,
            # split the keyname and add the data to the appropriate location in dd.
            all_list_key = i.keyname.split('\\')
            key_d ='/'.join(all_list_key[:-1])
            dd_target = dd.setdefault(key_d,{})
            key_source = f"Source/{key_d}"
            dd_target_source = dd.setdefault(key_source, {})
            dd_target.setdefault(all_list_key[-1], []).append(data)
            data_list = dd_target[all_list_key[-1]]
            mod_previous_value = get_mod_previous_value(key_source, all_list_key[-1])
            previous_value = get_previous_value(key_d, all_list_key[-1])
            if previous_value != str(data_list):
                dd_target_source[all_list_key[-1]] = RegistryKeyMetadata(policy_name, i.type, is_list=True, mod_previous_value=previous_value)
            else:
                dd_target_source[all_list_key[-1]] = RegistryKeyMetadata(policy_name, i.type, is_list=True, mod_previous_value=mod_previous_value)

    # Update the global registry dictionary with the contents of dd
    _merge_source_repositories(Dconf_registry.global_registry_dict, repositories, policy_name,
                              gpo_info, pathfile)
    _merge_apt_vendors(Dconf_registry.global_registry_dict, vendors, policy_name,
                       gpo_info, pathfile)
    _merge_apt_transport(Dconf_registry.global_registry_dict, transport, policy_name)
    _merge_ca_entries(Dconf_registry.global_registry_dict, certificates, policy_name, gpo_info,
                      pathfile)
    if windows_cas:
        root, known = _record_location(WINDOWS_CA_TRANSPORT, policy_name, gpo_info, pathfile)
        stage_windows_cas(Dconf_registry.global_registry_dict,
                          root.rsplit('/', 1)[-1] if known else None, windows_cas)
    update_dict(Dconf_registry.global_registry_dict, dd)


def create_dconf_ini_file(filename, data, uid=None, nodomain=None, *, strict=False,
                          complete_machine=False):
    data = publish_windows_ca_snapshot(data, complete_machine=complete_machine and
                                       strict and uid is None and not nodomain)
    if strict:
        from .policy_publication import publish_policy
        snapshot = publish_policy(Path(filename), data, append=bool(nodomain))
        log('D209', {'path': filename})
        return snapshot
    with open(filename, 'a' if nodomain else 'w') as file:
        write_ini_sections(file, data)
    logdata = {'path': filename}
    log('D209', logdata)
    create_dconf_file_locks(filename, data)
    Dconf_registry.dconf_update(uid)


def _policy_lock_path(filename):
    directory = Path(filename).parent
    return directory / 'locks' / (directory.name.removesuffix(INI_EXTENSION) + POL_EXTENSION)


def _write_policy_locks(stream, data):
    for key in get_keys_dconf_locks(data):
        key = encode_dconf_path(key)
        if key:
            stream.write('/' + key.lstrip('/') + '\n')


def create_dconf_file_locks(filename_ini, data):
    """
    Creates a dconf lock file based on the provided filename and data.

    :param filename_ini: Path to the ini file (str)
    :param data: Dictionary containing configuration data
    """
    file_lock = _policy_lock_path(filename_ini)
    touch_file(file_lock)
    with file_lock.open('w') as file:
        _write_policy_locks(file, data)

def get_keys_dconf_locks(data):
    """
    Extracts keys from the provided data that start with "Locks/"
    and have a value of 1.

    :param data: Dictionary containing configuration data
    :return: List of lock keys (str) without the "Locks/" prefix
    """
    result = []
    # Flatten the nested dictionary into a single-level dictionary
    flatten_data = flatten_dictionary(data)

    # Iterate through all keys in the flattened dictionary
    for key in flatten_data:
        # Check if the key starts with "Locks/" and its value is 1
        if key.startswith('Locks/') and flatten_data[key] == DCONF_LOCK_ENABLED:
            # Remove the "Locks" prefix and append to the result
            result.append(key.removeprefix('Locks'))

    return result


def check_data(data, t_data, keyname=''):
    if t_data == REG_SZ and is_browser_json_value(keyname, data):
        return data
    if t_data == REG_MULTI_SZ:
        if isinstance(data, bytes):
            encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-16-le'
            data = data.decode(encoding)
        if isinstance(data, str):
            # Registry.pol is length-delimited. Existing producers also emit
            # empty data or one terminal NUL; keep these readable without
            # losing boundaries between the actual strings.
            if data and not data.endswith('\x00'):
                raise ValueError('REG_MULTI_SZ requires a terminator')
            text = data[:-2] if data.endswith('\x00\x00') else data[:-1]
            items = text.split('\x00') if text else []
        elif isinstance(data, (list, tuple)):
            items = list(data)
        else:
            raise ValueError('Invalid REG_MULTI_SZ data')
        if any(type(item) is not str or not item or '\x00' in item for item in items):
            raise ValueError('Invalid REG_MULTI_SZ item')
        # Mozilla's existing multiText policies carry JSON text, not a list
        # policy. Preserve their legacy reader contract while introducing real
        # ordered arrays for other branches (including SourceList).
        branch = keyname.replace('\\', '/').strip('/').casefold()
        if branch in ('software/policies/mozilla/firefox',
                      'software/policies/mozilla/thunderbird'):
            return clean_data(''.join(items))
        return _MultiString(items)
    if isinstance(data, bytes):
        return None
    elif t_data == REG_DWORD:
        return data
    return clean_data(data)

def convert_string_dconf(input_string):
    macros = {
        '#': '%sharp%',
        ';': '%semicolon%',
        '//': '%doubleslash%',
        '/': '%oneslash%'
    }
    output_string = input_string
    for key, value in macros.items():
        if key in output_string:
            output_string = output_string.replace(key, value)
        elif value in output_string:
            output_string = output_string.replace(value, key)

    return output_string


def encode_dconf_segment(segment):
    if not segment:
        return segment

    # GKeyFile treats brackets as locale/section syntax while compiling or
    # reading dconf text. Encode literal registry names independently of LANG.
    if '[' in segment or ']' in segment:
        return _DCONF_LITERAL_SEGMENT_PREFIX + segment.encode('utf-8').hex()

    if segment.startswith(_DCONF_NUMERIC_SEGMENT_PREFIX) or segment.startswith(_DCONF_ESCAPED_SEGMENT_PREFIX):
        return f'{_DCONF_ESCAPED_SEGMENT_PREFIX}{segment}'

    if segment[0].isdigit():
        return f'{_DCONF_NUMERIC_SEGMENT_PREFIX}{segment}'

    return segment


def decode_dconf_segment(segment):
    if not segment:
        return segment

    if segment.startswith(_DCONF_ESCAPED_SEGMENT_PREFIX):
        decoded = segment[len(_DCONF_ESCAPED_SEGMENT_PREFIX):]
        if decoded.startswith(_DCONF_NUMERIC_SEGMENT_PREFIX) or decoded.startswith(_DCONF_ESCAPED_SEGMENT_PREFIX):
            return decoded

    if segment.startswith(_DCONF_LITERAL_SEGMENT_PREFIX):
        encoded = segment[len(_DCONF_LITERAL_SEGMENT_PREFIX):]
        if re.fullmatch(r'(?:[0-9a-f]{2})+', encoded):
            try:
                decoded = bytes.fromhex(encoded).decode('utf-8')
            except UnicodeDecodeError:
                pass
            else:
                if '[' in decoded or ']' in decoded:
                    return decoded

    if segment.startswith(_DCONF_NUMERIC_SEGMENT_PREFIX):
        decoded = segment[len(_DCONF_NUMERIC_SEGMENT_PREFIX):]
        if decoded and decoded[0].isdigit():
            return decoded

    return segment


def encode_dconf_path(path):
    return '/'.join(encode_dconf_segment(part) if part else part for part in path.split('/'))


def decode_dconf_path(path):
    return '/'.join(decode_dconf_segment(part) if part else part for part in path.split('/'))


def remove_empty_values(input_list):
    return list(filter(None, input_list))

def flatten_dictionary(input_dict, result=None, current_key=''):
    if result is None:
        result = {}

    for key, value in input_dict.items():
        new_key = f"{current_key}/{key}" if current_key else key

        if isinstance(value, dict):
            flatten_dictionary(value, result, new_key)
        else:
            result[new_key] = value

    return result

def get_dconf_envprofile():
    dconf_envprofile = {'default': {'DCONF_PROFILE': 'default'},
                    'local': {'DCONF_PROFILE': 'local'},
                    'system': {'DCONF_PROFILE': 'system'}
                    }

    if Dconf_registry._envprofile:
        env = os.environ.copy()
        env.update(dconf_envprofile.get(Dconf_registry._envprofile, dconf_envprofile['system']))
        return env

    if not Dconf_registry._username:
        env = os.environ.copy()
        env.update(dconf_envprofile['system'])
        return env

    profile = '/run/dconf/user/{}'.format(get_uid_by_username(Dconf_registry._username))
    env = os.environ.copy()
    env['DCONF_PROFILE'] = profile
    return env


def convert_elements_to_list_dicts(elements):
    return list(map(lambda x: element_to_dict(x), elements))

def _dict_to_hashable(d):
    """
    Convert a dictionary to a hashable tuple, recursively handling lists.
    """
    def _value_to_hashable(v):
        if isinstance(v, dict):
            return _dict_to_hashable(v)
        elif isinstance(v, list):
            return tuple(_value_to_hashable(item) for item in v)
        elif isinstance(v, tuple):
            return tuple(_value_to_hashable(item) for item in v)
        elif isinstance(v, set):
            return tuple(sorted(_value_to_hashable(item) for item in v))
        else:
            # Primitives: str, int, float, bool, None
            return v

    # Sort items by key for consistent ordering
    sorted_items = sorted(d.items())
    return tuple((k, _value_to_hashable(v)) for k, v in sorted_items)

def remove_duplicate_dicts_in_list(list_dict):
    return convert_elements_to_list_dicts(list(OrderedDict((_dict_to_hashable(d), d) for d in list_dict).values()))

def add_preferences_to_global_registry_dict(username, is_machine):
    if is_machine:
        prefix = 'Software/BaseALT/Policies/Preferences/Machine'
    else:
        prefix = f'Software/BaseALT/Policies/Preferences/{username}'

    preferences_global = [('Shortcuts',remove_duplicate_dicts_in_list(Dconf_registry.shortcuts)),
                            ('Folders',remove_duplicate_dicts_in_list(Dconf_registry.folders)),
                            ('Files',remove_duplicate_dicts_in_list(Dconf_registry.files)),
                            ('Drives',remove_duplicate_dicts_in_list(Dconf_registry.drives)),
                            ('Scheduledtasks',remove_duplicate_dicts_in_list(Dconf_registry.scheduledtasks)),
                            ('Environmentvariables',remove_duplicate_dicts_in_list(Dconf_registry.environmentvariables)),
                            ('Inifiles',remove_duplicate_dicts_in_list(Dconf_registry.inifiles)),
                            ('Services',remove_duplicate_dicts_in_list(Dconf_registry.services)),
                            ('Printers',remove_duplicate_dicts_in_list(Dconf_registry.printers)),
                            ('Scripts',remove_duplicate_dicts_in_list(Dconf_registry.scripts)),
                            ('Networkshares',remove_duplicate_dicts_in_list(Dconf_registry.networkshares))]

    preferences_global_dict = dict()
    preferences_global_dict[prefix] = dict()

    for key, val in preferences_global:
        preferences_global_dict[prefix].update({key:clean_data(str(val))})

    update_dict(Dconf_registry.global_registry_dict, preferences_global_dict)

def gpo_cache_key(name, source=None):
    """Use stable, source-scoped identity; unknown legacy entries miss safely."""
    import uuid
    try:
        identifier = str(uuid.UUID(str(name).strip('{}')))
    except (ValueError, TypeError, AttributeError):
        return None
    source = source if source is not None else Dconf_registry.get_info('domain')
    return (str(source).casefold(), identifier) if source else None


def extract_display_name_version(data, username):
    # Keep the public helper name for compatibility with external callers.
    Dconf_registry._dict_gpo_name_version_cache = {}
    policy_force = data.get('Software/BaseALT/Policies/GPUpdate', {}).get('Force', False)
    if Dconf_registry._force or policy_force:
        logdata = {'username': username}
        log('W26', logdata)
        return {}
    result = {}
    tmp = {}
    if isinstance(data, dict):
        for key in data.keys():
            if key.startswith(Dconf_registry._GpoPriority+'/'):
                tmp[key] = data[key]
        for value in tmp.values():
            if isinstance(value, dict) and value.get('version', 'None') != 'None':
                identity = gpo_cache_key(value.get('name'), value.get('cache_source', ''))
                if identity:
                    candidate = {'version': str(value['version']), 'correct_path': value.get('correct_path')}
                    if identity in result and result[identity] != candidate:
                        result[identity] = {}  # Conflicting metadata must not select either snapshot.
                    elif identity not in result:
                        result[identity] = candidate
    Dconf_registry._dict_gpo_name_version_cache = result
    return result
