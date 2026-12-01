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
#

"""Explicit administrative execution of built-ins and installed plugins.

Unlike plugin_manager this API uses the caller's data source, selects one
plugin, and does not consult domain Plugins/PluginsList switches. Installed
plugins are trusted executable code, not a security sandbox.
"""

import hashlib
import importlib.util
import inspect
import os
from pathlib import Path
import pwd
import stat
import sys
import threading

from .applier_result import ApplierResult, STATUS_APPLIED
from .plugin.plugin import plugin as PluginBase
from .result import Result
from .execution_context import ExecutionContext
from .plugin_registration import PluginRegistration
from .handler_catalog import BuiltinHandler, HandlerCatalog
from .storage.policy_source import (normalize_path as _path, within_branch as _within,
                                    read_policy_data, select_policy_data,
                                    select_handler_data, validate_db_path,
                                    validate_registry_profile)
from .util.logging import log


PLUGIN_DIR = Path('/usr/lib/gpoa/plugins')
DCONF_DB_DIR = Path('/etc/dconf/db')
_IMPORT_LOCK = threading.RLock()


class _CatalogResolver:
    """Class calls discover installed routes; instance calls use its snapshot.

    Keep both the legacy static consumer call and isolated per-runner catalogs,
    without global registration or treating a registry key as a fake `self`.
    """

    def __get__(self, instance, owner):
        def resolve(key_or_prefix):
            if instance is None:
                return owner()._catalog.resolve(key_or_prefix)
            return instance._catalog.resolve(key_or_prefix)
        return resolve


