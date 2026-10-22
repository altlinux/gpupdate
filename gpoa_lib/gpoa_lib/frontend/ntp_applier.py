#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2020 BaseALT Ltd.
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



from enum import Enum
import subprocess

from ..util.logging import log

from .applier_frontend import applier_frontend, check_enabled
from ..applier_result import ApplierResult, ItemStatus, STATUS_APPLIED, STATUS_PARTIAL, RESULT_SUCCESS, RESULT_FAILED
from ..execution_context import policy_context
from ..storage.storage_adapter import StorageAdapter
from ..storage.policy_source import normalize_path
import re
import shutil


PARAMETERS = 'Software/Policies/Microsoft/W32time/Parameters'
CLIENT = 'Software/Policies/Microsoft/W32time/TimeProviders/NtpClient'
SERVER = 'Software/Policies/Microsoft/W32time/TimeProviders/NtpServer'
EXPLICIT_BRANCHES = (PARAMETERS, CLIENT, SERVER)


def prepare_explicit_data(data):
    """Validate the bounded operations the existing NTP writer can consume.

    Client Enabled starts/stops the already configured client. The existing
    writer consumes a new NtpServer address only in the server-enable branch.
    Do not silently accept address assignments it would otherwise ignore.
    """
    if not isinstance(data, dict):
        raise ValueError('NTP input must be a section dictionary')
    allowed = {path.casefold(): path for path in
               (PARAMETERS + '/Type', PARAMETERS + '/NtpServer',
                CLIENT + '/Enabled', SERVER + '/Enabled')}
    gates = {'software/basealt/policies/gpupdate/ntpapplier',
             'software/basealt/policies/gpupdate/globalexperimental'}
    result, seen = {}, set()
    for section, values in data.items():
        if not isinstance(values, dict):
            raise ValueError('NTP sections must contain dictionaries')
        section = normalize_path(section)
        for leaf, value in values.items():
            if not isinstance(leaf, str) or not leaf or '/' in leaf or '\\' in leaf:
                raise ValueError('Invalid NTP value name')
            key = normalize_path(section + '/' + leaf).casefold()
            if key in gates:
                continue
            if key not in allowed or key in seen:
                raise ValueError('Unknown or ambiguous NTP assignment: ' + key)
            seen.add(key)
            branch, _, name = allowed[key].rpartition('/')
            result.setdefault(branch, {})[name] = value
    if result.get(PARAMETERS, {}).get('Type') != 'NTP':
        raise ValueError('Explicit NTP requires Type=NTP')
    selected = [branch for branch in (CLIENT, SERVER) if branch in result]
    if len(selected) != 1:
        raise ValueError('Select exactly one NtpClient or NtpServer Enabled operation')
    enabled = result[selected[0]]['Enabled']
    if type(enabled) not in (str, int) or str(enabled) not in ('0', '1'):
        raise ValueError('NTP Enabled must be integer/string 0 or 1')
    address = result[PARAMETERS].get('NtpServer')
    if selected[0] == SERVER and str(enabled) == '1':
        if (not isinstance(address, str) or not re.fullmatch(
                r'[A-Za-z0-9_\[\]:.][A-Za-z0-9_\[\]:.\-]*,(?:0x[0-9A-Fa-f]+|[0-9]+)', address)):
            raise ValueError('NtpServer requires one server,flags address for this operation')
    elif 'NtpServer' in result[PARAMETERS]:
        raise ValueError('The selected NTP operation does not consume NtpServer')
    return result


class NTPServerType(Enum):
    NTP = 'NTP'


