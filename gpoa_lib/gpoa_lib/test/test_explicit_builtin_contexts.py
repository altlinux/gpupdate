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

"""Each adapted constructor retains policy gates and accepts explicit intent."""

import importlib
import unittest
from unittest.mock import patch

from gpoa_lib import ExecutionContext, StorageAdapter


CASES = {
    'control': ('Software/BaseALT/Policies/Control', {'Flag': '1'}, False),
    'systemd': ('Software/BaseALT/Policies/SystemdUnits', {'Flag': '1'}, False),
    'chromium': ('Software/Policies/Google/Chrome', {'Flag': '1'}, True),
    'firefox': ('Software/Policies/Mozilla/Firefox', {'Flag': '1'}, True),
    'thunderbird': ('Software/Policies/Mozilla/Thunderbird',
                    {'Flag': '1'}, True),
    'yandex_browser': ('Software/Policies/YandexBrowser', {'Flag': '1'}, True),
    'kde': ('Software/BaseALT/Policies/KDE', {'Flag': '1'}, False),
    'polkit': ('Software/BaseALT/Policies/Polkit', {'Flag': 'Yes'}, False),
    'gsettings': ('Software/BaseALT/Policies/gsettings', {'Flag': '1'}, True),
    'firewall': ('SOFTWARE/Policies/Microsoft/WindowsFirewall/DomainProfile',
                 {'EnableFirewall': '1'}, False),
}


class ExplicitBuiltinContextTests(unittest.TestCase):
    def test_adapted_constructors_keep_both_activation_contracts(self):
        for name, (branch, values, extra) in CASES.items():
            with self.subTest(name=name):
                module = importlib.import_module(
                    'gpoa_lib.frontend.' + name + '_applier')
                cls = getattr(module, name + '_applier')
                prefix = '_' + cls.__name__
                flag = getattr(cls, prefix + '__module_name')
                storage = StorageAdapter.from_dict({
                    branch: values,
                    'Software/BaseALT/Policies/GPUpdate': {flag: '0'}})
                args = (storage, None) if extra else (storage,)
                with patch('gpoa_lib.frontend.gsettings_applier.'
                           'system_gsettings'):
                    policy = cls(*args)
                    explicit = cls(
                        *args, execution_context=ExecutionContext('explicit'))
                self.assertFalse(getattr(policy, prefix + '__module_enabled'))
                self.assertTrue(getattr(explicit, prefix + '__module_enabled'))
