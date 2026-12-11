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

from storage import registry_factory
from storage.fs_file_cache import fs_file_cache
from util.logging import log
from util.system import with_privileges
from util.users import (
    get_process_user,
    is_root,
    username_match_uid,
)

from gpoa_lib.applier_result import ApplierResult, ItemStatus
from gpoa_lib.util.timing import TimedExecution
from gpoa_lib.plugin.plugin_manager import plugin_manager
from gpoa_lib.util.secure_paths_config import CONFIG_PATH, SecurePathPolicy
from gpoa_lib.frontend.secure_paths_preflight import prepare_secure_paths

from .chromium_applier import chromium_applier
from .cifs_applier import cifs_applier, cifs_applier_user
from .control_applier import control_applier
from .cups_applier import cups_applier, cups_applier_user
from .envvar_applier import envvar_applier, envvar_applier_user
from .file_applier import file_applier, file_applier_user
from .firefox_applier import firefox_applier
from .firewall_applier import firewall_applier
from .folder_applier import folder_applier, folder_applier_user
from .gsettings_applier import gsettings_applier, gsettings_applier_user
from .ini_applier import ini_applier, ini_applier_user
from .kde_applier import kde_applier, kde_applier_user
from .laps_applier import laps_applier
from .networkshare_applier import networkshare_applier
from .ntp_applier import ntp_applier
from .package_applier import package_applier, package_applier_user
from .polkit_applier import polkit_applier, polkit_applier_user
from .scripts_applier import scripts_applier, scripts_applier_user
from .shortcut_applier import shortcut_applier, shortcut_applier_user
from .systemd_applier import systemd_applier
from .thunderbird_applier import thunderbird_applier
from .yandex_browser_applier import yandex_browser_applier


def determine_username(username=None):
    '''
    Checks if the specified username is valid in order to prevent
    unauthorized operations.
    '''
    name = username

    # If username is not set then it will be the name
    # of process owner.
    logdata = {'username': name}
    if not username:
        name = get_process_user()
        log('D2', logdata)

    if not username_match_uid(name):
        if not is_root():
            raise Exception('Current process UID does not match specified username')

    log('D15', logdata)

    return name

def apply_user_context(user_appliers, *, safe_diagnostics=False):
    results = []
    for applier_name, applier_object in user_appliers.items():
        log('D55', {'name': applier_name})

        try:
            with TimedExecution(applier_name) as t:
                result = applier_object.user_context_apply()
            if isinstance(result, ApplierResult):
                result.metadata['elapsed'] = t.elapsed
                results.append(result.to_dict())
                logdata = {
                    'name': result.name,
                    'status': result.status,
                    'succeeded': result.applied_count,
                    'failed': result.failed_count,
                    'skipped': result.skipped_count,
                    'elapsed': round(t.elapsed, 3),
                }
                log('I37', logdata)
        except Exception as exc:
            logdata = {'applier': applier_name, 'exception': type(exc).__name__ if safe_diagnostics else str(exc)}
            log('E20', logdata)
            results.append(ApplierResult.failed(applier_name, 'User handler failed').to_dict())
    markers = [marker for applier in user_appliers.values()
               for marker in getattr(getattr(applier, 'state_manager', None), 'applied_markers', [])]
    return {'markers': markers, 'results': results}

class ApplicationPreflightError(RuntimeError):
    """Independent phases may finish, but the invocation must report failure."""


def _policy_diagnostic(result):
    # Arbitrary result.error strings can include policy values and paths.
    detail = result.metadata.get('policy_diagnostic')
    if result.status not in ('failed', 'partial') or not isinstance(detail, str) or not detail:
        return None
    return ''.join(char if char.isprintable() else ' ' for char in detail[:320])


