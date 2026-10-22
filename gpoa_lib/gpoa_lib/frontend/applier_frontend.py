#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2024 BaseALT Ltd.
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

from abc import ABC, abstractmethod


def check_experimental_enabled(storage):
    experimental_enable_flag = '/Software/BaseALT/Policies/GPUpdate/GlobalExperimental'
    flag = storage.get_key_value(experimental_enable_flag)

    result = False

    if flag and '1' == str(flag):
        result = True

    return result

def check_windows_mapping_enabled(storage):
    windows_mapping_enable_flag = '/Software/BaseALT/Policies/GPUpdate/WindowsPoliciesMapping'
    flag = storage.get_key_value(windows_mapping_enable_flag)

    result = True
    flag = str(flag)
    if flag and '0' == flag:
        result = False

    return result

def check_module_enabled(storage, module_name):
    gpupdate_module_enable_branch = '/Software/BaseALT/Policies/GPUpdate'
    gpupdate_module_flag = '{}/{}'.format(gpupdate_module_enable_branch, module_name)
    flag = storage.get_key_value(gpupdate_module_flag)

    result = None
    flag = str(flag)
    if flag and flag!='None':
        if '1' == flag:
            result = True
        else:
            result = False

    return result

def check_enabled(storage, module_name, is_experimental, *, execution_context=None):
    from ..execution_context import policy_context

    if policy_context(execution_context).is_explicit:
        return True
    module_enabled = check_module_enabled(storage, module_name)
    exp_enabled = check_experimental_enabled(storage)

    result = False

    if None == module_enabled:
        if is_experimental and exp_enabled:
            result = True
        if not is_experimental:
            result = True
    else:
        result = module_enabled

    return result

class applier_frontend(ABC):
    def __init__(self, regobj):
        pass

    @abstractmethod
    def apply(self, **kwargs):
        '''Apply policies for this module.

        Returns:
            ApplierResult or None: optionally return an ApplierResult
            with per-item status information for reporting.
        '''
        raise NotImplementedError


class DualContextApplier(applier_frontend):
    def apply(self, **kwargs):
        return self.admin_context_apply()

    def admin_context_apply(self):
        pass

    def user_context_apply(self):
        pass
