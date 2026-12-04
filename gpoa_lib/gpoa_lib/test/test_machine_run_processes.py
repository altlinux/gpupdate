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

import subprocess
import sys
from unittest import TestCase


class MachineRunProcessTest(TestCase):
    def test_signal_resistant_command_group_is_stopped_before_cache_cleanup(self):
        code = r'''
import ctypes, os, signal, sys, tempfile, threading, time
from pathlib import Path
from unittest.mock import patch
from gpoa_lib.util import machine_run
ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)
with tempfile.TemporaryDirectory() as directory:
    pids = Path(directory) / 'pids'
    child_code = """
import os, signal, subprocess, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
descendant = subprocess.Popen([sys.executable, '-c', 'import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)'])
open(sys.argv[1], 'w').write(str(os.getpid()) + ' ' + str(descendant.pid))
time.sleep(30)
"""
    def cancel():
        deadline = time.monotonic() + 5
        while not pids.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        time.sleep(.1)
        os.kill(os.getpid(), signal.SIGTERM)
    thread = threading.Thread(target=cancel)
    thread.start()
    def cleanup(cache):
        for pid in map(int, pids.read_text().split()):
            try:
                state = Path('/proc', str(pid), 'stat').read_text().split(') ')[1].split()[0]
            except FileNotFoundError:
                continue
            assert state == 'Z', (pid, state)
    with patch.object(machine_run, 'machine_kinit', return_value=True), patch.object(machine_run, '_destroy_cache', side_effect=cleanup):
        assert machine_run.run([sys.executable, '-c', child_code, str(pids)], 'samba', directory) == 143
    thread.join()
    for pid in map(int, pids.read_text().split()):
        try:
            os.waitpid(pid, 0)
        except ChildProcessError:
            pass
'''
        subprocess.run([sys.executable, '-B', '-c', code], check=True, timeout=15)
