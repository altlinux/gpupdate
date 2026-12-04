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


from functools import partial

from ..util.logging import log
from ..util.secure_paths import is_secure_permissions_enabled
from ..util.secure_paths_config import CONFIG_PATH, load_secure_path_policy, is_control_path
from ..util.windows_vars import expand_windows_var
from .applier_frontend import applier_frontend, DualContextApplier, check_enabled
from .appliers.ini_file import Ini_file
from ..storage.gpp_state import GppStateManager, get_element_type_name, cleanup_inifile
from ..applier_result import ApplierResult, ItemStatus, STATUS_APPLIED, STATUS_PARTIAL, RESULT_SUCCESS, RESULT_FAILED, RESULT_SKIPPED

_REGISTRY_PATH_INI_ALLOW_EMPTY_SECTIONS = '/Software/BaseALT/Policies/GPUpdate/IniFilesAllowEmptySections'
_REGISTRY_PATH_INI_ALLOW_UNQUOTED_COMMAS = '/Software/BaseALT/Policies/GPUpdate/IniFilesAllowUnquotedCommas'
_REGISTRY_PATH_INI_ALLOW_SPECIAL_CHARS = '/Software/BaseALT/Policies/GPUpdate/IniFilesAllowSpecialChars'
_REGISTRY_PATH_INI_WRITE_EMPTY_VALUES = '/Software/BaseALT/Policies/GPUpdate/IniFilesWriteEmptyValues'

def _is_empty_sections_allowed(storage):
    flag = storage.get_key_value(_REGISTRY_PATH_INI_ALLOW_EMPTY_SECTIONS)
    return str(flag) == '1'

def _is_unquoted_commas_allowed(storage):
    flag = storage.get_key_value(_REGISTRY_PATH_INI_ALLOW_UNQUOTED_COMMAS)
    return str(flag) == '1'

def _is_special_chars_allowed(storage):
    flag = storage.get_key_value(_REGISTRY_PATH_INI_ALLOW_SPECIAL_CHARS)
    return str(flag) == '1'

def _is_write_empty_values_enabled(storage):
    flag = storage.get_key_value(_REGISTRY_PATH_INI_WRITE_EMPTY_VALUES)
    return str(flag) == '1'

_PREVIOUS_PREFIX = 'Previous'

def _get_previous_flag(storage, registry_path):
    previous_path = '/' + _PREVIOUS_PREFIX + '/' + registry_path.lstrip('/')
    return storage.get_key_value(previous_path)

def _formatting_flags_changed(storage, allow_unquoted, allow_special, write_empty_values=False):
    prev_unquoted = _get_previous_flag(storage, _REGISTRY_PATH_INI_ALLOW_UNQUOTED_COMMAS)
    prev_special = _get_previous_flag(storage, _REGISTRY_PATH_INI_ALLOW_SPECIAL_CHARS)
    prev_write_empty = _get_previous_flag(storage, _REGISTRY_PATH_INI_WRITE_EMPTY_VALUES)
    prev_unquoted_val = str(prev_unquoted) == '1'
    prev_special_val = str(prev_special) == '1'
    prev_write_empty_val = str(prev_write_empty) == '1'
    return (prev_unquoted_val != allow_unquoted or
            prev_special_val != allow_special or
            prev_write_empty_val != write_empty_values)


