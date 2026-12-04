#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2024 BaseALT Ltd.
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
import logging
from pathlib import Path
import subprocess
import sys
import time

try:
    import dbus
except ImportError:
    dbus = None

from .logging import configure_cli_logging, log
from .users import is_root


_DBUS_TIMEOUT_SECONDS = 600.0
_WORKER_TIMEOUT = 124
_TIMEOUT_MESSAGE = 'Timed out waiting for oddjob; policy application may continue'
_ODDJOB_WORKER = '''
import sys
sys.path.insert(0, sys.argv[1])
from gpoa_lib.util.dbus import _run_oddjob_worker
sys.exit(_run_oddjob_worker())
'''


class dbus_runner:
    '''
    Runs GPOA via D-Bus supplying username (if specified). This is needed
    to trigger gpoa for user running in sysadmin context.
    '''

    def __init__(self, username=None, force=False):
        self.username = username
        self.force = force

    def run(self):
        deadline = time.monotonic() + _DBUS_TIMEOUT_SECONDS
        command = [sys.executable, '-I', '-B', '-c', _ODDJOB_WORKER,
                   str(Path(__file__).resolve().parents[2])]
        request = json.dumps([self.username, self.force, deadline, logging.getLogger().level])
        # A D-Bus reply timeout does not bound connection setup, introspection,
        # or service discovery. Supervise a separate client for the whole call.
        try:
            reply = subprocess.run(command, input=request, stdout=subprocess.PIPE, text=True,
                                   timeout=max(0.001, deadline - time.monotonic()), check=False)
        except subprocess.TimeoutExpired:
            raise TimeoutError(_TIMEOUT_MESSAGE) from None
        if reply.returncode == _WORKER_TIMEOUT:
            raise TimeoutError(_TIMEOUT_MESSAGE)
        if reply.returncode:
            raise OSError('Could not obtain an oddjob reply; policy application may continue')
        return print_dbus_result(json.loads(reply.stdout))


def _call_oddjob(system_bus, username, force, deadline):
    basealt = 'ru.basealt.oddjob_gpupdate'
    service = basealt
    try:
        log('D900', {'bus_name': service})
        system_bus.get_object(service, '/')
    except dbus.exceptions.DBusException as exc:
        if exc.get_dbus_name() != 'org.freedesktop.DBus.Error.ServiceUnknown':
            raise
        service = 'com.redhat.oddjob_gpupdate'
        log('W902', {'origin_bus_name': basealt, 'bus_name': service})
        system_bus.get_object(service, '/')

    signature, arguments = None, []
    if username and is_root():
        # The named-user method is restricted to root by the oddjob ACL.
        method, signature, arguments, error_code = 'gpupdatefor', 's', [username], 'E23'
    elif username:
        method, error_code = 'gpupdate_force' if force else 'gpupdate', 'E21'
    else:
        method, error_code = 'gpupdate_computer_force' if force else 'gpupdate_computer', 'E22'
    if username:
        log('D6', {'username': username})
    else:
        log('D11')
    # dbus-python takes seconds, unlike the libdbus C API.
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Oddjob D-Bus request deadline expired before dispatch')
    try:
        return system_bus.call_blocking(service, '/', service, method, signature, arguments,
                                        timeout=min(remaining, _DBUS_TIMEOUT_SECONDS))
    except dbus.exceptions.DBusException as exc:
        log(error_code, {'error': str(exc)})
        raise


def _run_oddjob_worker():
    # Stdout is exclusively the typed reply; diagnostics belong on stderr.
    configure_cli_logging()
    username, force, deadline, level = json.load(sys.stdin)
    logging.getLogger().setLevel(level)
    try:
        if dbus is None:
            raise RuntimeError('dbus-python is unavailable')
        system_bus = dbus.SystemBus(private=True)
        if not is_oddjobd_gpupdate_accessible(system_bus):
            log('W3')
            return 1
        result = _call_oddjob(system_bus, username, force, deadline)
        if not isinstance(result, (list, tuple)) or not result:
            raise ValueError('Invalid oddjob reply')
        print(json.dumps([int(result[0]), *(str(line) if line else '' for line in result[1:])]))
        return 0
    except Exception as exc:
        log('E84', {'error': str(exc)})
        if isinstance(exc, TimeoutError) or (
                dbus is not None and isinstance(exc, dbus.exceptions.DBusException) and
                exc.get_dbus_name() in ('org.freedesktop.DBus.Error.NoReply',
                                        'org.freedesktop.DBus.Error.Timeout')):
            return _WORKER_TIMEOUT
        return 1


