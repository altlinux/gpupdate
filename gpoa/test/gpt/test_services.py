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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

from pathlib import Path
import tempfile
import unittest

from gpt.services import read_services


class ServicesReaderTests(unittest.TestCase):
    def test_reads_service_actions_and_context_without_applying_them(self):
        xml = '''<NTServices>
          <NTService name="start" userContext="0" disabled="0">
            <Properties serviceName="fixture.service" serviceAction="START" />
          </NTService>
          <NTService name="stop" userContext="0" disabled="0">
            <Properties serviceName="fixture.service" serviceAction="STOP" />
          </NTService>
          <NTService name="restart" userContext="1" disabled="0">
            <Properties serviceName="fixture.service" serviceAction="RESTART" />
          </NTService>
          <NTService name="unchanged" userContext="1" disabled="1">
            <Properties serviceName="fixture.service" serviceAction="NOCHANGE" />
          </NTService>
        </NTServices>'''
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'Services.xml'
            path.write_text(xml, encoding='utf-8')
            items = read_services(str(path))
        self.assertEqual([item.serviceaction for item in items],
                         ['START', 'STOP', 'RESTART', 'NOCHANGE'])
        self.assertEqual([item.unit for item in items], ['start', 'stop', 'restart', 'unchanged'])
        self.assertEqual([item.servname for item in items], ['fixture.service'] * 4)
        self.assertEqual([item.is_usercontext() for item in items], [False, False, True, True])
        self.assertEqual([item.disabled for item in items], [False, False, False, True])