class ApplierPluginRunner:
    """Create and run a built-in or installed plugin using selected policies.

    ``data`` takes precedence over ``db_name``. A positive ``uid`` selects
    user execution; None means machine execution with current privileges.
    A user request for ``policy`` reads policy{uid}; other database names
    are literal, e.g. ``local`` remains local. No implicit source fallback.

    ``registry_profile=True`` instead selects the standard target profile.
    Values are captured per call, not at construction or for the runner's life.

    By default routes come from built-ins and static declarations in installed
    Python modules. Explicit registrations select an isolated plugin-only
    catalog; they do not change other runners or ordinary GPO execution.
    """

    def __init__(self, db_name=None, uid=None, data=None, force=False,
                 registrations=None, *, db_path=None, registry_profile=False):
        self.db_path = validate_db_path(db_path, db_name, data)
        self.registry_profile = validate_registry_profile(
            registry_profile, db_name, data, db_path)
        self.db_name = db_name
        self.uid = uid
        self._data = data
        self.force = force
        self._file_cache = None
        self._file_cache_username = None
        self._modules = {}
        self._execution_context = ExecutionContext('explicit')
        self._discovered = registrations is None
        self._catalog = (HandlerCatalog.discover(PLUGIN_DIR)
                         if self._discovered else HandlerCatalog(registrations))
        self._registrations = self._catalog.plugins

    resolve = _CatalogResolver()

    @property
    def execution_context(self):
        return self._execution_context

    def list_plugins(self):
        """List registered names, not a claim that their packages are installed."""
        return [entry.name for entry in self._registrations.values()]

    def list_handlers(self, *, detailed=False):
        """List catalog names; resolution is not proof of execution support."""
        if detailed:
            return self._catalog.describe()
        return [entry.name for entry in (
            *self._catalog.builtins.values(), *self._registrations.values())]

    def discovery_errors(self):
        """Explain installed modules excluded from automatic routing."""
        return [dict(error) for error in self._catalog.errors]

    def _context(self, entry):
        context = 'machine' if self.uid is None else 'user'
        if self.uid is not None and (type(self.uid) is not int or self.uid <= 0):
            raise ValueError('User context requires a positive integer UID')
        if context not in entry.contexts:
            raise ValueError('Plugin does not support ' + context + ' context')
        if context == 'machine':
            return context, None
        username = pwd.getpwuid(self.uid).pw_name
        real_uid, effective_uid = os.getuid(), os.geteuid()
        # The privilege-switch helper requires real root. Do not construct a
        # user plugin under an unsupported or unexpectedly elevated identity.
        if real_uid != effective_uid:
            raise PermissionError('User execution requires matching real and effective UIDs')
        if effective_uid not in (0, self.uid):
            raise PermissionError('Cannot execute a plugin as another user')
        return context, username

    def _load_module(self, entry):
        with _IMPORT_LOCK:
            return self._load_module_locked(entry)

    def _load_module_locked(self, entry):
        if entry.name in self._modules:
            return self._modules[entry.name]
        directory_info = PLUGIN_DIR.lstat()
        if (not stat.S_ISDIR(directory_info.st_mode) or directory_info.st_mode & 0o022 or
                directory_info.st_uid not in (0, os.geteuid())):
            raise ValueError('Plugin directory must be trusted: ' + str(PLUGIN_DIR))
        path = PLUGIN_DIR / (entry.module + '.py')
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or
                info.st_uid not in (0, os.geteuid())):
            raise ValueError('Plugin entrypoint must be a trusted regular file: ' + str(path))
        source = path.read_bytes()
        identity = hashlib.sha256(str(path.resolve()).encode() + b'\x00' + source).hexdigest()
        module_name = '_gpoa_plugin_api_' + identity
        if module_name in sys.modules:
            module = sys.modules[module_name]
            self._modules[entry.name] = module
            return module
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise ImportError('Cannot load plugin: ' + entry.name)
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        try:
            # Cache one module per path/content version, like normal imports.
            # Retain it even if the runner is discarded: objects returned by
            # create() may still need module globals for reflection/type hints.
            exec(compile(source, str(path), 'exec'), module.__dict__)
        except BaseException:
            sys.modules.pop(module_name, None)
            raise
        self._modules[entry.name] = module
        return module

    @staticmethod
    def _factory_arguments(factory, data, username, file_cache, branch, custom,
                           execution_context=None, requires_context=False):
        signature = inspect.signature(factory)
        args = (data, username, file_cache)
        kwargs = {}
        parameter = signature.parameters.get('registry_path')
        if (branch is not None and parameter is not None and
                parameter.kind == inspect.Parameter.POSITIONAL_ONLY):
            args += (branch,)
        elif branch is not None and (parameter is not None or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in signature.parameters.values())):
            kwargs['registry_path'] = branch
        elif custom:
            raise TypeError('Plugin factory does not support registry_path')
        context_parameter = signature.parameters.get('execution_context')
        context_keyword = (context_parameter is not None and context_parameter.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY))
        if context_keyword or (requires_context and any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in signature.parameters.values())):
            kwargs['execution_context'] = execution_context
        elif requires_context:
            raise TypeError('Plugin factory does not support the declared execution context')
        signature.bind(*args, **kwargs)
        return args, kwargs

    def _prepare(self, name, registry_path, keys):
        entry = (self._registrations.get(name.casefold())
                 if type(name) is str else None)
        if entry is None:
            raise ValueError('Unknown plugin: ' + name)
        context, username = self._context(entry)
        branches = (_path(registry_path),) if registry_path is not None else entry.branches
        selected = None
        if keys is not None:
            if not isinstance(keys, (list, tuple)) or not keys:
                raise ValueError('keys must be a nonempty list of exact registry keys')
            selected = tuple(_path(key) for key in keys)
            if len({key.casefold() for key in selected}) != len(selected):
                raise ValueError('Duplicate selected registry keys')
            if any(not any(_within(key, b) for b in branches) for key in selected):
                raise ValueError('Selected keys are outside the plugin registry branches')
        module = self._load_module(entry)
        factory = getattr(module, 'create_' + context + '_applier', None)
        if factory is None:
            factory = getattr(module, 'create_plugin', None)
        if not callable(factory):
            raise TypeError('No ' + context + ' factory for plugin: ' + entry.name)
        if len(branches) != 1 and registry_path is None:
            branch = None  # Multi-branch plugins retain their own default lookup.
        else:
            branch = branches[0]
        self._factory_arguments(factory, None, username, None, branch, registry_path is not None,
                                self.execution_context, entry.activation_contract == 'context')
        return entry, context, username, branches, selected, factory, branch

    def check(self, plugin_name, registry_path=None, keys=None):
        """Check routing and factory signature, without reading data or constructing.

        Imports only the selected trusted entrypoint. This is not a dry-run
        of plugin-specific validation and does not prove it will return an instance.
        """
        try:
            candidate = self._catalog.get(plugin_name)
            if isinstance(candidate, BuiltinHandler):
                context, _ = self._context(candidate)
                if registry_path is not None:
                    raise ValueError('Custom built-in paths are not supported')
                if not candidate.supported:
                    raise ValueError(
                        'Explicit input is not supported: ' + plugin_name)
                if keys is not None:
                    from .plugin_status import _selected_status_keys
                    selected = _selected_status_keys(keys)
                    if any(not any(_within(key, branch)
                                   for branch in candidate.branches)
                           for key in selected):
                        raise ValueError('Keys outside handler branches')
                return Result.ok_result({
                    'name': candidate.name, 'context': context,
                    'activation': self.execution_context.activation,
                    'activation_contract': 'context',
                    'branches': candidate.branches, 'keys': keys})
            entry, context, _, branches, selected, _, _ = self._prepare(
                plugin_name, registry_path, keys)
            return Result.ok_result({'name': entry.name, 'context': context,
                                     'activation': self.execution_context.activation,
                                     'activation_contract': entry.activation_contract,
                                     'branches': branches, 'keys': selected})
        except (Exception, SystemExit) as exc:
            return Result.fail(str(exc))

    def _read_data(self, branches=()):
        return read_policy_data(self._data, self.db_name, self.uid,
                                db_dir=DCONF_DB_DIR, db_path=self.db_path,
                                registry_profile=self.registry_profile, profile_branches=branches)

    @staticmethod
    def _select_data(data, branches, selected):
        return select_policy_data(data, branches, selected)

    def _get_file_cache(self, username):
        if self._file_cache is None or self._file_cache_username != username:
            from .storage.fs_file_cache import fs_file_cache
            self._file_cache = fs_file_cache('file_cache', username)
            self._file_cache_username = username
        return self._file_cache

    def status(self, plugin_name=None, registry_path=None, keys=None, *,
               timeout=5.0):
        """Return fresh, bounded compliance observations, never application.

        Only a declared read-only status factory is eligible. Do not route
        through check/create/run: they import cached application modules and
        may construct stateful appliers or file caches under the caller's UID.
        ``force`` does not affect observations; errors are compliance reports.
        """
        from .plugin_status import PluginStatusResult, STATUS_ERROR
        from .status_execution import execute_status

        if plugin_name is None:
            from .batch_status import execute_batch_status
            if registry_path is not None:
                return PluginStatusResult('batch', STATUS_ERROR,
                    detail='Batch status does not accept registry_path')
            return execute_batch_status(
                self._catalog, keys, data=self._data, db_name=self.db_name,
                uid=self.uid, timeout=timeout, plugin_dir=PLUGIN_DIR,
                db_dir=DCONF_DB_DIR, db_path=self.db_path,
                registry_profile=self.registry_profile)
        try:
            entry = self._catalog.get(plugin_name)
        except ValueError:
            return PluginStatusResult('unknown', STATUS_ERROR,
                                      detail='Unknown handler registration')
        builtin_name = None
        if isinstance(entry, BuiltinHandler):
            if registry_path is not None:
                return PluginStatusResult(entry.name, STATUS_ERROR,
                    detail='Custom built-in status paths are not supported')
            builtin_name = entry.name
            entry = PluginRegistration(
                entry.name, 'builtin_status', entry.branches, entry.contexts,
                status_factory=entry.status_factory)
        return execute_status(entry, data=self._data, db_name=self.db_name, uid=self.uid,
                              registry_path=registry_path, keys=keys, timeout=timeout,
                              plugin_dir=PLUGIN_DIR, db_dir=DCONF_DB_DIR,
                              builtin_name=builtin_name, db_path=self.db_path,
                              registry_profile=self.registry_profile)

    def create(self, plugin_name, registry_path=None, keys=None):
        """Create one handler with detached, filtered data; return Result."""
        try:
            candidate = self._catalog.get(plugin_name)
            if isinstance(candidate, BuiltinHandler):
                from .builtin_execution import (
                    BuiltinPlugin, prepare_builtin_data)
                _, username = self._context(candidate)
                if registry_path is not None:
                    raise ValueError('Custom built-in paths are not supported')
                data = select_handler_data(
                    self._read_data(candidate.branches), candidate.branches, keys,
                    selection_mode=candidate.selection_mode)
                data = prepare_builtin_data(candidate, data)
                cache = (self._get_file_cache(username)
                         if 'file_cache' in candidate.extra else None)
                return Result.ok_result(BuiltinPlugin(
                    candidate, data, username, cache, self.execution_context))
            entry, context, username, branches, selected, factory, branch = self._prepare(
                plugin_name, registry_path, keys)
            mode = entry.selection_mode if self._discovered else 'exact'
            data = select_handler_data(
                self._read_data(branches), branches, selected,
                selection_mode=mode, required_keys=entry.required_keys)
            cache = self._get_file_cache(username) if entry.file_cache else None
            args, kwargs = self._factory_arguments(
                factory, data, username, cache, branch, registry_path is not None,
                self.execution_context, entry.activation_contract == 'context')
            obj = factory(*args, **kwargs)
            if not isinstance(obj, PluginBase):
                raise TypeError('Factory must return a plugin instance for ' + context + ' context')
            if (entry.activation_contract == 'context' and
                    obj.execution_context is not self.execution_context):
                raise TypeError('Plugin factory did not forward execution_context before construction')
            if callable(getattr(obj, 'set_context', None)):
                obj.set_context(context == 'machine', username)
            return Result.ok_result(obj)
        except (Exception, SystemExit) as exc:
            return Result.fail(str(exc))

    def run(self, plugin_name=None, registry_path=None, keys=None, *, progress=None):
        """Return successful Result only for confirmed structured application.

        Negative structured results retain their full ApplierResult in data.
        No retries, automatic rollback, elevation, or domain policy activation.
        A synchronous progress callback observes this call only; its ordinary
        failures disable observation without changing application outcomes.
        """
        if progress is None:
            return self._run_application(plugin_name, registry_path, keys)
        from .progress import _ProgressEmitter
        observer = _ProgressEmitter(progress)
        observer.emit('operation_started')
        result = self._run_application(plugin_name, registry_path, keys, _progress=observer)
        observer.emit('operation_finished', result=result)
        return result

    def _run_application(self, plugin_name, registry_path, keys, *, _progress=None):
        if plugin_name is None:
            from .batch_execution import run_batch
            if registry_path is not None:
                from .batch_result import BatchApplyResult
                error = 'Batch execution does not accept registry_path'
                return Result(False, data=BatchApplyResult(
                    (), errors={'selection': error}), error=error)
            if _progress is None:
                return run_batch(self, keys)
            return run_batch(self, keys, _progress=_progress)
        started = None
        try:
            candidate = self._catalog.get(plugin_name)
            if (isinstance(candidate, BuiltinHandler) and
                    not candidate.supported):
                report = ApplierResult.not_implemented(candidate.name)
                report.error = ('Explicit input is not supported: ' +
                                candidate.name)
                return Result(False, data=report, error=report.error)
            if _progress is not None:
                started = candidate.name
                _progress.handler_started(started)
            created = self.create(plugin_name, registry_path, keys)
            if not created:
                raise RuntimeError(created.error)
            obj = created.data
            if hasattr(obj, 'force'):
                obj.force = self.force
            if self.uid is not None and os.geteuid() != self.uid:
                result = obj.apply_user(pwd.getpwuid(self.uid).pw_name)
                if result is False and getattr(obj, '_apply_user_error', None):
                    raise RuntimeError(obj._apply_user_error)
            else:
                result = obj.apply()
            if not isinstance(result, ApplierResult):
                raise TypeError('Plugin must return ApplierResult, got ' + type(result).__name__)
            ok = (result.status == STATUS_APPLIED and not result.error and
                  all(item.result == 'success' for item in result.items))
            error = None if ok else (result.error or next(
                (item.detail for item in result.items if item.result != 'success' and item.detail),
                'Plugin did not confirm complete application: ' + str(result.status)))
            log('I39', {'name': result.name, 'status': result.status,
                        'succeeded': result.applied_count, 'failed': result.failed_count,
                        'skipped': result.skipped_count, 'error': error})
            outcome = Result(ok, data=result, error=error)
        except (Exception, SystemExit) as exc:
            error = str(exc) or type(exc).__name__
            outcome = Result(False, data=ApplierResult.failed(plugin_name, error), error=error)
        if started is not None:
            _progress.handler_finished(started, outcome)
        return outcome