class ntp_applier(applier_frontend):
    __module_name = 'NTPApplier'
    __module_experimental = True
    __module_enabled = False

    __ntp_branch = 'Software\\Policies\\Microsoft\\W32time\\Parameters'
    __ntp_client_branch = 'Software\\Policies\\Microsoft\\W32time\\TimeProviders\\NtpClient'
    __ntp_server_branch = 'Software\\Policies\\Microsoft\\W32time\\TimeProviders\\NtpServer'

    __ntp_key_address = 'NtpServer'
    __ntp_key_type = 'Type'
    __ntp_key_client_enabled = 'Enabled'
    __ntp_key_server_enabled = 'Enabled'

    __chrony_config = '/etc/chrony.conf'

    def __init__(self, storage, *, execution_context=None):
        self.execution_context = policy_context(execution_context)
        if self.execution_context.is_explicit:
            storage = StorageAdapter.from_dict(prepare_explicit_data(storage.get_dict()))
            enabled_server = storage.get_entry(SERVER + '/Enabled')
            self._check_explicit_tools(
                None if enabled_server is None else str(enabled_server.data) == '1')
        self.storage = storage

        self.ntp_server_address_key = '{}\\{}'.format(self.__ntp_branch, self.__ntp_key_address)
        self.ntp_server_type = '{}\\{}'.format(self.__ntp_branch, self.__ntp_key_type)
        self.ntp_client_enabled = '{}\\{}'.format(self.__ntp_client_branch, self.__ntp_key_client_enabled)
        self.ntp_server_enabled = '{}\\{}'.format(self.__ntp_server_branch, self.__ntp_key_server_enabled)

        self.__module_enabled = check_enabled(
              self.storage
            , self.__module_name
            , self.__module_experimental
            , execution_context=self.execution_context
        )

    @staticmethod
    def _check_explicit_tools(server_enabled):
        commands = ['/usr/bin/systemctl']
        if server_enabled is not None:
            commands += ['/usr/sbin/control']
        if server_enabled:
            commands += ['/usr/bin/chronyc']
        for command in commands:
            if shutil.which(command) is None:
                raise FileNotFoundError('Required NTP command is unavailable: ' + command)

    def _command(self, command, timeout):
        with subprocess.Popen(command) as proc:
            code = proc.wait(timeout=timeout)
        if self.execution_context.is_explicit and code != 0:
            raise RuntimeError('NTP command failed: {} (exit {})'.format(command[0], code))

    def _chrony_as_client(self):
        self._set_chrony_role('client')

    def _chrony_as_server(self):
        self._set_chrony_role('server')

    def _set_chrony_role(self, role):
        self._command(['/usr/sbin/control', 'chrony', role], 15)
        if self.execution_context.is_explicit:
            # Some control helpers only update chrony.conf or mask a failed
            # restart. Apply the role to an active daemon ourselves; disabling
            # server access must not start a previously stopped client.
            self._command(['/usr/bin/systemctl', 'try-restart', 'chronyd'], 30)

    def _ensure_chrony_source(self, server):
        command = ['/usr/bin/chronyc', 'add', 'server', server]
        result = subprocess.run(command, capture_output=True, text=True, timeout=15,
                                check=False)
        # chronyc exits 1 for protocol errors; only an already present source is
        # an acceptable result of this idempotent operation, not other failures.
        already_present = (result.returncode == 1 and
                           result.stdout.split(None, 1)[:1] == ['511'])
        if result.returncode != 0 and not already_present:
            detail = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError('NTP source addition failed (exit {}): {}'.format(
                result.returncode, detail))
        self._command(['/usr/bin/chronyc', 'online', server], 15)

    def _start_chrony_client(self, server=None):
        srv = None
        if server:
            srv = server.data.rpartition(',')[0]
            logdata = {'srv': srv}
            log('D122', logdata)

        start_command = ['/usr/bin/systemctl', 'start', 'chronyd']
        chrony_set_server = ['/usr/bin/chronyc', 'add', 'server', srv]
        chrony_disconnect_all = ['/usr/bin/chronyc', 'offline']
        chrony_connect = ['/usr/bin/chronyc', 'online', srv]

        log('D123')

        self._command(start_command, 30)

        if srv:
            logdata = {'srv': srv}
            log('D124', logdata)

            if self.execution_context.is_explicit:
                # Do not disconnect unrelated, already working time sources.
                self._ensure_chrony_source(srv)
                return

            self._command(chrony_disconnect_all, 15)

            self._command(chrony_set_server, 15)

            self._command(chrony_connect, 15)

    def _stop_chrony_client(self):
        stop_command = ['/usr/bin/systemctl', 'stop', 'chronyd']
        log('D125')
        self._command(stop_command, 30)

    def run(self):
        server_type = self.storage.get_hklm_entry(self.ntp_server_type)
        server_address = self.storage.get_hklm_entry(self.ntp_server_address_key)
        ntp_server_enabled = self.storage.get_hklm_entry(self.ntp_server_enabled)
        ntp_client_enabled = self.storage.get_hklm_entry(self.ntp_client_enabled)

        if server_type and server_type.data:
            if NTPServerType.NTP.value != server_type.data:
                logdata = {'server_type': server_type}
                log('W10', logdata)
            else:
                log('D126')
                if ntp_server_enabled:
                    if '1' == str(ntp_server_enabled.data) and server_address:
                        log('D127')
                        if self.execution_context.is_explicit:
                            # A role restart drops sources added only at runtime.
                            # Add/activate the requested source after that restart.
                            self._chrony_as_server()
                        self._start_chrony_client(server_address)
                        if not self.execution_context.is_explicit:
                            self._chrony_as_server()
                    elif '0' == str(ntp_server_enabled.data):
                        log('D128')
                        self._chrony_as_client()
                    else:
                        log('D129')

                elif ntp_client_enabled:
                    if '1' == str(ntp_client_enabled.data):
                        log('D130')
                        self._start_chrony_client()
                    elif '0' == str(ntp_client_enabled.data):
                        log('D131')
                        self._stop_chrony_client()
                    else:
                        log('D132')

    def apply(self):
        if self.__module_enabled:
            log('I30')
            log('D121')
            items = []
            try:
                self.run()
                items.append(ItemStatus(key='chrony', action='set', result=RESULT_SUCCESS))
            except Exception as exc:
                items.append(ItemStatus(key='chrony', action='set', result=RESULT_FAILED, detail=str(exc)))
            failed = sum(1 for i in items if i.result == RESULT_FAILED)
            status = STATUS_PARTIAL if failed else STATUS_APPLIED
            return ApplierResult(name='ntp', status=status, items=items)
        else:
            log('D133')
            return ApplierResult.skipped('ntp')
