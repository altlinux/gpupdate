#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2026 BaseALT Ltd.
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
from pathlib import Path
import re
import signal
import subprocess
import tempfile
from ...util.logging import log


CONTROL_TIMEOUT = 30
MAX_CONTROL_OUTPUT = 64 * 1024
MAX_CONTROL_ERROR = 4096
_SAVED_STATE = 'gpoa-control-state-v1'
CONTROL_FACILITIES_DIR = Path('/etc/control.d/facilities')


class ControlCommandError(RuntimeError):
    """Keep structured query failure details separate from backend diagnostics."""

    def __init__(self, detail, *, facility, action, returncode, timeout=None):
        super().__init__(detail)
        self.facility = facility
        self.action = action
        self.returncode = returncode
        self.timeout = timeout


class ControlUnavailableError(ControlCommandError):
    """A query failed because its facility is not registered on this host."""


def _missing_facility(name):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.+\-]{0,254}', name):
        return False
    try:
        (CONTROL_FACILITIES_DIR / name).lstat()
    except FileNotFoundError:
        return True
    except OSError:
        # A permission or filesystem failure is not proof of uninstallation.
        pass
    return False


def encode_control_state(value):
    try:
        int(value)
    except ValueError:
        return value
    return _SAVED_STATE, value


def decode_control_state(value):
    if (isinstance(value, (tuple, list)) and len(value) == 2 and
            value[0] == _SAVED_STATE and isinstance(value[1], str)):
        return True, value[1]
    return False, value


def control_diagnostic(name, operation, exc):
    if not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.+\-]{0,254}', name):
        return 'Control operation failed'
    reason = type(exc).__name__
    if isinstance(exc, ControlCommandError):
        reason = ('timed out after {} seconds'.format(exc.timeout) if exc.timeout is not None else
                  'failed (exit code {})'.format(exc.returncode))
    return 'Control {} {}: {}'.format(name, operation, reason)

def control_subst(preg_name):
    '''
    This is a workaround for control names which can't be used in
    PReg/ADMX files.
    '''
    control_triggers = {}
    control_triggers['dvd_rw-format'] = 'dvd+rw-format'
    control_triggers['dvd_rw-mediainfo'] = 'dvd+rw-mediainfo'
    control_triggers['dvd_rw-booktype'] = 'dvd+rw-booktype'

    result = preg_name
    if preg_name in control_triggers:
        result = control_triggers[preg_name]

    return result

class control:
    def __init__(self, name, value, *, private_diagnostics=False):
        if type(value) != int and type(value) != str:
            raise Exception('Unknown type of value for control')
        self.control_name = control_subst(name)
        self.control_value = value
        self.error = None
        self.private_diagnostics = private_diagnostics
        self.possible_values = self._query_control_values()
        if self.possible_values == None:
            raise Exception('Unable to query possible values')

    def _query_control_values(self):
        '''
        Query possible values from control in order to perform check of
        parameter passed to constructor.
        '''
        output, stderr = self._run_control('list')
        if stderr:
            raise ValueError('Unable to query control {}: {}'.format(self.control_name, stderr))
        if len(output) > MAX_CONTROL_OUTPUT:
            raise ValueError('Control {} state list exceeds the output limit'.format(self.control_name))
        values = output.decode('utf-8', errors='replace').splitlines()
        if not values or not values[0].split():
            raise ValueError('Control {} did not report any available states'.format(self.control_name))
        return values[0].split()

    def _run_control(self, action=None, *, timeout=None):
        command = ['/usr/sbin/control', self.control_name]
        if action is not None:
            command.append(action)
        timeout = CONTROL_TIMEOUT if timeout is None else timeout
        timed_out = False
        # File-backed capture avoids pipe deadlocks and unbounded memory use.
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            with subprocess.Popen(command, stdout=stdout, stderr=stderr, start_new_session=True) as proc:
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    # A control shell may be waiting for a facility script.
                    # Kill the owned group before reaping its leader.
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait()
                    timed_out = True
            stdout.seek(0)
            output = stdout.read(MAX_CONTROL_OUTPUT + 1)
            stderr.seek(0)
            raw_error = stderr.read(MAX_CONTROL_ERROR + 1)
        error = raw_error[:MAX_CONTROL_ERROR].decode('utf-8', errors='replace').strip()
        if len(raw_error) > MAX_CONTROL_ERROR:
            error += ' [truncated]'
        if timed_out:
            detail = 'control {} {} timed out after {} seconds'.format(
                self.control_name, action, timeout)
        elif proc.returncode != 0:
            detail = 'control {} {} failed (exit code {})'.format(self.control_name, action, proc.returncode)
        else:
            return output, error
        if error:
            detail += ': ' + error
        error_type = ControlCommandError
        if not timed_out and action in (None, 'list') and _missing_facility(self.control_name):
            error_type = ControlUnavailableError
        raise error_type(detail, facility=self.control_name, action=action,
                         returncode=proc.returncode, timeout=timeout if timed_out else None)

    def _map_control_status(self, int_status):
        '''
        Get control's string value by numeric index
        '''
        if not 0 <= int_status < len(self.possible_values):
            self.error = 'State index {} is out of range for control {} (available states: {})'.format(
                int_status, self.control_name, ', '.join(self.possible_values))
            logdata = {}
            logdata['control'] = self.control_name
            logdata['value from'] = self.possible_values
            logdata['by index'] = int_status
            if self.private_diagnostics:
                logdata = {'control': self.control_name}
            log('E41', logdata)
            return None

        return self.possible_values[int_status]

    def get_control_name(self):
        return self.control_name

    def get_control_status(self):
        '''
        Get current control value
        '''
        line = None

        popen_call = ['/usr/sbin/control', self.control_name]
        with subprocess.Popen(popen_call, stdout=subprocess.PIPE) as proc:
            line = proc.stdout.readline().decode('utf-8').rstrip('\n\r')
            proc.wait(timeout=30)

        return line

    def set_control_status(self):
        self.error = None
        if type(self.control_value) == int:
            status = self._map_control_status(self.control_value)
            if status == None:
                logdata = {}
                logdata['control'] = self.control_name
                logdata['impossible values'] = self.control_value
                if self.private_diagnostics:
                    logdata = {'control': self.control_name}
                log('E42', logdata)
                return False
        elif type(self.control_value) == str:
            if self.control_value not in self.possible_values:
                self.error = 'Unsupported state {!r} for control {} (available states: {})'.format(
                    self.control_value, self.control_name, ', '.join(self.possible_values))
                logdata = {}
                logdata['control'] = self.control_name
                logdata['impossible values'] = self.control_value
                if self.private_diagnostics:
                    self.error = 'Unsupported Control state'
                    logdata = {'control': self.control_name}
                log('E59', logdata)
                return False
            status = self.control_value
        logdata = {}
        logdata['control'] = self.control_name
        logdata['status'] = status
        if self.private_diagnostics:
            logdata = {'control': self.control_name}
        log('D68', logdata)

        try:
            self._run_control(status)
            return True
        except Exception as exc:
            self.error = (control_diagnostic(self.control_name, 'set', exc) if self.private_diagnostics else
                          str(exc) or type(exc).__name__)
            logdata = {}
            logdata['control'] = self.control_name
            logdata['status'] = status
            logdata['exc'] = exc
            if self.private_diagnostics:
                logdata = {'control': self.control_name, 'error_type': type(exc).__name__}
            log('E43', logdata)
            return False