def start_gpupdate_user():
    '''
    Make gpupdate-user.service "runtime-enabled" and start it. This
    function is needed in order to perform user service start in case
    pam_systemd.so is not present in PAM stack.
    '''
    unit_name = 'gpupdate-user.service'
    session_bus = dbus.SessionBus()

    systemd_user_bus = session_bus.get_object(
        'org.freedesktop.systemd1', '/org/freedesktop/systemd1')

    systemd_user_interface = dbus.Interface(
        systemd_user_bus, dbus_interface='org.freedesktop.systemd1.Manager')

    gpupdate_user_unit = systemd_user_interface.GetUnit(dbus.String(unit_name))
    job = systemd_user_interface.StartUnit(unit_name, 'replace')
    #job = manager.StartTransientUnit('noname', 'replace', properties, [])


def is_oddjobd_gpupdate_accessible(system_bus=None):
    if dbus is None:
        return False
    oddjobd_accessible = False

    try:
        if system_bus is None:
            system_bus = dbus.SystemBus()

        systemd_bus = system_bus.get_object(
            'org.freedesktop.systemd1', '/org/freedesktop/systemd1')

        systemd_interface = dbus.Interface(systemd_bus, 'org.freedesktop.systemd1.Manager')
        oddjobd_unit = systemd_interface.GetUnit(dbus.String('oddjobd.service'))

        oddjobd_proxy = system_bus.get_object('org.freedesktop.systemd1', str(oddjobd_unit))

        oddjobd_properties = dbus.Interface(oddjobd_proxy,
            dbus_interface='org.freedesktop.DBus.Properties')

        # Check if oddjobd service is running
        oddjobd_state = oddjobd_properties.Get('org.freedesktop.systemd1.Unit', 'ActiveState')

        # Check if oddjobd_gpupdate is accesssible
        try:
            oddjobd_gpupdate = system_bus.get_object('ru.basealt.oddjob_gpupdate', '/')
            oddjobd_upupdate_interface = dbus.Interface(oddjobd_gpupdate, 'ru.basealt.oddjob_gpupdate')
        except dbus.exceptions.DBusException as exc:
            if exc.get_dbus_name() != 'org.freedesktop.DBus.Error.ServiceUnknown':
                raise
            oddjobd_gpupdate = system_bus.get_object('com.redhat.oddjob_gpupdate', '/')
            oddjobd_upupdate_interface = dbus.Interface(oddjobd_gpupdate, 'com.redhat.oddjob_gpupdate')

        if oddjobd_state == 'active':
            oddjobd_accessible = True
    except Exception as exc:
        log('D300', {'exc': str(exc)})

    return oddjobd_accessible


def print_dbus_result(result):
    '''
    Print lines returned by oddjobd (called via D-Bus) to stdout.
    '''
    if not isinstance(result, (tuple, list)) or not result:
        raise ValueError('Invalid oddjob reply')
    exitcode = int(result[0])
    message = result[1:]
    logdata = {'retcode': exitcode}
    log('D12', logdata)

    for line in message:
        if line: print(str(line))
    return exitcode


class dbus_session:
    def __init__(self):
        try:
            self.session_bus = dbus.SessionBus()
            self.session_dbus = self.session_bus.get_object('org.freedesktop.DBus', '/org/freedesktop/DBus')
            self.session_iface = dbus.Interface(self.session_dbus, 'org.freedesktop.DBus')
        except dbus.exceptions.DBusException as exc:
            logdata = {'error': str(exc)}
            log('E31', logdata)
            raise exc

    def get_connection_pid(self, connection):
        pid = -1
        try:
            pid = self.session_iface.GetConnectionUnixProcessID(connection)
            log('D57', {"pid": pid})
        except dbus.exceptions.DBusException as exc:
            if exc.get_dbus_name() != 'org.freedesktop.DBus.Error.NameHasNoOwner':
                logdata = {'error': str(exc)}
                log('E32', logdata)
                raise exc
            log('D58', {'connection': connection})
        return int(pid)