def _early_policy_diagnostics(results):
    lines = []
    for result in results:
        detail = _policy_diagnostic(result)
        if not detail:
            continue
        label = result.name if isinstance(result.name, str) else 'Early plugin'
        name = ''.join(char for char in label[:80] if char.isprintable())
        line = f'{name}: {detail}'
        if line not in lines:
            lines.append(line)
        if len(lines) == 8:
            break
    return lines


class _BlockedApplier:
    def __init__(self, name, detail):
        self.name, self.detail = name, detail

    def apply(self):
        result = ApplierResult.failed(self.name, self.detail)
        result.metadata.update(blocked=True, policy_diagnostic=self.detail)
        return result

    admin_context_apply = apply
    user_context_apply = apply


class _UnmanagedApplier:
    def __init__(self, name):
        self.name = name

    def apply(self):
        return ApplierResult.skipped(self.name, 'No GPO assignments or pending restoration')

    admin_context_apply = apply
    user_context_apply = apply


class frontend_manager:
    '''
    The frontend_manager class decides when and how to run appliers
    for machine and user parts of policies.
    '''

    def __init__(self, username, is_machine, *, registry_view=None,
                 plugins_disabled=False, blocked_appliers=None, gsettings_resets=(),
                 historical_gsettings=None):
        self.plugins_disabled = plugins_disabled
        self._registry_view = registry_view
        self.blocked_appliers = dict(blocked_appliers or {})
        self.preparation_failures = {}
        self._packages_ready = True
        self.username = determine_username(username)
        self.storage = (registry_view if registry_view is not None else
                        registry_factory('dconf', username=self.username))
        self.is_machine = is_machine
        self.process_uname = get_process_user()
        self.file_cache = fs_file_cache('file_cache', self.username)
        self.results = []
        self.resource_results = []
        # Constructors must not consume a half-updated control file. Preflight
        # replaces this placeholder before any preference or cleanup executes.
        self.secure_path_policy = SecurePathPolicy()

        self.machine_appliers = dict()
        self.user_appliers = dict()
        if is_machine:
            self._init_machine_appliers()
        else:
            self._init_user_appliers()
        settings = (self.machine_appliers if is_machine else self.user_appliers).get('gsettings')
        if settings is not None and not isinstance(settings, (_BlockedApplier, _UnmanagedApplier)):
            lifecycle = getattr(self.storage, 'managed_lifecycle', None)
            if is_machine and historical_gsettings is not None:
                settings.gsettings.preserve_unrelated_locks = True
                settings.gsettings.historical_paths = historical_gsettings
                if lifecycle is not None:
                    settings.original_restores = lifecycle.machine_restores
                    settings.gsettings.preserve_unrelated_settings = True
            elif not is_machine:
                settings.original_resets = tuple(gsettings_resets)

    def _construct(self, name, factory, *arguments, **options):
        if name in self.blocked_appliers:
            return _BlockedApplier(name, self.blocked_appliers[name])
        try:
            required = getattr(self.storage, 'handler_required', None)
            if required is not None and required(name) is False:
                return _UnmanagedApplier(name)
            return factory(*arguments, **options)
        except Exception as exc:
            if self._registry_view is None:
                raise
            detail = 'Policy handler preparation failed: ' + type(exc).__name__
            self.preparation_failures[name] = detail
            return _BlockedApplier(name, detail)

    def _init_machine_appliers(self):
        self.machine_appliers['laps_applier'] = self._construct('laps_applier', laps_applier, self.storage)
        self.machine_appliers['control'] = self._construct('control', control_applier, self.storage)
        self.machine_appliers['polkit'] = self._construct('polkit', polkit_applier, self.storage)
        self.machine_appliers['systemd'] = self._construct('systemd', systemd_applier, self.storage)
        self.machine_appliers['firefox'] = self._construct('firefox', firefox_applier, self.storage, self.username)
        self.machine_appliers['thunderbird'] = self._construct('thunderbird', thunderbird_applier, self.storage, self.username)
        self.machine_appliers['chromium'] = self._construct('chromium', chromium_applier, self.storage, self.username)
        self.machine_appliers['yandex_browser'] = self._construct('yandex_browser', yandex_browser_applier, self.storage, self.username)
        self.machine_appliers['shortcuts'] = self._construct('shortcuts', shortcut_applier, self.storage)
        self.machine_appliers['gsettings'] = self._construct('gsettings', gsettings_applier, self.storage, self.file_cache)
        try:
            self.machine_appliers['cifs'] = self._construct('cifs', cifs_applier, self.storage)
        except Exception as exc:
            logdata = {'applier_name': 'cifs', 'msg': str(exc)}
            log('E24', logdata)
        self.machine_appliers['cups'] = self._construct('cups', cups_applier, self.storage)
        self.machine_appliers['firewall'] = self._construct('firewall', firewall_applier, self.storage)
        self.machine_appliers['folders'] = self._construct('folders', folder_applier, self.storage,
                                                        secure_path_policy=self.secure_path_policy)
        self.machine_appliers['ntp'] = self._construct('ntp', ntp_applier, self.storage)
        self.machine_appliers['envvar'] = self._construct('envvar', envvar_applier, self.storage)
        self.machine_appliers['networkshare'] = self._construct('networkshare', networkshare_applier, self.storage)
        self.machine_appliers['scripts'] = self._construct('scripts', scripts_applier, self.storage)
        self.machine_appliers['files'] = self._construct('files', file_applier, self.storage, self.file_cache,
                                                      secure_path_policy=self.secure_path_policy)
        self.machine_appliers['ini'] = self._construct('ini', ini_applier, self.storage,
                                                    secure_path_policy=self.secure_path_policy)
        self.machine_appliers['kde'] = self._construct('kde', kde_applier, self.storage)
        self.machine_appliers['package'] = self._construct('package', package_applier, self.storage)

    def _init_user_appliers(self):
        # User appliers are expected to work with user-writable
        # files and settings, mostly in $HOME.
        self.user_appliers['shortcuts'] = self._construct('shortcuts', shortcut_applier_user, self.storage, self.username)
        self.user_appliers['folders'] = self._construct('folders', folder_applier_user, self.storage, self.username,
                                                     secure_path_policy=self.secure_path_policy)
        self.user_appliers['gsettings'] = self._construct('gsettings', gsettings_applier_user, self.storage, self.file_cache, self.username)
        try:
            self.user_appliers['cifs'] = self._construct('cifs', cifs_applier_user, self.storage, self.username)
        except Exception as exc:
            logdata = {'applier_name': 'cifs', 'msg': str(exc)}
            log('E25', logdata)
        self.user_appliers['polkit'] = self._construct('polkit', polkit_applier_user, self.storage, self.username)
        self.user_appliers['envvar'] = self._construct('envvar', envvar_applier_user, self.storage, self.username)
        self.user_appliers['networkshare'] = self._construct('networkshare', networkshare_applier, self.storage, self.username)
        self.user_appliers['scripts'] = self._construct('scripts', scripts_applier_user, self.storage, self.username)
        self.user_appliers['files'] = self._construct('files', file_applier_user, self.storage, self.file_cache, self.username,
                                                   secure_path_policy=self.secure_path_policy)
        self.user_appliers['ini'] = self._construct('ini', ini_applier_user, self.storage, self.username,
                                                 secure_path_policy=self.secure_path_policy)
        self.user_appliers['kde'] = self._construct('kde', kde_applier_user, self.storage, self.username, self.file_cache)
        self.user_appliers['package'] = self._construct('package', package_applier_user, self.storage, self.username)
        self.user_appliers['cups'] = self._construct('cups', cups_applier_user, self.storage, self.username)

    def _collect_result(self, name, apply_result, elapsed=None):
        if isinstance(apply_result, ApplierResult):
            self.results.append(apply_result)
            if name in ('control', 'gsettings', 'firefox', 'thunderbird', 'chromium', 'yandex_browser') or (
                    name == 'kde' and self.is_machine):
                if hasattr(self, 'resource_results'):
                    self.resource_results.append(apply_result)
            logdata = {
                'name': apply_result.name,
                'status': apply_result.status,
                'succeeded': apply_result.applied_count,
                'failed': apply_result.failed_count,
                'skipped': apply_result.skipped_count,
            }
            if elapsed is not None:
                logdata['elapsed'] = round(elapsed, 3)
            detail = _policy_diagnostic(apply_result)
            if detail:
                logdata['reason'] = detail
            if apply_result.metadata.get('blocked') is True:
                logdata['blocked'] = True
            log('I37', logdata)

    def _log_summary(self):
        total = len(self.results)
        applied = sum(1 for r in self.results if r.status == 'applied')
        partial = sum(1 for r in self.results if r.status == 'partial')
        failed = sum(1 for r in self.results if r.status == 'failed')
        skipped = sum(1 for r in self.results if r.status == 'skipped')
        logdata = {'total': total, 'succeeded': applied, 'partial': partial, 'failed': failed, 'skipped': skipped}
        log('I38', logdata)

        timings = {r.name: r.metadata.get('elapsed', 0) for r in self.results if r.metadata.get('elapsed')}
        if timings:
            total_elapsed = sum(timings.values())
            sorted_timings = sorted(timings.items(), key=lambda x: x[1], reverse=True)
            timing_logdata = {
                'total': round(total_elapsed, 3),
                'per_applier': ', '.join(f'{n}:{t:.3f}s' for n, t in sorted_timings),
            }
            log('I41', timing_logdata)

    def machine_apply(self):
        '''
        Run global appliers with administrator privileges.
        '''
        if not is_root():
            log('E13')
            return
        log('I10')

        for applier_name, applier_object in self.machine_appliers.items():
            if applier_name == 'package' and not self._packages_ready:
                self._collect_result(applier_name, ApplierResult.failed(
                    'package', 'Early plugin prerequisites are not ready'))
                continue
            try:
                with TimedExecution(applier_name) as t:
                    if applier_name == 'package' and not isinstance(applier_object, _UnmanagedApplier):
                        self._validate_package_snapshot()
                    result = applier_object.apply()
                if isinstance(result, ApplierResult):
                    result.metadata['elapsed'] = t.elapsed
                self._collect_result(applier_name, result, elapsed=t.elapsed)
            except Exception as exc:
                logdata = {'applier_name': applier_name, 'msg': (
                    type(exc).__name__ if getattr(self, '_registry_view', None) is not None else str(exc))}
                log('E24', logdata)
                if applier_name == 'package':
                    self._collect_result(applier_name, ApplierResult.failed('package', 'Packages failed'))
                elif applier_name == 'gsettings':
                    self._collect_result(applier_name, ApplierResult.failed('gsettings', 'Machine GSettings failed'))
                elif applier_name in ('files', 'ini', 'folders'):
                    self._collect_result(applier_name, ApplierResult.failed(applier_name, 'File preference failed'))
                elif getattr(self, '_registry_view', None) is not None:
                    self._collect_result(applier_name, ApplierResult.failed(applier_name, 'Policy handler failed'))
        self._log_summary()

    def user_apply(self):
        '''
        Run appliers for users.
        '''
        if is_root():
            for applier_name, applier_object in self.user_appliers.items():
                if applier_name == 'package' and not self._packages_ready:
                    self._collect_result(applier_name, ApplierResult.failed(
                        'package', 'Early plugin prerequisites are not ready'))
                    continue
                try:
                    with TimedExecution(applier_name) as t:
                        if applier_name == 'package' and not isinstance(applier_object, _UnmanagedApplier):
                            self._validate_package_snapshot()
                        result = applier_object.admin_context_apply()
                    if isinstance(result, ApplierResult):
                        result.metadata['elapsed'] = t.elapsed
                    self._collect_result(applier_name, result, elapsed=t.elapsed)
                except Exception as exc:
                    logdata = {'applier': applier_name, 'exception': (
                        type(exc).__name__ if getattr(self, '_registry_view', None) is not None else str(exc))}
                    log('E19', logdata)
                    if applier_name == 'package':
                        self._collect_result(applier_name, ApplierResult.failed('package_user', 'Packages failed'))
                    elif applier_name in ('files', 'ini', 'folders'):
                        self._collect_result(applier_name, ApplierResult.failed(applier_name + '_user', 'File preference failed'))
                    elif getattr(self, '_registry_view', None) is not None:
                        self._collect_result(applier_name, ApplierResult.failed(applier_name, 'Policy handler failed'))

            try:
                log('D331', {'username': self.username})
                with TimedExecution('fork_user_context') as ft:
                    user_appliers = {name: applier for name, applier in self.user_appliers.items()
                                     if name != 'package'}
                    payload = with_privileges(self.username, lambda: apply_user_context(
                        user_appliers, safe_diagnostics=getattr(self, '_registry_view', None) is not None))
                if type(payload) is not dict or set(payload) != {'markers', 'results'}:
                    raise ValueError('Invalid user-context result')
                child_results = []
                for entry in payload['results']:
                    child_results.append(ApplierResult(
                        entry['name'], entry['status'],
                        items=[ItemStatus(**item) for item in entry['items']],
                        error=entry['error'], metadata=entry['metadata']))
                self.results.extend(child_results)
                if hasattr(self, 'resource_results'):
                    self.resource_results.extend(result for result in child_results
                                                 if result.name == 'gsettings_user')
                from gpoa_lib.storage.gpp_state import merge_applied_markers
                merge_applied_markers(payload['markers'])
                log('D332', {'username': self.username, 'elapsed': round(ft.elapsed, 3)})
            except Exception as exc:
                logdata = {'username': self.username, 'exception': (
                    type(exc).__name__ if getattr(self, '_registry_view', None) is not None else str(exc))}
                log('E30', logdata)
                self._collect_result('user_context', ApplierResult.failed(
                    'user_context', 'User context did not return complete results'))
        else:
            for applier_name, applier_object in self.user_appliers.items():
                if applier_name == 'package' and not self._packages_ready:
                    self._collect_result(applier_name, ApplierResult.failed(
                        'package', 'Early plugin prerequisites are not ready'))
                    continue
                try:
                    with TimedExecution(applier_name) as t:
                        if applier_name == 'package' and not isinstance(applier_object, _UnmanagedApplier):
                            self._validate_package_snapshot()
                        result = applier_object.user_context_apply()
                    if isinstance(result, ApplierResult):
                        result.metadata['elapsed'] = t.elapsed
                    self._collect_result(applier_name, result, elapsed=t.elapsed)
                except Exception as exc:
                    logdata = {'applier_name': applier_name, 'message': (
                        type(exc).__name__ if getattr(self, '_registry_view', None) is not None else str(exc))}
                    log('E11', logdata)
                    if applier_name in ('files', 'ini', 'folders'):
                        self._collect_result(applier_name, ApplierResult.failed(applier_name + '_user', 'File preference failed'))
                    elif getattr(self, '_registry_view', None) is not None:
                        self._collect_result(applier_name, ApplierResult.failed(applier_name, 'Policy handler failed'))
        self._log_summary()

    def _validate_package_snapshot(self):
        view = getattr(self, '_registry_view', None)
        if view is not None:
            view.validate_snapshot()

    def apply_parameters(self):
        '''
        Decide which appliers to run.
        '''
        appliers = self.machine_appliers if self.is_machine else self.user_appliers
        if any(getattr(applier, 'secure_config_family', None) in ('Files', 'Inifiles', 'Folders')
               for applier in appliers.values()):
            try:
                self.secure_path_policy = prepare_secure_paths(
                    appliers, is_machine=self.is_machine,
                    username=None if self.is_machine else self.username)
            except Exception as exc:
                detail = ('Files, INI and Folders skipped: could not validate or prepare '
                          + CONFIG_PATH + ': ' + type(exc).__name__)
                log('E98', {
                    'path': CONFIG_PATH,
                    'context': 'computer' if self.is_machine else 'user',
                    'error_type': type(exc).__name__,
                })
                if not hasattr(self, 'preparation_failures'):
                    self.preparation_failures = {}
                self.preparation_failures['secure_paths'] = detail
                for name in ('files', 'ini', 'folders'):
                    if name in appliers:
                        appliers[name] = _BlockedApplier(name, detail)
        early_results = ()
        try:
            options = ({'registry_view': self._registry_view}
                       if getattr(self, '_registry_view', None) is not None else {})
            early = plugin_manager(self.is_machine, self.username,
                                   phase='before_packages',
                                   plugins_disabled=getattr(self, 'plugins_disabled', False), **options)
            early.run()
            early_results = tuple(early.results)
            self.results.extend(early_results)
            self._packages_ready = early.packages_ready
        except Exception as exc:
            self._packages_ready = False
            self._collect_result('plugin_prerequisites', ApplierResult.failed(
                'plugin_prerequisites', 'Early plugin infrastructure failed: ' + type(exc).__name__))
        if self.is_machine:
            self.machine_apply()
        else:
            self.user_apply()
        diagnostics = _early_policy_diagnostics(early_results)
        if not self._packages_ready:
            diagnostics.append('Early plugin prerequisites are not ready; Packages blocked')
            raise ApplicationPreflightError('\n'.join(diagnostics))
        for diagnostic in diagnostics:
            log('W61', {'reason': diagnostic})
        if self.blocked_appliers or getattr(self, 'preparation_failures', None):
            diagnostics = _early_policy_diagnostics(
                result for result in self.results if result.metadata.get('blocked') is True)
            message = ('Policy handler preparation failed; affected handlers were not applied'
                       if getattr(self, 'preparation_failures', None) else
                       'Original-state capture failed; affected handlers were not applied')
            if diagnostics:
                message += '\n' + '\n'.join(diagnostics)
            raise ApplicationPreflightError(message)
        if any(result.name in ('package', 'package_user') and result.status == 'failed'
               for result in self.results):
            raise ApplicationPreflightError('Packages failed')
        if any(result.name == 'user_context' and result.status == 'failed' for result in self.results):
            raise ApplicationPreflightError('User context did not return complete results')
        file_failures = sorted({result.name for result in self.results
                                if result.name in ('files', 'files_user', 'ini', 'ini_user',
                                                   'folders', 'folders_user')
                                and (result.status in ('failed', 'partial') or result.failed_count)})
        if file_failures:
            raise ApplicationPreflightError('File preference application failed: ' + ', '.join(file_failures))
        if self.is_machine and any(result.name == 'kde' and
                                   (result.status == 'failed' or result.failed_count)
                                   for result in self.results):
            raise ApplicationPreflightError('Machine KDE settings failed')
        if getattr(self, '_registry_view', None) is not None:
            failed = sorted({result.name for result in self.results
                             if result.name in ('control', 'firefox', 'thunderbird', 'chromium',
                                                'yandex_browser', 'polkit', 'polkit_user', 'gsettings_user')
                             and (result.status == 'failed' or result.failed_count)})
            if failed:
                raise ApplicationPreflightError('Managed policy application failed: ' + ', '.join(failed))
        if self.is_machine:
            failed_settings = [result for result in self.results if result.name == 'gsettings' and
                               (result.status == 'failed' or result.failed_count)]
            if failed_settings:
                diagnostics = _early_policy_diagnostics(failed_settings)
                raise ApplicationPreflightError('\n'.join(diagnostics) or 'Machine GSettings failed')
