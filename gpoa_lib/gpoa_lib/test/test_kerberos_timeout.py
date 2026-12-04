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
import unittest

from gpoa_lib.util.kerberos import _wait_process


class KerberosTimeoutTests(unittest.TestCase):
    def test_timeout_kills_and_reaps_process(self):
        with subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']) as process:
            with self.assertRaises(subprocess.TimeoutExpired):
                _wait_process(process, 0.05)
            self.assertIsNotNone(process.poll())

    def test_cancellation_kills_and_reaps_process(self):
        with subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']) as process:
            with self.assertRaises(InterruptedError):
                _wait_process(process, 15, cancelled=lambda: True)
            self.assertIsNotNone(process.poll())
