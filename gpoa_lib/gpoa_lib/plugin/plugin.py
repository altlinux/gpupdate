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

from abc import ABC, abstractmethod
from typing import final
from ..util.util import string_to_literal_eval
from ..util.logging import log
from .plugin_log import PluginLog
from ..storage.dconf_registry import Dconf_registry
from ..applier_result import ApplierResult, ItemStatus
from ..execution_context import policy_context
from ..plugin_status import PluginStatusResult, STATUS_ERROR, STATUS_NOT_IMPLEMENTED


def _serialize_result(result):
    if isinstance(result, ApplierResult):
        return result.to_dict(), 'ApplierResult'
    return result, None


def _deserialize_result(result, result_type):
    if result_type != 'ApplierResult':
        return result
    return ApplierResult(
        name=result['name'],
        status=result['status'],
        error=result.get('error'),
        metadata=result.get('metadata', {}),
        items=[ItemStatus(**item) for item in result.get('items', [])],
    )

class plugin(ABC):
    '''
    Abstract base class for all plugins (both built-in and external).

    Provides ``apply()``, ``apply_user()``, ``get_dict_registry()``,
    and structured logging via ``_init_plugin_log()`` / ``log()``.

    Parameters
    ----------
    dict_dconf_db : dict
        Policy data (usually from ``StorageAdapter.get_dict()`` or
        ``plugin_manager``).
    username : str, optional
        Target username for user-scoped plugins.
    fs_file_cache : object, optional
        File cache instance.
    registry_path : str, optional
        Custom registry subkey prefix for this plugin.
    '''
    def __init__(self, dict_dconf_db=None, username=None, fs_file_cache=None, registry_path=None,
                 *, execution_context=None):
        self._execution_context = policy_context(execution_context)
        self.dict_dconf_db = dict_dconf_db if dict_dconf_db is not None else {}
        self.file_cache = fs_file_cache
        self.username = username
        self._log = None
        self._registry_path = registry_path
        self.plugin_name = self.__class__.__name__
        # Keep the legacy False return while retaining this call's diagnostic
        # for ApplierPluginRunner, which requires a structured failure reason.
        self._apply_user_error = None

    @property
    def execution_context(self):
        return self._execution_context

    @final
    def status(self):
        """Observe compliance, independently of application.

        Whole-call deadlines and read-only construction are provided by
        ApplierPluginRunner.status(), not by calling an existing object.
        """
        try:
            result = self._status()
            if type(result) is not PluginStatusResult:
                raise TypeError('Expected PluginStatusResult')
            return PluginStatusResult.from_dict(result.to_dict())
        except (Exception, SystemExit) as exc:
            # Exception text can contain policy values or file contents.
            return PluginStatusResult(type(self).__name__, STATUS_ERROR,
                                      detail='Status checker failed ({})'.format(type(exc).__name__))

    def _status(self):
        """Optional compliance hook; old run-only plugins remain usable."""
        return PluginStatusResult(self.plugin_name, STATUS_NOT_IMPLEMENTED,
                                  detail='This plugin has no compliance checker')

    @final
    def apply(self, **kwargs):
        """Apply the plugin with current privileges"""
        return self.run(**kwargs)

    @final
    def apply_user(self, username, **kwargs):
        """Apply the plugin with user privileges"""
        from ..util.system import with_privileges
        self._apply_user_error = None

        def run_with_user():
            try:
                result = self.run(**kwargs)
                result, result_type = _serialize_result(result)
                return {
                    "success": True,
                    "result": result,
                    "result_type": result_type,
                }
            except Exception as exc:
                log('W46', {'plugin': self.plugin_name, 'username': username, 'exc': str(exc)})
                return {"success": False, "error": str(exc) or type(exc).__name__}

        try:
            execution_result = with_privileges(username, run_with_user)
            if execution_result and execution_result.get("success"):
                result = execution_result.get("result", True)
                return _deserialize_result(
                    result,
                    execution_result.get("result_type"),
                )
            else:
                self._apply_user_error = (execution_result.get('error') or 'unknown'
                                          if execution_result else 'empty result')
                log('W46', {'plugin': self.plugin_name, 'username': username,
                            'error': self._apply_user_error})
                return False
        except Exception as exc:
            self._apply_user_error = str(exc) or type(exc).__name__
            log('W46', {'plugin': self.plugin_name, 'username': username, 'exc': str(exc)})
            return False

    @final
    def get_dict_registry(self, prefix=''):
        """Get the dictionary from the registry"""
        return  string_to_literal_eval(self.dict_dconf_db.get(prefix,{}))

    def _init_plugin_log(self, message_dict=None, locale_dir=None, domain=None):
        """Initialize plugin-specific logger with message codes."""
        self._log = PluginLog(message_dict, locale_dir, domain, self.plugin_name)

    def log(self, message_code, data=None):
        """
        Log message using plugin-specific logger with message codes.

        Args:
            message_code (str): Message code in format 'W1', 'E2', etc.
            data (dict): Additional data for message formatting
        """
        if self._log:
            self._log(message_code, data)
        else:
            # Fallback to basic logging
            level_char = message_code[0] if message_code else 'E'
            log(level_char, {"plugin": self.__class__.__name__, "message": f"Message {message_code}", "data": data})

    @abstractmethod
    def run(self, **kwargs):
        pass
