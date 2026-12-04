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

import time

from gpoa_lib.util.timing import TimedExecution


def test_timedexecution_records_elapsed_time():
    with TimedExecution('test') as t:
        time.sleep(0.01)

    assert t.name == 'test'
    assert t.elapsed > 0.0
    assert t.elapsed < 1.0
    assert round(t.elapsed, 3)
