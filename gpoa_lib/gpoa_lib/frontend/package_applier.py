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

import logging
import subprocess
import tempfile

from ..util.logging import log
from ..util.paths import pkcon_runner_path
from ..util.util import get_policy_uid
from ..storage import Dconf_registry, StorageAdapter

from .applier_frontend import applier_frontend, DualContextApplier, check_enabled
from ._package_plan import PackagePlan
from ..applier_result import ApplierResult


_BRANCH = '/Software/BaseALT/Policies/Packages/'


class _PackageDispatch:
    def __init__(self, storage):
        self.storage = storage
        self.fulcmd = [pkcon_runner_path(), '--loglevel', str(logging.getLogger().level)]
        self._enabled = check_enabled(storage, self._module_name, False)

    def run(self):
        name = self._result_name
        try:
            storage = self.storage
            if storage is Dconf_registry:
                # Legacy mode never authorized package names from the session
                # user database. Read the trusted target once, here, not in the helper.
                uid = get_policy_uid(getattr(self, 'username', None), name == 'package')
                suffix = '' if uid is None else str(uid)
                storage = StorageAdapter.from_dconf_path('/etc/dconf/db/policy' + suffix)
            read = storage.get_key_value
            plan = PackagePlan.from_policy(read(_BRANCH + 'Install'), read(_BRANCH + 'Remove'))
            if not (plan.install or plan.remove):
                return ApplierResult.skipped(name, 'No package operations configured')
            flag = read(_BRANCH + 'Sync')
            if flag is not None and str(flag).casefold() not in ('', '0', 'false', '1', 'true'):
                raise ValueError('Invalid Packages Sync flag')
            sync = str(flag).casefold() in ('1', 'true')
            payload = plan.to_bytes()
        except Exception:
            return ApplierResult.failed(name, 'Invalid package policy plan')

        try:
            # No pipe writer or named file is needed for an asynchronous run.
            with tempfile.TemporaryFile() as stream:
                stream.write(payload)
                stream.seek(0)
                if sync:
                    subprocess.check_call(self.fulcmd, stdin=stream, timeout=300)
                    return ApplierResult.applied(name)
                subprocess.Popen(self.fulcmd, stdin=stream, close_fds=True)
        except Exception as exc:
            log(self._sync_error if sync else self._async_error, {'msg': type(exc).__name__})
            return ApplierResult.failed(name, 'Packages helper failed' if sync else
                                        'Packages helper could not start')
        result = ApplierResult.not_implemented(name)
        result.metadata['asynchronous'] = True
        return result


class package_applier(_PackageDispatch, applier_frontend):
    _module_name = 'PackagesApplier'
    _result_name = 'package'
    _sync_error, _async_error = 'E55', 'E61'

    def apply(self):
        if self._enabled:
            log('I23')
            log('D138')
            return self.run()
        else:
            log('D139')
            return ApplierResult.skipped('package')


class package_applier_user(_PackageDispatch, DualContextApplier):
    _module_name = 'PackagesApplierUser'
    _result_name = 'package_user'
    _sync_error, _async_error = 'E60', 'E62'

    def __init__(self, storage, username):
        super().__init__(storage)
        self.username = username

    def user_context_apply(self):
        '''
        There is no point to implement this behavior.
        '''
        pass

    def admin_context_apply(self):
        if self._enabled:
            log('D140')
            return self.run()
        else:
            log('D141')
            return ApplierResult.skipped('package_user')
