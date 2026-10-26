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

import unittest
from unittest.mock import patch

from gpoa_lib.util.util import get_machine_name
from gpoa_lib.util.windows_vars import WindowsVarExpander, expand_windows_var


class WindowsComputerNameTests(unittest.TestCase):
    def setUp(self):
        WindowsVarExpander._build_map.cache_clear()
        self.addCleanup(WindowsVarExpander._build_map.cache_clear)
        for target, kwargs in (
                ('gpoa_lib.util.util.smbopts', {}),
                ('gpoa_lib.util.windows_vars.get_kerberos_domain_info',
                 {'return_value': {'pdc_dns_name': 'dc.example.test'}}),
                ('gpoa_lib.util.windows_vars.xdg_get_desktop', {'return_value': '/fixture/Desktop'}),
                ('gpoa_lib.util.windows_vars.get_homedir', {'return_value': '/fixture/home'}),
                ('gpoa_lib.util.windows_vars.get_sid', {'return_value': 'fixture-sid'})):
            replacement = patch(target, **kwargs)
            value = replacement.start()
            self.addCleanup(replacement.stop)
            if target.endswith('.smbopts'):
                self.samba_options = value.return_value

    def test_computer_macro_uses_host_name_without_changing_account_identity(self):
        self.samba_options.get_machine_name.return_value = 'CLIENT42$'
        for username in (None, 'fixture-user'):
            with self.subTest(username=username):
                self.assertEqual(expand_windows_var('%COMPUTERNAME%', username), 'CLIENT42')
                source = r'\\%DOMAINNAME%\sysvol\%DOMAINNAME%\computers\%CoMpUtErNaMe%\payload.txt'
                self.assertEqual(expand_windows_var(source, username),
                                 r'\\example.test\sysvol\example.test\computers\CLIENT42\payload.txt')
        self.assertEqual(get_machine_name(), 'CLIENT42$')

    def test_only_the_terminal_account_suffix_is_removed(self):
        for account_name, expected in (('CLIENT42', 'CLIENT42'), ('CL$IENT42$', 'CL$IENT42')):
            with self.subTest(account_name=account_name):
                WindowsVarExpander._build_map.cache_clear()
                self.samba_options.get_machine_name.return_value = account_name
                self.assertEqual(expand_windows_var('%COMPUTERNAME%'), expected)
                self.assertEqual(get_machine_name(), account_name)
