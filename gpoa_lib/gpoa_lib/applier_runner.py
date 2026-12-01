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

from .storage.storage_adapter import StorageAdapter
from .storage.fs_file_cache import fs_file_cache
from .result import Result
from .applier_result import ApplierResult
from .util.logging import log
from .execution_context import ExecutionContext
from .storage.policy_source import (read_policy_data, select_policy_data,
                                    normalize_path, within_branch, validate_db_path,
                                    validate_registry_profile)
from pathlib import Path


_APPLIER_MAP = None
DCONF_DB_DIR = Path('/etc/dconf/db')


def _get_applier_map():
    global _APPLIER_MAP
    if _APPLIER_MAP is not None:
        return _APPLIER_MAP

    from .frontend.chromium_applier import chromium_applier
    from .frontend.control_applier import control_applier
    from .frontend.firefox_applier import firefox_applier
    from .frontend.firewall_applier import firewall_applier
    from .frontend.gsettings_applier import gsettings_applier
    from .frontend.kde_applier import kde_applier
    from .frontend.ntp_applier import ntp_applier, EXPLICIT_BRANCHES, prepare_explicit_data
    from .frontend.package_applier import package_applier
    from .frontend.polkit_applier import polkit_applier
    from .frontend.systemd_applier import systemd_applier
    from .frontend.thunderbird_applier import thunderbird_applier
    from .frontend.yandex_browser_applier import yandex_browser_applier

    _APPLIER_MAP = {
        'control': {
            'class': control_applier,
            'branch': 'Software/BaseALT/Policies/Control',
        },
        'chromium': {
            'class': chromium_applier,
            'branch': 'Software/Policies/Google/Chrome',
            'extra': ('username',),
        },
        'firefox': {
            'class': firefox_applier,
            'branch': 'Software/Policies/Mozilla/Firefox',
            'extra': ('username',),
        },
        'thunderbird': {
            'class': thunderbird_applier,
            'branch': 'Software/Policies/Mozilla/Thunderbird',
            'extra': ('username',),
        },
        'yandex_browser': {
            'class': yandex_browser_applier,
            'branch': 'Software/Policies/YandexBrowser',
            'extra': ('username',),
        },
        'firewall': {
            'class': firewall_applier,
            'branch': r'SOFTWARE\Policies\Microsoft\WindowsFirewall\FirewallRules',
        },
        'gsettings': {
            'class': gsettings_applier,
            'branch': r'Software\BaseALT\Policies\gsettings',
            'extra': ('file_cache',),
        },
        'kde': {
            'class': kde_applier,
            'branch': 'Software/BaseALT/Policies/KDE',
        },
        'ntp': {
            'class': ntp_applier,
            'branch': r'Software\Policies\Microsoft\W32time\Parameters',
            'explicit': {'contexts': ('machine',), 'branches': EXPLICIT_BRANCHES,
                         'prepare_data': prepare_explicit_data},
        },
        'package': {
            'class': package_applier,
            'branch': r'Software\BaseALT\Policies\Packages',
        },
        'polkit': {
            'class': polkit_applier,
            'branch': r'Software\BaseALT\Policies\Polkit',
            'kwargs': {'output_namespace': 'api'},
        },
        'systemd': {
            'class': systemd_applier,
            'branch': 'Software/BaseALT/Policies/SystemdUnits',
        },
    }
    return _APPLIER_MAP


def _normalize_path(path):
    return path.replace('\\', '/')


def _join_prefix(prefix, applier_name):
    norm = prefix.replace('\\', '/').rstrip('/')
    return norm + '/' + applier_name


