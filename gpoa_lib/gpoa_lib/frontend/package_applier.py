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

from ..util.logging import log

from .applier_frontend import applier_frontend, DualContextApplier, check_enabled
from ..applier_result import ApplierResult


def _count(settings):
    return len(settings) if isinstance(settings, (list, tuple)) else settings.count()


class package_applier(applier_frontend):
    __module_name = 'PackagesApplier'
    __module_experimental = False
    __module_enabled = True
    __install_key_name = 'Install'
    __remove_key_name = 'Remove'
    __sync_key_name = 'Sync'
    __hklm_branch = 'Software\\BaseALT\\Policies\\Packages'

    def __init__(self, storage):
        self.storage = storage

        install_branch = '{}\\{}%'.format(self.__hklm_branch, self.__install_key_name)
        remove_branch = '{}\\{}%'.format(self.__hklm_branch, self.__remove_key_name)
        sync_branch = '{}\\{}%'.format(self.__hklm_branch, self.__sync_key_name)
        self.fulcmd = []
        self.fulcmd.append('/usr/libexec/gpupdate/pkcon_runner')
        self.fulcmd.append('--loglevel')
        logger = logging.getLogger()
        self.fulcmd.append(str(logger.level))
        self.install_packages_setting = self.storage.filter_hklm_entries(install_branch)
        self.remove_packages_setting = self.storage.filter_hklm_entries(remove_branch)
        self.sync_packages_setting = self.storage.filter_hklm_entries(sync_branch)
        self.flagSync = False

        self.__module_enabled = check_enabled(
              self.storage
            , self.__module_name
            , self.__module_experimental
        )
    def run(self):
        for flag in self.sync_packages_setting:
            self.flagSync = str(flag.data).lower() in ('1', 'true')

        if _count(self.install_packages_setting) or _count(self.remove_packages_setting):
            if self.flagSync:
                try:
                    subprocess.check_call(self.fulcmd, timeout=300)
                except Exception as exc:
                    logdata = {'msg': str(exc)}
                    log('E55', logdata)
                    return ApplierResult.failed('package', 'Packages helper failed')
                return ApplierResult.applied('package')
            else:
                try:
                    subprocess.Popen(self.fulcmd, close_fds=True)
                except Exception as exc:
                    logdata = {'msg': str(exc)}
                    log('E61', logdata)
                    return ApplierResult.failed('package', 'Packages helper could not start')
                result = ApplierResult.not_implemented('package')
                result.metadata['asynchronous'] = True
                return result
        return ApplierResult.skipped('package', 'No package operations configured')

    def apply(self):
        if self.__module_enabled:
            log('I23')
            log('D138')
            return self.run()
        else:
            log('D139')
            return ApplierResult.skipped('package')


class package_applier_user(DualContextApplier):
    __module_name = 'PackagesApplierUser'
    __module_experimental = False
    __module_enabled = True
    __install_key_name = 'Install'
    __remove_key_name = 'Remove'
    __sync_key_name = 'Sync'
    __hkcu_branch = 'Software\\BaseALT\\Policies\\Packages'

    def __init__(self, storage, username):
        self.storage = storage
        self.username = username
        self.fulcmd = []
        self.fulcmd.append('/usr/libexec/gpupdate/pkcon_runner')
        self.fulcmd.append('--user')
        self.fulcmd.append(self.username)
        self.fulcmd.append('--loglevel')
        logger = logging.getLogger()
        self.fulcmd.append(str(logger.level))

        install_branch = '{}\\{}%'.format(self.__hkcu_branch, self.__install_key_name)
        remove_branch = '{}\\{}%'.format(self.__hkcu_branch, self.__remove_key_name)
        sync_branch = '{}\\{}%'.format(self.__hkcu_branch, self.__sync_key_name)

        self.install_packages_setting = self.storage.filter_hkcu_entries(install_branch)
        self.remove_packages_setting = self.storage.filter_hkcu_entries(remove_branch)
        self.sync_packages_setting = self.storage.filter_hkcu_entries(sync_branch)
        self.flagSync = False

        self.__module_enabled = check_enabled(self.storage, self.__module_name, self.__module_experimental)

    def user_context_apply(self):
        '''
        There is no point to implement this behavior.
        '''
        pass

    def run(self):
        for flag in self.sync_packages_setting:
            if flag.data:
                self.flagSync = bool(int(flag.data))

        if _count(self.install_packages_setting) or _count(self.remove_packages_setting):
            if self.flagSync:
                try:
                    subprocess.check_call(self.fulcmd, timeout=300)
                except Exception as exc:
                    logdata = {'msg': str(exc)}
                    log('E60', logdata)
                    return ApplierResult.failed('package_user', 'Packages helper failed')
                return ApplierResult.applied('package_user')
            else:
                try:
                    subprocess.Popen(self.fulcmd, close_fds=True)
                except Exception as exc:
                    logdata = {'msg': str(exc)}
                    log('E62', logdata)
                    return ApplierResult.failed('package_user', 'Packages helper could not start')
                result = ApplierResult.not_implemented('package_user')
                result.metadata['asynchronous'] = True
                return result
        return ApplierResult.skipped('package_user', 'No package operations configured')

    def admin_context_apply(self):
        if self.__module_enabled:
            log('D140')
            return self.run()
        else:
            log('D141')
            return ApplierResult.skipped('package_user')
