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
import json
import tempfile
import unittest

from frontend.cups_applier import _build_printer_uri
from gpt.printers import json2printer, read_printers


class CupsEndpointTests(unittest.TestCase):
    def decode(self, item):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'Printers.xml'
            path.write_text('<Printers>' + item + '</Printers>', encoding='utf-8')
            return read_printers(str(path))[0]

    def test_raw_printer_uses_address_and_port_from_properties(self):
        printer = self.decode('<PortPrinter name="fixture"><Properties ipAddress="127.0.0.1" '
                              'portNumber="9" action="U" /></PortPrinter>')
        self.assertEqual(_build_printer_uri(printer), 'socket://127.0.0.1:9')

    def test_local_printer_preserves_an_explicit_device_scheme(self):
        for uri in ('file:/dev/null', 'ipp://server/printers/fixture', 'ipps://server/fixture',
                    'usb://vendor/device'):
            with self.subTest(uri=uri):
                printer = self.decode('<LocalPrinter name="fixture"><Properties path="' + uri +
                                      '" action="U" /></LocalPrinter>')
                self.assertEqual(_build_printer_uri(printer), uri)

    def test_legacy_address_and_unc_device_paths_remain_usable(self):
        printer = self.decode('<PortPrinter name="fixture" ipAddress="192.0.2.10">'
                              '<Properties action="U" /></PortPrinter>')
        self.assertEqual(_build_printer_uri(printer), 'socket://192.0.2.10')
        for family, expected in (('SharedPrinter', 'smb://server/fixture'),
                                 ('LocalPrinter', 'ipp://server/fixture')):
            with self.subTest(family=family):
                printer = self.decode('<' + family + ' name="fixture"><Properties '
                                      'path="\\\\server\\fixture" /></' + family + '>')
                self.assertEqual(_build_printer_uri(printer), expected)

    def test_missing_addresses_and_invalid_ports_are_not_published(self):
        for address, port in (('', '9'), ('127.0.0.1', '0'), ('127.0.0.1', '65536'),
                              ('127.0.0.1', 'invalid')):
            with self.subTest(address=address, port=port):
                printer = self.decode('<PortPrinter name="fixture"><Properties ipAddress="' +
                                      address + '" portNumber="' + port + '" /></PortPrinter>')
                with self.assertRaises(ValueError):
                    _build_printer_uri(printer)

    def test_ipv6_addresses_are_bracketed_for_an_explicit_port(self):
        printer = self.decode('<PortPrinter name="fixture"><Properties ipAddress="::1" '
                              'portNumber="9" /></PortPrinter>')
        self.assertEqual(_build_printer_uri(printer), 'socket://[::1]:9')

    def test_endpoint_metadata_survives_serialization_and_legacy_fields_are_optional(self):
        printer = self.decode('<PortPrinter name="fixture"><Properties ipAddress="127.0.0.1" '
                              'portNumber="9" action="R" /></PortPrinter>')
        fields = json.loads(printer.to_json())['printer']
        restored = json2printer(json.dumps(fields))
        self.assertEqual(_build_printer_uri(restored), 'socket://127.0.0.1:9')
        self.assertEqual(restored.action, 'R')
        fields.pop('port')
        fields.pop('action')
        restored = json2printer(json.dumps(fields))
        self.assertEqual(_build_printer_uri(restored), 'socket://127.0.0.1')
        self.assertEqual(restored.action, 'U')