class ApplierRunner:
    '''
    High-level API for running appliers externally via gpoa_lib.

    Policy-mode prefix filtering appends the literal applier name to the
    supplied prefix, preserving case. It does not relocate a handler's
    canonical registry branch. Prefer canonical inputs or exact key selection.

    Usage:
        runner = ApplierRunner(db_name='mydb')
        runner.run('control')
        runner.run('control', keys=[
            'Software/BaseALT/Policies/Control/sshd-gssapi-auth'])
    '''

    def __init__(self, db_name=None, uid=None, data=None, force=False, *,
                 activation='policy', db_path=None, registry_profile=False):
        self.db_path = validate_db_path(db_path, db_name, data)
        self.registry_profile = validate_registry_profile(
            registry_profile, db_name, data, db_path)
        self.db_name = db_name
        self.uid = uid
        self._data = data
        self.force = force
        self._file_cache = None
        self._execution_context = ExecutionContext(activation)

    @property
    def execution_context(self):
        return self._execution_context

    @property
    def activation(self):
        return self.execution_context.activation

    def _explicit_spec(self, name, prefix, keys):
        entry = _get_applier_map().get(name)
        if entry is None:
            raise ValueError('Unknown applier: ' + str(name))
        spec = entry.get('explicit')
        if not spec:
            raise ValueError('Explicit activation is not supported for applier: ' + name)
        context = 'machine' if self.uid is None else 'user'
        if self.uid is not None and (type(self.uid) is not int or self.uid <= 0):
            raise ValueError('User context requires a positive integer UID')
        if context not in spec['contexts']:
            raise ValueError('Explicit ' + context + ' context is not supported for: ' + name)
        if prefix is not None:
            raise ValueError('Custom prefixes are not supported for explicit appliers')
        if keys is not None:
            if not isinstance(keys, (list, tuple)) or not keys:
                raise ValueError('keys must be a nonempty list of exact registry keys')
            normalized = [normalize_path(key).casefold() for key in keys]
            if len(set(normalized)) != len(normalized):
                raise ValueError('Duplicate selected registry keys')
            if any(not any(within_branch(key, b) for b in spec['branches']) for key in normalized):
                raise ValueError('Selected keys are outside the declared registry branches')
        return entry, spec, context

    def check(self, applier_name, prefix=None, keys=None):
        """Check explicit routing/capabilities, not values, tools or GPO enablement.

        No source reads, cache creation, construction or application occur here.
        Policy-mode callers retain the existing create/run interface.
        """
        try:
            if not self.execution_context.is_explicit:
                raise ValueError('check() requires explicit activation')
            _, spec, context = self._explicit_spec(applier_name, prefix, keys)
            return Result.ok_result({'name': applier_name, 'activation': self.activation,
                                     'context': context, 'branches': spec['branches']})
        except (Exception, SystemExit) as exc:
            return Result.fail(str(exc))

    def _create_explicit(self, name, prefix, keys):
        try:
            entry, spec, _ = self._explicit_spec(name, prefix, keys)
            data = read_policy_data(self._data, self.db_name, self.uid,
                                    db_dir=DCONF_DB_DIR, db_path=self.db_path,
                                    registry_profile=self.registry_profile)
            data = select_policy_data(data, spec['branches'], keys)
            data = spec['prepare_data'](data)
            storage = StorageAdapter.from_dict(data)
            obj = entry['class'](storage, execution_context=self.execution_context, **entry.get('kwargs', {}))
            return Result.ok_result(obj)
        except (Exception, SystemExit) as exc:
            return Result.fail(str(exc))

    def _get_storage(self, prefix=None, keys=None):
        if self.registry_profile:
            data = read_policy_data(uid=self.uid, registry_profile=True)
            return StorageAdapter(data=data, prefix=prefix, keys=keys)
        if prefix:
            return StorageAdapter(db_name=self.db_name, uid=self.uid,
                                  data=self._data, prefix=prefix, db_path=self.db_path)
        elif keys:
            return StorageAdapter(db_name=self.db_name, uid=self.uid,
                                  data=self._data, keys=keys, db_path=self.db_path)
        else:
            return StorageAdapter(db_name=self.db_name, uid=self.uid,
                                  data=self._data, db_path=self.db_path)

    def _get_file_cache(self):
        if self._file_cache is None:
            username = self._uid_to_username(self.uid)
            self._file_cache = fs_file_cache('file_cache', username)
        return self._file_cache

    @staticmethod
    def _uid_to_username(uid):
        if uid is None:
            return None
        try:
            import pwd
            return pwd.getpwuid(uid).pw_name
        except (KeyError, ImportError):
            return None

    def create(self, applier_name, prefix=None, keys=None):
        '''
        Create an applier instance.

        Args:
            applier_name: Name from APPLIER_MAP (see list_appliers())
            prefix: Policy-mode source filter; appends the literal applier name.
                    Does not change the handler's registry branch. Rejected in
                    explicit mode. Filtering is case-sensitive.
            keys: List of specific registry keys to use

        Returns:
            Result with applier instance as data, or failed Result if not found
        '''
        if self.execution_context.is_explicit:
            return self._create_explicit(applier_name, prefix, keys)
        amap = _get_applier_map()
        if applier_name not in amap:
            logdata = {'applier_name': applier_name, 'available': list(amap.keys())}
            log('W44', logdata)
            return Result.fail(f'Unknown applier: {applier_name}')

        entry = amap[applier_name]
        applier_cls = entry['class']
        default_branch = entry.get('branch', '')

        if keys:
            storage = self._get_storage(keys=keys)
        elif prefix:
            effective_prefix = _join_prefix(prefix, applier_name)
            storage = self._get_storage(prefix=effective_prefix)
        else:
            storage = self._get_storage()

        extra = entry.get('extra', ())
        options = entry.get('kwargs', {})

        if 'file_cache' in extra:
            applier = applier_cls(storage, self._get_file_cache(), **options)
        elif 'username' in extra:
            applier = applier_cls(storage, self._uid_to_username(self.uid), **options)
        else:
            applier = applier_cls(storage, **options)

        return Result.ok_result(applier)

    def run(self, applier_name, prefix=None, keys=None):
        '''Return success only for confirmed complete structured application.

        ``result.data`` retains the full ApplierResult even on failure. Partial,
        skipped, failed, unsupported and unstructured outcomes are not success.
        '''
        if self.execution_context.is_explicit:
            return self._run_explicit(applier_name, prefix, keys)
        try:
            create_result = self.create(applier_name, prefix, keys)
            if not create_result:
                raise RuntimeError(create_result.error)
            applier = create_result.data
            if hasattr(applier, 'force'):
                applier.force = self.force
            apply_result = applier.apply()
            if not isinstance(apply_result, ApplierResult):
                raise TypeError('Applier must return ApplierResult, got ' + type(apply_result).__name__)
            ok = (apply_result.status == 'applied' and not apply_result.error and
                  all(item.result == 'success' for item in apply_result.items))
            error = None if ok else (apply_result.error or next(
                (item.detail for item in apply_result.items if item.result != 'success' and item.detail),
                'Applier did not confirm complete application: ' + str(apply_result.status)))
            logdata = {
                'name': apply_result.name,
                'status': apply_result.status,
                'succeeded': apply_result.applied_count,
                'failed': apply_result.failed_count,
                'skipped': apply_result.skipped_count,
                'error': error,
            }
            log('I37', logdata)
            return Result(ok=ok, data=apply_result, error=error)
        except (Exception, SystemExit) as exc:
            error = str(exc) or type(exc).__name__
            logdata = {'applier_name': applier_name, 'msg': error}
            log('E24', logdata)
            return Result(False, data=ApplierResult.failed(applier_name, error), error=error)

    def _run_explicit(self, name, prefix, keys):
        try:
            created = self.create(name, prefix, keys)
            if not created:
                raise RuntimeError(created.error)
            applier = created.data
            if hasattr(applier, 'force'):
                applier.force = self.force
            result = applier.apply()
            if not isinstance(result, ApplierResult):
                raise TypeError('Explicit applier must return ApplierResult')
            ok = (result.status == 'applied' and not result.error and
                  all(item.result == 'success' for item in result.items))
            error = None if ok else (result.error or next(
                (item.detail for item in result.items if item.result != 'success' and item.detail),
                'Applier did not confirm complete application: ' + str(result.status)))
            log('I37', {'name': result.name, 'status': result.status,
                         'succeeded': result.applied_count, 'failed': result.failed_count,
                         'skipped': result.skipped_count, 'activation': self.activation,
                         'error': error})
            return Result(ok, data=result, error=error)
        except (Exception, SystemExit) as exc:
            return Result(False, data=ApplierResult.failed(name, str(exc)), error=str(exc))

    @staticmethod
    def list_appliers():
        '''Return list of available applier names.'''
        return list(_get_applier_map().keys())

    @staticmethod
    def resolve(key_or_prefix):
        '''
        Determine the applier name from a registry key path or prefix.

        Matches the given path against each applier's ``branch`` in the
        internal map.  The comparison is case-insensitive and normalises
        back-slashes.

        Parameters
        ----------
        key_or_prefix : str
            Full registry path or prefix.

        Returns
        -------
        str or None
            Applier name if a match is found, otherwise ``None``.

        Examples
        --------
        ::

            >>> ApplierRunner.resolve('Software/BaseALT/Policies/Control/sshd-gssapi-auth')
            'control'
            >>> ApplierRunner.resolve('Software/Policies/Mozilla/Firefox')
            'firefox'
        '''
        amap = _get_applier_map()
        normalized = _normalize_path(key_or_prefix).lower()
        for name, entry in amap.items():
            branch = _normalize_path(entry.get('branch', '')).lower()
            if branch and normalized.startswith(branch):
                return name
        return None

    def run_auto(self, keys):
        '''
        Automatically detect the applier from key paths and run it.

        Parameters
        ----------
        keys : list[str]
            Registry key paths to apply.

        Returns
        -------
        str or None
            Name of the applier that was run, or ``None`` if no match.
        '''
        if self.execution_context.is_explicit:
            raise ValueError('Explicit activation requires run(); run_auto returns a legacy name')
        if not keys:
            return None
        name = ApplierRunner.resolve(keys[0])
        if name:
            self.run(name, keys=keys)
        return name