class ini_applier(applier_frontend):
    secure_config_family = 'Inifiles'
    __module_name = 'InifilesApplier'
    __module_experimental = False
    __module_enabled = True

    def __init__(self, storage, *, secure_path_policy=None):
        self.storage = storage
        self.inifiles_info = self.storage.get_ini()
        self.__module_enabled = check_enabled(self.storage, self.__module_name, self.__module_experimental)
        self.state_manager = GppStateManager()
        self.secure_permissions = is_secure_permissions_enabled(storage)
        self.secure_path_policy = (load_secure_path_policy() if secure_path_policy is None
                                   else secure_path_policy)
        self.prepared_config_items = {}
        self.secure_config_prepared = False
        self.secure_config_path = CONFIG_PATH

    @property
    def enabled(self):
        return self.__module_enabled

    def _cleanup_ini(self, entry, username=None, **options):
        path = expand_windows_var(entry.get('path', ''), username).replace('\\', '/')
        if is_control_path(path, self.secure_config_path):
            if not self.secure_config_prepared:
                raise ValueError('Secure-path configuration requires computer preflight')
            return
        return cleanup_inifile(entry, username, secure_path_policy=self.secure_path_policy,
                               secure_permissions=self.secure_permissions, **options)

    def run(self):
        items = []
        allow_empty = _is_empty_sections_allowed(self.storage)
        allow_unquoted = _is_unquoted_commas_allowed(self.storage)
        allow_special = _is_special_chars_allowed(self.storage)
        write_empty_values = _is_write_empty_values_enabled(self.storage)
        formatting_changed = _formatting_flags_changed(
            self.storage, allow_unquoted, allow_special, write_empty_values
        )
        # Withdrawal and active writes must use the same formatting policy.
        current_elements = [dict(ini) for ini in self.inifiles_info if not ini.disabled]
        self.state_manager.cleanup_removed('Inifiles', current_elements, partial(
            self._cleanup_ini, allow_unquoted_commas=allow_unquoted,
            allow_special_chars=allow_special, write_empty_values=write_empty_values),
            allow_bypass_errors=False)
        for inifile in self.inifiles_info:
            if inifile.disabled:
                continue
            if id(inifile) in self.prepared_config_items:
                items.append(self.prepared_config_items[id(inifile)])
                continue
            element_type = get_element_type_name(inifile)
            ini_dict = dict(inifile)
            apply_once = getattr(inifile, 'apply_once', False)
            bypass_errors = getattr(inifile, 'bypass_errors', False)
            uid = getattr(inifile, 'uid', 'unknown')
            if apply_once:
                if self.state_manager.should_skip(ini_dict, element_type, inifile):
                    logdata = {'uid': uid}
                    log('D240', logdata)
                    items.append(ItemStatus(key=uid, action='skip', result=RESULT_SKIPPED))
                    continue
            try:
                ini_file_obj = Ini_file(
                    inifile,
                    allow_empty_sections=allow_empty,
                    allow_unquoted_commas=allow_unquoted,
                    allow_special_chars=allow_special,
                    skip_if_matches=not apply_once and not formatting_changed,
                    secure_permissions=self.secure_permissions,
                    write_empty_values=write_empty_values,
                    secure_path_policy=self.secure_path_policy,
                )
                if apply_once and ini_file_obj and ini_file_obj.modified:
                    self.state_manager.mark_applied(ini_dict, element_type, element_obj=inifile)
                if ini_file_obj and ini_file_obj.modified:
                    items.append(ItemStatus(key=uid, action='set', result=RESULT_SUCCESS))
                else:
                    items.append(ItemStatus(key=uid, action='skip', result=RESULT_SKIPPED))
            except Exception as exc:
                if not bypass_errors:
                    raise
                logdata = {'uid': uid, 'exc': str(exc)}
                log('W47', logdata)
                items.append(ItemStatus(key=uid, action='set', result=RESULT_FAILED, detail=str(exc)))
        return items

    def apply(self):
        if self.__module_enabled:
            log('I34')
            items = self.run()
            failed = sum(1 for i in items if i.result == RESULT_FAILED)
            status = STATUS_PARTIAL if failed else STATUS_APPLIED
            return ApplierResult(name='ini', status=status, items=items)
        else:
            log('D172')
            return ApplierResult.skipped('ini')


