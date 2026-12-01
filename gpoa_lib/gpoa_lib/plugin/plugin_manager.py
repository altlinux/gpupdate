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

import importlib.util
import inspect
import os
from pathlib import Path
import re
import stat

from ..util.logging import log
from ..util.util import string_to_literal_eval
from ..applier_result import ApplierResult
from ..plugin_phase import EXECUTION_PHASES, declared_execution_phase
from ..plugin_inspection import inspect_plugin
from ..plugin_discovery import trusted_file

from .plugin import plugin
from ..storage import registry_factory
from ..storage.branch_filter import without_branch_metadata
from ..storage.windows_ca_policy import without_windows_ca_snapshot
from ..storage.fs_file_cache import fs_file_cache
from ..util.util import get_uid_by_username


class plugin_manager:
    def __init__(self, is_machine, username, *, registry_view=None,
                 phase='after_appliers', plugin_dirs=None, plugins_disabled=False):
        if phase not in EXECUTION_PHASES:
            raise ValueError('Invalid plugin execution phase')
        self.phase = phase
        self.plugin_dirs = (tuple(map(Path, plugin_dirs)) if plugin_dirs is not None
                            else (Path('/usr/lib/gpoa/plugins'),))
        self.plugins_disabled = plugins_disabled
        self.is_machine = is_machine
        self.username = username
        self.file_cache = (fs_file_cache('file_cache', self.username)
                           if phase == 'after_appliers' else None)
        self.list_plugins = []
        self.results = []
        self._ran = False
        self._early_outcomes = {}
        self._machine_prerequisites = {}
        self._modules = {}
        self._registry_view = registry_view
        self.dict_dconf_db = self.get_dict_dconf_db()
        self.filling_settings()
        self.plugins = self.load_plugins()
        log('D3')

    @property
    def packages_ready(self):
        def ready(result):
            return (result.status == 'applied' and not result.error and
                    not result.failed_count and not result.skipped_count and
                    result.metadata.get('packages_ready',
                                        result.metadata.get('configuration_ready', True)) is True)

        def allows_packages(result):
            if result.status == 'skipped':
                return (not result.failed_count and
                        (not result.error or result.error == result.metadata.get('skip_reason')) and
                        result.metadata.get('packages_ready', True) is True)
            return (ready(result) or
                    (result.status == 'applied' and not result.error and not result.failed_count and
                     not result.skipped_count and result.metadata.get('configuration_absent') is True and
                     result.metadata.get('configuration_ready') is False and
                     'packages_ready' not in result.metadata) or
                    (result.status == 'partial' and not result.error and not result.failed_count and
                     result.skipped_count > 0 and 'packages_ready' not in result.metadata and
                     result.metadata.get('optional_policy_skips') is True))

        return (self._ran and not self._requirements_invalid and
                all(name in self._early_outcomes and ready(self._early_outcomes[name])
                    for name in self.required_before_packages) and
                all(allows_packages(result) for result in self.results))

    def get_dict_dconf_db(self):
        if self._registry_view is not None:
            return self._registry_view.get_policy_data(self._registry_view.uid)
        dconf_storage = registry_factory()
        options = {'strict': True} if self.phase == 'before_packages' else {}
        if self.username and not self.is_machine:
            uid = get_uid_by_username(self.username)
            if self.phase == 'before_packages' and (uid is None or uid <= 0):
                raise ValueError('Early user plugins require a validated non-root UID')
            dict_dconf_db = dconf_storage.get_dictionary_from_dconf_file_db(uid, **options)
        else:
            dict_dconf_db = dconf_storage.get_dictionary_from_dconf_file_db(**options)
        # Legacy retrieval cannot establish a complete Machine CA snapshot.
        return without_windows_ca_snapshot(without_branch_metadata(dict_dconf_db))

    def filling_settings(self):
        """Filling in settings"""
        dict_gpupdate_key = string_to_literal_eval(
            self.dict_dconf_db.get('Software/BaseALT/Policies/GPUpdate',{}))
        self.plugins_enable = string_to_literal_eval(dict_gpupdate_key.get('Plugins'))
        self.plugins_list = string_to_literal_eval(dict_gpupdate_key.get('PluginsList'))
        required = string_to_literal_eval(dict_gpupdate_key.get('RequiredPluginsBeforePackages', []))
        self._requirements_invalid = (
            type(required) is not list or len(required) > 256 or
            any(type(name) is not str or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name)
                for name in required))
        self.required_before_packages = () if self._requirements_invalid else tuple(sorted(set(required)))

    def check_enabled_plugin(self, plugin_name):
        """Check if the plugin is enabled"""
        if not self.plugins_enable:
            return False
        if getattr(self, 'plugins_disabled', False):
            return False

        if isinstance(self.plugins_list, list):
            return plugin_name in self.plugins_list
        # if the list is missing or not a list, consider the plugin enabled
        return True

    def run(self):
        """Run the plugins with appropriate privileges"""
        if getattr(self, 'phase', 'after_appliers') == 'before_packages' and self._ran:
            return
        self._ran = True
        if not hasattr(self, '_early_outcomes'):
            self._early_outcomes = {}
        for plugin_obj in self.plugins:
            try:
                result = self._run_plugin(plugin_obj)
                if (getattr(self, 'phase', 'after_appliers') == 'before_packages'
                        and not isinstance(result, ApplierResult)):
                    result = ApplierResult.failed(
                        plugin_obj.plugin_name, 'Early plugin must return ApplierResult')
            except Exception as exc:
                name = getattr(plugin_obj, 'plugin_name', type(plugin_obj).__name__)
                result = ApplierResult.failed(name, str(exc))
                log('W46', {'plugin_name': name, 'username': self.username, 'error': str(exc)})
            if isinstance(result, ApplierResult):
                self.results.append(result)
                self._early_outcomes[getattr(self, '_modules', {}).get(id(plugin_obj), result.name)] = result
                log('I39', {'name': result.name, 'status': result.status,
                            'succeeded': result.applied_count, 'failed': result.failed_count,
                            'skipped': result.skipped_count})
        if getattr(self, 'phase', 'after_appliers') == 'before_packages':
            for name, (path, description) in self._machine_prerequisites.items():
                result = self._observe_machine_prerequisite(name, path, description)
                self.results.append(result)
                self._early_outcomes[name] = result
            if self._requirements_invalid:
                self.results.append(ApplierResult.failed(
                    'plugin_prerequisites', 'Invalid RequiredPluginsBeforePackages'))
            for name in self.required_before_packages:
                if name not in self._early_outcomes:
                    self.results.append(ApplierResult.failed(
                        name, 'Required early plugin is missing, disabled or unavailable'))
                elif self._early_outcomes[name].status != 'applied':
                    self.results.append(ApplierResult.failed(
                        name, 'Required early plugin did not confirm readiness'))
        if self.results:
            total = len(self.results)
            applied = sum(1 for r in self.results if r.status == 'applied')
            partial = sum(1 for r in self.results if r.status == 'partial')
            failed = sum(1 for r in self.results if r.status == 'failed')
            skipped = sum(1 for r in self.results if r.status == 'skipped')
            log('I40', {'total': total, 'succeeded': applied, 'partial': partial, 'failed': failed, 'skipped': skipped})

    def _observe_machine_prerequisite(self, name, path, description):
        """Observe Machine readiness, never construct a Machine apply factory.

        Compliance alone is not a prerequisite receipt. The checker must
        explicitly confirm configuration readiness or legacy package readiness.
        Packages still refreshes indexes before installation. This status does
        not show whether APT revalidated a cached index under its current key.
        No privilege elevation or User-source fallback is permitted here.
        """
        result = ApplierResult.failed(name, 'Machine prerequisite did not confirm Packages readiness')
        result.metadata.update(readiness_context='machine', read_only=True, packages_ready=False)
        try:
            from ..status_execution import execute_status
            from ..storage.policy_source import select_policy_data

            if self._registry_view is not None and vars(self._registry_view).get('_contextual') is True:
                _, complete = self._registry_view.machine_policy_context()
                if not complete:
                    return result
                self._registry_view.validate_machine_snapshot()
            machine = (self._registry_view.get_policy_data() if self._registry_view is not None else
                       without_windows_ca_snapshot(
                           registry_factory().get_dictionary_from_dconf_file_db(strict=True)))
            flags = string_to_literal_eval(machine.get('Software/BaseALT/Policies/GPUpdate', {}))
            enabled = string_to_literal_eval(flags.get('Plugins'))
            selected = string_to_literal_eval(flags.get('PluginsList'))
            names = description.entities.get('machine', ())
            if (self.plugins_disabled or not enabled or not names or
                    path is None and not isinstance(selected, list) or
                    isinstance(selected, list) and any(entity not in selected for entity in names)):
                return result
            entry = description.registration
            options = ({'builtin_name': entry.name} if path is None else
                       {'plugin_dir': path.parent})
            report = execute_status(entry, data=select_policy_data(machine, entry.branches, None),
                                     **options)
            result.metadata['readiness_status'] = report.status
            field = ('packages_ready' if 'packages_ready' in report.metadata else
                     'configuration_ready')
            if report.status == 'compliant' and report.metadata.get(field) is True:
                result = ApplierResult.applied(name)
                result.metadata.update(readiness_context='machine', read_only=True,
                                       readiness_status=report.status)
                result.metadata[field] = True
            else:
                detail = report.metadata.get('policy_diagnostic')
                if isinstance(detail, str):
                    result.metadata['policy_diagnostic'] = detail
        except Exception:
            pass  # Do not leak policy values, private paths or backend diagnostics.
        return result

    def _run_plugin(self, plugin_obj):
        if not self.is_valid_api_object(plugin_obj):
            log('W44', {'plugin_name': getattr(plugin_obj, 'plugin_name', 'unknown')})
            return None
        if hasattr(plugin_obj, 'set_context'):
            plugin_obj.set_context(self.is_machine, self.username)
        if not self.check_enabled_plugin(plugin_obj.plugin_name):
            log('D236', {'plugin_name': plugin_obj.plugin_name})
            return None
        log('D4', {'plugin_name': plugin_obj.plugin_name})
        if not self.is_machine and self.username:
            if os.getuid() != 0 and get_uid_by_username(self.username) == os.getuid():
                result = plugin_obj.apply()
            else:
                result = plugin_obj.apply_user(self.username)
            if result is False:
                log('W46', {'plugin_name': plugin_obj.plugin_name, 'username': self.username})
                return ApplierResult.failed(plugin_obj.plugin_name, 'User plugin execution failed')
            return result
        return plugin_obj.apply()

    def load_plugins(self):
        """Load plugins from multiple directories"""
        plugins = []

        if (getattr(self, 'phase', 'after_appliers') == 'before_packages' and
                (self.plugins_disabled or not self.plugins_enable)):
            return plugins
        plugin_dirs = getattr(self, 'plugin_dirs', (Path('/usr/lib/gpoa/plugins'),))

        for plugin_dir in plugin_dirs:
            if plugin_dir.exists() and plugin_dir.is_dir():
                plugins.extend(self._load_plugins_from_directory(plugin_dir))

        if getattr(self, 'phase', 'after_appliers') == 'before_packages':
            self._load_packaged_certificates(plugins)

        # External replacements take precedence over the packaged implementation.
        # Import by package name: built-in plugins use relative imports.
        if (getattr(self, 'phase', 'after_appliers') == 'after_appliers'
                and self.is_machine and 'dm_applier' not in self.list_plugins
                and not any(getattr(obj, 'plugin_name', None) == 'DMApplier'
                            for obj in plugins)):
            try:
                module = importlib.import_module('gpoa_lib.frontend_plugins.dm_applier')
                plugin_obj = self._instantiate_plugin(module, 'dm_applier', Path(module.__file__))
                if plugin_obj or (self._loading_early and plugin_obj is not None):
                    plugins.append(plugin_obj)
            except Exception as exc:
                log('W45', {'plugin_file': 'dm_applier', 'error': str(exc)})

        return plugins

    def _load_packaged_certificates(self, plugins):
        # Packaging code with the SDK must not turn Plugins=1 into CA consent.
        if (not self.check_enabled_plugin('CertificatesApplier') or
                self.is_machine and (not isinstance(self.plugins_list, list) or
                                     'CertificatesApplier' not in self.plugins_list)):
            return
        from ..handler_catalog import builtin_handlers
        from ..plugin_inspection import PluginDescription
        from ..plugin_registration import PluginRegistration
        spec = builtin_handlers()['certificates']
        module_name = spec.module.rsplit('.', 1)[1]
        if not self.is_machine:
            if module_name in self.required_before_packages:
                entry = PluginRegistration(spec.name, 'builtin_status', spec.branches,
                                           spec.contexts, status_factory=spec.status_factory)
                description = PluginDescription(entry, {'status': spec.status_factory},
                                                 {'machine': [spec.entity]})
                self._machine_prerequisites[module_name] = (None, description)
            return
        try:
            module = importlib.import_module('gpoa_lib.' + spec.module)
            obj = self._instantiate_plugin(module, module_name, Path(module.__file__))
            if obj is None:
                raise ValueError('Packaged Certificates factory returned no instance')
            managed = None if self._registry_view is None else vars(self._registry_view).get('_managed_data')
            if managed is not None:
                from ..storage.managed_scope import assignment_context
                _, obj.allow_removals = assignment_context(managed)
            plugins.append(obj)
        except Exception as exc:
            self.results.append(ApplierResult.failed(
                spec.entity, 'Packaged Certificates could not be loaded: ' + type(exc).__name__))

    def _load_plugins_from_directory(self, directory):
        """Load plugins from a specific directory"""
        plugins = []

        for file_path in directory.glob("*.py"):
            if file_path.name == "__init__.py":
                continue

            try:
                self._loading_early = False
                plugin_obj = self._load_plugin_from_file(file_path)
                if plugin_obj is not None:
                    plugins.append(plugin_obj)
            except Exception as exc:
                if (getattr(self, 'phase', 'after_appliers') == 'before_packages'
                        and self._loading_early):
                    self.results.append(ApplierResult.failed(
                        file_path.stem, 'Early plugin could not be loaded: ' + type(exc).__name__))
                log('W45', {'plugin_file': file_path.name, 'error': str(exc)})

        return plugins

    def _load_plugin_from_file(self, file_path):
        """Load a single plugin from a Python file"""
        module_name = file_path.stem
        if module_name == 'certificates_applier':
            return None  # The packaged writer owns this module and its journal.

        fd = os.open(file_path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None
            if info.st_size > 1024 * 1024:
                raise ValueError('Plugin exceeds inspection limit')
            source = stream.read(1024 * 1024 + 1)
        if len(source) > 1024 * 1024:
            raise ValueError('Plugin exceeds inspection limit')
        try:
            declared_phase = declared_execution_phase(source)
        except (SyntaxError, ValueError):
            if getattr(self, 'phase', 'after_appliers') == 'before_packages':
                return None  # Required uninspectable modules fail the missing check.
            raise
        if declared_phase != getattr(self, 'phase', 'after_appliers'):
            return None
        if declared_phase == 'before_packages':
            self._loading_early = True
            description = inspect_plugin(source, module_name)
            context = 'machine' if self.is_machine else 'user'
            if description is None:
                return None
            if context not in description.registration.contexts:
                if (not self.is_machine and module_name in self.required_before_packages and
                        description.registration.contexts == ('machine',) and
                        description.registration.status_factory is not None and
                        all(self.check_enabled_plugin(name)
                            for name in description.entities.get('machine', ()))):
                    trusted_file(file_path.parent, directory=True)
                    trusted_file(file_path)
                    if module_name in self._machine_prerequisites:
                        raise ValueError('Ambiguous Machine prerequisite module')
                    self._machine_prerequisites[module_name] = (file_path, description)
                return None
            names = description.entities.get(context, ())
            if not names or not all(self.check_enabled_plugin(name) for name in names):
                return None
            trusted_file(file_path.parent, directory=True)
            trusted_file(file_path)
            if description.registration.file_cache and self.file_cache is None:
                self.file_cache = fs_file_cache('file_cache', self.username)

        # Load the module
        spec = importlib.util.spec_from_file_location(module_name, file_path)
        if not spec or not spec.loader or module_name in self.list_plugins:
            return None

        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        plugin = self._instantiate_plugin(module, module_name, file_path)
        if declared_phase == 'before_packages' and plugin is None:
            raise ValueError('Enabled early plugin factory did not return an instance')
        return plugin

    def _instantiate_plugin(self, module, module_name, file_path):
        # Find factory functions based on context
        factory_funcs = []
        target_factory_names = []

        if self.is_machine:
            target_factory_names = ['create_machine_applier', 'create_plugin']
        else:
            target_factory_names = ['create_user_applier', 'create_plugin']

        for name in target_factory_names:
            obj = getattr(module, name, None)
            if inspect.isfunction(obj):
                factory_funcs.append(obj)

        if not factory_funcs:
            return None

        plugin_instance = factory_funcs[0](self.dict_dconf_db, self.username, self.file_cache)
        if plugin_instance is None:
            return None

        # Save the list of names to prevent repetition (only after successful load)
        self.list_plugins.append(module_name)
        if not hasattr(self, '_modules'):
            self._modules = {}
        self._modules[id(plugin_instance)] = module_name

        # Auto-detect locale directory for this plugin and initialize/update logger
        if hasattr(plugin_instance, '_init_plugin_log'):
            plugin_file = file_path
            plugin_dir = plugin_file.parent

            # First try: locale directory in plugin's own directory
            locale_candidate = plugin_dir / 'locale'

            # Second try: common locale directory for frontend plugins
            if not locale_candidate.exists() and 'frontend_plugins' in str(plugin_dir):
                frontend_plugins_dir = plugin_dir.parent
                common_locale_dir = frontend_plugins_dir / 'locale'
                if common_locale_dir.exists():
                    locale_candidate = common_locale_dir

            # Third try: system-wide gpupdate plugins locale directory
            if not locale_candidate.exists():
                gpupdate_plugins_locale = Path('/usr/lib/gpoa/plugins/locale')
                if gpupdate_plugins_locale.exists():
                    locale_candidate = gpupdate_plugins_locale

            if locale_candidate.exists():
                # If logger already exists, reinitialize it with the correct locale directory
                if hasattr(plugin_instance, '_log') and plugin_instance._log is not None:
                    # Save message_dict and domain from existing logger
                    message_dict = getattr(plugin_instance._log, 'message_dict', None)
                    domain = getattr(plugin_instance._log, 'domain', None)

                    # Reinitialize logger with proper locale directory
                    plugin_instance._log = None
                else:
                    message_dict = None
                    domain = None

                # Get domain from plugin instance or use class name
                if not domain:
                    domain = getattr(plugin_instance, 'domain', plugin_instance.__class__.__name__.lower())

                # Initialize plugin logger with the found locale directory
                plugin_instance._init_plugin_log(
                    message_dict=message_dict,
                    locale_dir=str(locale_candidate),
                    domain=domain
                )

        return plugin_instance

    def get_plugin(self, name):
        """Get a plugin instance by name. Returns None if not found."""
        for plugin_obj in self.plugins:
            if getattr(plugin_obj, 'plugin_name', '') == name:
                return plugin_obj
        return None

    def is_valid_api_object(self, obj):
        """Check if the object is a valid plugin API object"""
        return isinstance(obj, plugin)
