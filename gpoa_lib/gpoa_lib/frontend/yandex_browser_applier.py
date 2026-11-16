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

import json
import os

from ..util.logging import log
from ..util.util import is_machine_name
from ..util.browser_policy import browser_policy_values, is_json_object, saved_json_value
from ..util.atomic_files import publish_files

from .applier_frontend import applier_frontend, check_enabled
from ..applier_result import ApplierResult, ItemStatus, STATUS_APPLIED, STATUS_PARTIAL, RESULT_SUCCESS, RESULT_FAILED


class yandex_browser_applier(applier_frontend):
    __module_name = 'YandexBrowserApplier'
    __module_enabled = True
    __module_experimental = False
    __registry_branch = 'Software/Policies/YandexBrowser'
    __managed_policies_path = '/etc/opt/yandex/browser/policies/managed'
    __recommended_policies_path = '/etc/opt/yandex/browser/policies/recommended'

    def __init__(self, storage, username, *, execution_context=None):
        self.storage = storage
        self.username = username
        self._is_machine_name = is_machine_name(self.username)
        self.yandex_keys = self.storage.filter_hklm_entries(self.__registry_branch)

        self.policies_json = {}
        self.original_policies = {}

        self.__module_enabled = check_enabled(
              self.storage
            , self.__module_name
            , self.__module_experimental
            , execution_context=execution_context
        )

    def machine_apply(self):
        '''
        Apply machine settings.
        '''

        destfile = os.path.join(self.__managed_policies_path, 'policies.json')

        destfilerec = os.path.join(self.__recommended_policies_path, 'policies.json')
        managed = {key: value for key, value in self.policies_json.items() if key != 'Recommended'}
        original = getattr(self, 'original_policies', {})
        restored = {key: value for key, value in original.items() if key != 'Recommended'}
        restored.update(browser_policy_values(managed))
        recommended = dict(original.get('Recommended', {}))
        recommended.update(browser_policy_values(self.policies_json.get('Recommended', {})))
        prepared = {destfile: json.dumps(restored).encode('utf-8'),
                    destfilerec: json.dumps(recommended).encode('utf-8')}
        publish_files(prepared)
        log('D185', {'destfile': destfile, 'destfilerec': destfilerec})


    def apply(self):
        if self.__module_enabled:
            log('I28')
            log('D183')
            items = []
            try:
                self.create_dict(self.yandex_keys)
                self.machine_apply()
                items.append(ItemStatus(key='managed/policies.json', action='create', result=RESULT_SUCCESS))
                items.append(ItemStatus(key='recommended/policies.json', action='create', result=RESULT_SUCCESS))
            except Exception as exc:
                items.append(ItemStatus(key='policies.json', action='create', result=RESULT_FAILED, detail=str(exc)))
            failed = sum(1 for i in items if i.result == RESULT_FAILED)
            status = STATUS_PARTIAL if failed else STATUS_APPLIED
            return ApplierResult(name='yandex_browser', status=status, items=items)
        else:
            log('D184')
            return ApplierResult.skipped('yandex_browser')

    def get_valuename_typeint(self):
        '''
        Numeric registry values from Yandex ADMX and Linux policy documentation.
        '''
        valuename_typeint = (['DefaultPageSaveSettings',
                            'DefaultUploadSetting',
                            'YandexAutoLaunchMode',
                            'SafeSitesFilterBehavior',
                            'RestoreOnStartup',
                            'RestoreOnStartup_recommended',
                            'DefaultClipboardSetting',
                            'DefaultCookiesSetting',
                            'DefaultFileSystemReadGuardSetting',
                            'DefaultFileSystemWriteGuardSetting',
                            'DefaultGeolocationSetting',
                            'DefaultImagesSetting',
                            'DefaultJavaScriptJitSetting',
                            'DefaultJavaScriptSetting',
                            'DefaultLocalFontsSetting',
                            'DefaultNotificationsSetting',
                            'DefaultPopupsSetting',
                            'DefaultSensorsSetting',
                            'DefaultSerialGuardSetting',
                            'DefaultWebBluetoothGuardSetting',
                            'DefaultWebHidGuardSetting',
                            'DefaultWebUsbGuardSetting',
                            'DefaultWindowManagementSetting',
                            'YandexUserFeedbackMode',
                            'TurboSettings',
                            'SidePanelMode',
                            'BrowserSwitcherParsingMode',
                            'YandexPowerSavingMode',
                            'ChromeVariations',
                            'DeveloperToolsAvailability',
                            'DownloadRestrictions',
                            'NetworkPredictionOptions',
                            'DownloadRestrictions_recommended',
                            'NetworkPredictionOptions_recommended',
                            'PasswordProtectionWarningTrigger',
                            'IncognitoModeAvailability',
                            'DefaultPrintingSettings',
                            'DefaultPluginsSetting',
                            'SafeBrowsingProtectionLevel',
                            'SafeBrowsingProtectionLevel_recommended',
                            'DiskCacheSize',
                            'YandexLoginAllowedDomainsForceLogoutMaxDelay',
                            'BrowserSwitcherDelay',
                            'PolicyRefreshRate',
                            'CloudReportingUploadFrequency',
                            'YandexClipboardMaxImageSize',
                            'YandexClipboardMaxTextSize',
                            'MaxConnectionsPerProxy',
                            'IntranetRedirectBehavior',
                            'ImportFrom'])
        return valuename_typeint


    def get_boolean(self,data):
        if data in ['0', 'false', None, 'none', 0]:
            return False
        if data in ['1', 'true', 1]:
            return True
    def get_parts(self, hivekeyname):
        '''
        Parse registry path string and leave key parameters
        '''
        parts = hivekeyname.replace(self.__registry_branch, '').split('/')
        return parts


    def create_dict(self, yandex_keys):
        '''
        Collect dictionaries from registry keys into a general dictionary
        '''
        counts = {}
        originals = {}
        #getting the list of keys to read as an integer
        valuename_typeint = self.get_valuename_typeint()
        for it_data in yandex_keys:
            branch = counts
            try:
                if type(it_data.data) is bytes:
                    it_data.data = it_data.data.decode(encoding='utf-16').replace('\x00','')
                parts = self.get_parts(it_data.hive_key)
                #creating a nested dictionary from elements
                saved, original = saved_json_value(it_data.data)
                if saved:
                    branch = originals
                    for part in parts[:-1]:
                        branch = branch.setdefault(part, {})
                    branch[parts[-1]] = original
                    continue
                for part in parts[:-1]:
                    branch = branch.setdefault(part, {})
                #dictionary key value initialization
                if it_data.type == 4:
                    if it_data.valuename in valuename_typeint:
                        branch[parts[-1]] = int(it_data.data)
                    else:
                        branch[parts[-1]] = self.get_boolean(it_data.data)
                else:
                    if is_json_object(it_data.data):
                        branch[parts[-1]] = it_data.data
                    elif it_data.data[0] == '[' and it_data.data[-1] == ']':
                        try:
                            branch[parts[-1]] = json.loads(str(it_data.data))
                        except Exception as exc:
                            log('D325', {'data': it_data.data, 'exc': str(exc)})
                            branch[parts[-1]] = str(it_data.data).replace('\\', '/')
                    else:
                        branch[parts[-1]] = str(it_data.data).replace('\\', '/')

            except Exception as exc:
                logdata = {'Exception': exc, 'keyname': it_data.keyname}
                log('D178', logdata)
        self.original_policies = originals.get('', {})
        try:
            self.policies_json = counts['']
        except Exception as exc:
            log('D326', {'exc': str(exc)})
            self.policies_json = {}
