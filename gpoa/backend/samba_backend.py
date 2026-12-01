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

import os
import sys
from pathlib import Path

# Facility to determine GPTs for user
try:
    from samba.gpclass import check_safe_path
except ImportError:
    from samba.gp.gpclass import check_safe_path

from gpt.gpo_dconf_mapping import GpoInfoDconf
from gpt.gpt import get_local_gpt, gpt
from gpoa_lib.storage.branch_filter import BranchFilterError
from storage import registry_factory
from storage.dconf_registry import Dconf_registry, gpo_cache_key
from util.kerberos import machine_kdestroy, machine_kinit
from util.logging import log
from util.sid import get_sid
from util.util import get_machine_name, get_uid_by_username

from .applier_backend import applier_backend


class samba_backend(applier_backend):
    strict_policy_retrieval = False
    __user_policy_mode_key = '/SOFTWARE/Policies/Microsoft/Windows/System/UserPolicyMode'
    __user_policy_mode_key_win = '/Software/Policies/Microsoft/Windows/System/UserPolicyMode'

    def __init__(self, sambacreds, username, domain, is_machine):
        self.cache_path = '/var/cache/gpupdate/creds/krb5cc_{}'.format(os.getpid())
        self.__kinit_successful = False
        self.__kinit_successful = machine_kinit(self.cache_path)
        if not self.__kinit_successful:
            raise Exception('kinit is not successful')
        self.storage = registry_factory()
        self.storage.set_info('domain', domain)
        machine_name = get_machine_name()
        machine_sid = get_sid(domain, machine_name, is_machine)
        self.storage.set_info('machine_name', machine_name)
        self.storage.set_info('machine_sid', machine_sid)

        # User SID to work with HKCU hive
        self.username = username
        self._is_machine = is_machine
        if is_machine:
            self.sid = machine_sid
        else:
            self.sid = get_sid(self.storage.get_info('domain'), self.username)

        # Samba objects - LoadParm() and CredentialsOptions()
        self.sambacreds = sambacreds

        self.cache_dir = self.sambacreds.get_cache_dir()
        self.gpo_cache_part ='gpo_cache'
        self._cached = False
        self.storage.set_info('cache_dir', os.path.join(self.cache_dir, self.gpo_cache_part))
        logdata = {'cachedir': self.cache_dir}
        log('D7', logdata)

    def __del__(self):
        if not sys.is_finalizing():
            try:
                self.close()
            except Exception:
                pass

    def close(self):
        if getattr(self, '_samba_backend__kinit_successful', False):
            self.__kinit_successful = False
            machine_kdestroy(self.cache_path)

    def get_policy_mode(self):
        '''
        Get UserPolicyMode parameter value in order to determine if it
        is possible to work with user's part of GPT. This value is
        checked only if working for user's SID.
        '''
        upm_key = self.storage.get_key_value(self.__user_policy_mode_key)
        upm_win_key = self.storage.get_key_value(self.__user_policy_mode_key_win)
        upm = upm_key if upm_key else upm_win_key
        if upm:
            upm = int(upm)
            if upm < 0 or upm > 2:
                upm = 0
        else:
            upm = 0

        return upm

    def retrieve_and_store(self):
        '''
        Retrieve settings and strore it in a database
        '''
        try:
            if self._is_machine:
                Dconf_registry.get_dictionary_from_dconf_file_db(
                    save_dconf_db=True)
            else:
                uid = get_uid_by_username(self.username)
                Dconf_registry.get_dictionary_from_dconf_file_db(
                    uid, save_dconf_db=True)
        except Exception as e:
            logdata = {'msg': str(e)}
            log('E72', logdata)

        # Get policies for machine at first.
        machine_gpts = []
        try:
            machine_gpts = self._get_gpts()
        except Exception as exc:
            log('F2')
            raise exc

        if self._is_machine:
            for gptobj in machine_gpts:
                try:
                    if self.strict_policy_retrieval:
                        gptobj.merge_machine(strict=True)
                    else:
                        gptobj.merge_machine()
                except BranchFilterError:
                    raise
                except Exception as exc:
                    logdata = {}
                    logdata['msg'] = str(exc)
                    log('E26', logdata)
                    if self.strict_policy_retrieval:
                        raise

        # Load user GPT values in case user's name specified
        else:
            user_gpts = []
            try:
                credentials = getattr(self, 'sambacreds', None)
                machine_dc = getattr(credentials, 'selected_dc', None)
                user_gpts = self._get_gpts(self.username)
                retries = 0
                while self.strict_policy_retrieval and machine_dc != getattr(credentials, 'selected_dc', None):
                    retries += 1
                    if retries > 32:
                        raise ValueError('Cannot obtain consistent loopback policy chains')
                    machine_gpts = self._get_gpts()
                    machine_dc = getattr(credentials, 'selected_dc', None)
                    user_gpts = self._get_gpts(self.username)
            except Exception as exc:
                log('F3')
                raise exc

            # Merge user settings if UserPolicyMode set accordingly
            # and user settings (for HKCU) are exist.
            policy_mode = self.get_policy_mode()
            logdata = {'mode': upm2str(policy_mode)}
            log('D152', logdata)

            for gptobj in effective_user_gpts(user_gpts, machine_gpts, policy_mode):
                try:
                    if self.strict_policy_retrieval:
                        gptobj.merge_user(strict=True)
                    else:
                        gptobj.merge_user()
                except BranchFilterError:
                    raise
                except Exception as exc:
                    log('E27', {'msg': str(exc)})
                    if self.strict_policy_retrieval:
                        raise

    def _check_sysvol_present(self, gpo):
        '''
        Check if there is SYSVOL path for GPO assigned
        '''
        self._cached = False
        if not gpo.file_sys_path:
            # GPO named "Local Policy" has no entry by its nature so
            # no reason to print warning.
            if gpo_cache_key(gpo.name) in self.storage._dict_gpo_name_version_cache:
                cached_info = self.storage._dict_gpo_name_version_cache.get(gpo_cache_key(gpo.name), {})
                cached_path = cached_info.get('correct_path')
                if cached_path and Path(cached_path).exists():
                    gpo.file_sys_path = cached_path
                    self._cached = True
                    return True
            elif 'Local Policy' != gpo.name:
                logdata = {'gponame': gpo.name}
                log('W4', logdata)
            return False
        return True

    def _get_gpts(self, username=None):
        gpts = []
        user_target = username is not None and not self._is_machine
        if not username:
            username = get_machine_name()
        log('I11', {'username': username})
        log('D45', {'username': username})
        # util.windows.smbcreds
        self.sambacreds.strict_policy_retrieval = self.strict_policy_retrieval
        if user_target:
            gpos = self.sambacreds.update_gpos(username, account_sid=self.sid)
        else:
            gpos = self.sambacreds.update_gpos(username)
        log('I12')
        log('D46')
        for gpo in gpos:
            if self.strict_policy_retrieval:
                gpt_abspath = (self.sambacreds.strict_gpt_path(gpo)
                               if getattr(gpo, 'file_sys_path', None) else None)
            elif self._check_sysvol_present(gpo):
                if self._cached:
                    gpt_abspath = gpo.file_sys_path
                    log('D211', {'sysvol_path': gpo.file_sys_path, 'gpo_name': gpo.display_name})
                else:
                    path = check_safe_path(gpo.file_sys_path).upper()
                    slogdata = {'sysvol_path': gpo.file_sys_path, 'gpo_name': gpo.display_name, 'gpo_path': path}
                    log('D30', slogdata)
                    gpt_abspath = os.path.join(self.cache_dir, self.gpo_cache_part, path)
            else:
                gpt_abspath = None
            if gpt_abspath:
                info = GpoInfoDconf(gpo)
                remote = getattr(gpo, 'file_sys_path', None)
                sysvol = check_safe_path(remote).casefold() if type(remote) is str and remote.startswith('\\\\') else None
                if sysvol is not None:
                    origin = sysvol.split('/', 1)[0].rstrip('.')
                    if origin != str(info.cache_source or '').casefold().rstrip('.'):
                        info.policy_origin = origin
                if self._is_machine:
                    obj = gpt(gpt_abspath, None, info)
                else:
                    obj = gpt(gpt_abspath, self.username, info)
                # The verified SYSVOL path contains the GPO's domain, unlike
                # cache_source, which retains its historical Machine-domain use.
                if sysvol is not None:
                    obj.sysvol_identity = sysvol
                obj.set_name(gpo.display_name)
                gpts.append(obj)
            else:
                if 'Local Policy' == gpo.name:
                    local = get_local_gpt()
                    if not self._is_machine:
                        local.username = self.username
                    gpts.append(local)
                elif self.strict_policy_retrieval:
                    raise ValueError('Policy has no usable source')

        return gpts

def effective_user_gpts(user_gpts, machine_gpts, mode):
    chain = (list(user_gpts) if mode < 2 else []) + (list(machine_gpts) if mode > 0 else [])
    # Keep the later occurrence, not the earlier one. Registry precedence is
    # unchanged from processing both, without running identical GPP items twice.
    seen, result = set(), []
    versions = {}
    for policy in reversed(chain):
        info = getattr(policy, 'gpo_info', None)
        name, source = getattr(info, 'name', None), getattr(info, 'cache_source', None)
        identity = (source, name) if type(name) is str and type(source) is str else policy.path
        sysvol = getattr(policy, 'sysvol_identity', None)
        if type(sysvol) is str:
            identity = ('sysvol', sysvol)
        version = getattr(info, 'version', None)
        if identity in versions and versions[identity] != version:
            raise ValueError('Conflicting GPO versions in loopback policy chains')
        versions[identity] = version
        if identity not in seen:
            result.append(policy)
            seen.add(identity)
    return list(reversed(result))


def upm2str(upm_num):
    '''
    Translate UserPolicyMode to string.
    '''
    result = 'Not configured'

    if upm_num in [1, '1']:
        result = 'Merge'

    if upm_num in [2, '2']:
        result = 'Replace'

    return result