class ini_applier_user(DualContextApplier):
    secure_config_family = 'Inifiles'
    __module_name = 'InifilesApplierUser'
    __module_experimental = False
    __module_enabled = True

    def __init__(self, storage, username, *, secure_path_policy=None):
        self.username = username
        self.storage = storage
        self.inifiles_info = self.storage.get_ini(self.username)
        self.__module_enabled = check_enabled(
              self.storage
            , self.__module_name
            , self.__module_experimental
        )
        self.state_manager = GppStateManager(username)
        self.secure_permissions = is_secure_permissions_enabled(storage)
        self.secure_path_policy = (load_secure_path_policy() if secure_path_policy is None
                                   else secure_path_policy)
        self.prepared_config_items = {}
        self.secure_config_prepared = False
        self.secure_config_path = CONFIG_PATH

    @property
    def enabled(self):
        return self.__module_enabled

    _cleanup_ini = ini_applier._cleanup_ini

    def run(self):
        items = []
        allow_empty = _is_empty_sections_allowed(self.storage)
        allow_unquoted = _is_unquoted_commas_allowed(self.storage)
        allow_special = _is_special_chars_allowed(self.storage)
        write_empty_values = _is_write_empty_values_enabled(self.storage)
        formatting_changed = _formatting_flags_changed(
            self.storage, allow_unquoted, allow_special, write_empty_values
        )
        current_elements = [dict(ini) for ini in self.inifiles_info if not ini.disabled]
        self.state_manager.cleanup_removed('Inifiles', current_elements, partial(
            self._cleanup_ini, allow_unquoted_commas=allow_unquoted,
            allow_special_chars=allow_special, write_empty_values=write_empty_values),
            allow_bypass_errors=False)
        for inifile in self.inifiles_info:
            if inifile.disabled:
                continue
            if id(inifile) in self.prepared_config_items:
                items.append(self.prepared_config_items[id(inifile)])
                continue
            element_type = get_element_type_name(inifile)
            ini_dict = dict(inifile)
            apply_once = getattr(inifile, 'apply_once', False)
            bypass_errors = getattr(inifile, 'bypass_errors', False)
            uid = getattr(inifile, 'uid', 'unknown')
            if apply_once:
                if self.state_manager.should_skip(ini_dict, element_type, inifile):
                    logdata = {'uid': uid}
                    log('D240', logdata)
                    items.append(ItemStatus(key=uid, action='skip', result=RESULT_SKIPPED))
                    continue
            try:
                ini_file_obj = Ini_file(
                    inifile,
                    self.username,
                    allow_empty_sections=allow_empty,
                    allow_unquoted_commas=allow_unquoted,
                    allow_special_chars=allow_special,
                    skip_if_matches=not apply_once and not formatting_changed,
                    secure_permissions=self.secure_permissions,
                    write_empty_values=write_empty_values,
                    secure_path_policy=self.secure_path_policy,
                )
                if apply_once and ini_file_obj and ini_file_obj.modified:
                    self.state_manager.mark_applied(ini_dict, element_type, element_obj=inifile)
                if ini_file_obj and ini_file_obj.modified:
                    items.append(ItemStatus(key=uid, action='set', result=RESULT_SUCCESS))
                else:
                    items.append(ItemStatus(key=uid, action='skip', result=RESULT_SKIPPED))
            except Exception as exc:
                if not bypass_errors:
                    raise
                logdata = {'uid': uid, 'exc': str(exc)}
                log('W47', logdata)
                items.append(ItemStatus(key=uid, action='set', result=RESULT_FAILED, detail=str(exc)))
        return items

    def admin_context_apply(self):
        pass

    def user_context_apply(self):
        if self.__module_enabled:
            log('D173')
            items = self.run()
            failed = sum(1 for i in items if i.result == RESULT_FAILED)
            status = STATUS_PARTIAL if failed else STATUS_APPLIED
            return ApplierResult(name='ini_user', status=status, items=items)
        else:
            log('D174')
            return ApplierResult.skipped('ini_user')
