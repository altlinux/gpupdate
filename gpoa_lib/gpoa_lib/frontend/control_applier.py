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

from ..util.logging import log

from .applier_frontend import applier_frontend, check_enabled
from .appliers.control import (
    control, control_subst, decode_control_state, ControlUnavailableError, control_diagnostic,
)
from ..applier_result import (
    ApplierResult, ItemStatus, STATUS_APPLIED, STATUS_PARTIAL, STATUS_FAILED,
    RESULT_SUCCESS, RESULT_FAILED, RESULT_SKIPPED,
)


class control_applier(applier_frontend):
    __module_name = 'ControlApplier'
    __module_experimental = False
    __module_enabled = True
    _registry_branch = 'Software/BaseALT/Policies/Control'

    def __init__(self, storage, *, execution_context=None):
        self.storage = storage
        self.control_settings = self.storage.filter_hklm_entries(self._registry_branch)
        self.controls = []
        self.__module_enabled = check_enabled(
              self.storage
            , self.__module_name
            , self.__module_experimental
            , execution_context=execution_context
        )

    def run(self):
        items = []
        lifecycle = vars(self.storage).get('managed_lifecycle')
        for setting in self.control_settings:
            valuename = setting.hive_key.rpartition('/')[2]
            resource = 'control:' + control_subst(valuename).casefold()
            if lifecycle is not None and resource in lifecycle.unavailable_controls:
                items.append(self._unavailable_control(valuename, resource, lifecycle))
                continue
            literal, value = decode_control_state(setting.data)
            try:
                try:
                    requested = value if literal else int(value)
                except ValueError:
                    requested = value
                options = {'private_diagnostics': True} if lifecycle is not None else {}
                self.controls.append(control(valuename, requested, **options))
                logdata = {'control': valuename, 'value': setting.data}
                if lifecycle is not None:
                    logdata = {'control': valuename}
                log('I3', logdata)
            except ControlUnavailableError as exc:
                if lifecycle is None:
                    items.append(ItemStatus(key=valuename, action='set', result=RESULT_FAILED, detail=str(exc)))
                else:
                    lifecycle.unavailable_controls.add(resource)
                    items.append(self._unavailable_control(valuename, resource, lifecycle))
            except Exception as exc:
                logdata = {'control': valuename, 'exc': exc}
                detail = str(exc)
                if lifecycle is not None:
                    detail = control_diagnostic(control_subst(valuename), 'list', exc)
                    logdata = {'reason': detail}
                log('E39', logdata)
                items.append(ItemStatus(key=valuename, action='set', result=RESULT_FAILED, detail=detail))
        for cont in self.controls:
            success = cont.set_control_status()
            name = cont.get_control_name()
            if success:
                items.append(ItemStatus(key=name, action='set', result=RESULT_SUCCESS))
                resource = 'control:' + control_subst(name).casefold()
                record = None if lifecycle is None else lifecycle.restorations.get(resource)
                if record is not None:
                    try:
                        from .original_state import read_control
                        restored = read_control(name).equal(lifecycle.store.value(record))
                    except Exception:
                        restored = False
                    items.append(ItemStatus(resource, 'restore', RESULT_SUCCESS if restored else RESULT_FAILED,
                                            '' if restored else 'Control restoration was not confirmed'))
            else:
                items.append(ItemStatus(key=name, action='set', result=RESULT_FAILED,
                                        detail=cont.error or 'Unable to set control ' + name))
        return items

    @staticmethod
    def _unavailable_control(name, resource, lifecycle):
        if resource in lifecycle.restorations:
            return ItemStatus(resource, 'restore', RESULT_FAILED,
                              'Control {} is not installed; saved original retained for retry'.format(name))
        return ItemStatus(name, 'skip', RESULT_SKIPPED,
                          'Control {} is not installed; application remains pending'.format(name))

    def apply(self):
        if self.__module_enabled:
            log('I17')
            log('D67')
            items = self.run()
            if items and all(item.result == RESULT_SKIPPED for item in items):
                result = ApplierResult.skipped('control', 'No installed Control facilities to apply')
                result.items = items
                return result
            failed = sum(1 for i in items if i.result == RESULT_FAILED)
            status = STATUS_FAILED if failed and failed == len(items) else (
                STATUS_PARTIAL if failed else STATUS_APPLIED)
            return ApplierResult(name='control', status=status, items=items)
        else:
            log('E40')
            return ApplierResult.skipped('control', 'ControlApplier is disabled by policy')
