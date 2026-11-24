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
import unittest
from unittest.mock import Mock, call, patch

from gpoa_lib.util import sid


class AccountSidTests(unittest.TestCase):
    def test_qualified_names_reach_sssd_without_an_added_domain(self):
        expected = 'S-1-5-21-1-2-3-1007'
        for username in (r'EXAMPLE\user', r'example.test\user', 'login@example.test'):
            with self.subTest(username=username), \
                    patch.object(sid.pysss_nss_idmap, 'getsidbyname') as lookup, \
                    patch.object(sid.subprocess, 'check_output') as wbinfo:
                lookup.side_effect = lambda name: (
                    {username: {'sid': expected}} if name == username else {})
                wbinfo.side_effect = subprocess.CalledProcessError(1, 'wbinfo')
                self.assertEqual(sid.get_sid('example.test', username), expected)
                lookup.assert_called_once_with(username)
                wbinfo.assert_not_called()

    def test_wbinfo_resolution_does_not_infer_trust_from_the_lookup_path(self):
        expected = 'S-1-5-21-1-2-3-1007'
        observer = Mock()
        with patch.object(sid, '_trust_info_callback', observer), \
                patch.object(sid.pysss_nss_idmap, 'getsidbyname', return_value={}), \
                patch.object(sid.subprocess, 'check_output') as wbinfo:
            wbinfo.side_effect = [
                subprocess.CalledProcessError(1, 'wbinfo'),
                (expected + ' SID_USER (1)\n').encode(),
            ]
            self.assertEqual(sid.get_sid('example.test', 'user'), expected)
            observer.assert_not_called()
            self.assertEqual(wbinfo.call_args_list, [
                call(['wbinfo', '-n', r'EXAMPLE.TEST\user'],
                     stderr=subprocess.STDOUT, timeout=10),
                call(['wbinfo', '-n', 'user'],
                     stderr=subprocess.STDOUT, timeout=10),
            ])

    def test_sssd_unavailability_does_not_block_winbind_resolution(self):
        expected = 'S-1-5-21-1-2-3-1007'
        with patch.object(sid.pysss_nss_idmap, 'getsidbyname',
                          side_effect=OSError('SSSD is unavailable')), \
                patch.object(sid.subprocess, 'check_output',
                             return_value=(expected + ' SID_USER (1)\n').encode()) as wbinfo:
            self.assertEqual(sid.get_sid('example.test', r'EXAMPLE\user'), expected)
            wbinfo.assert_called_once_with(
                ['wbinfo', '-n', r'EXAMPLE\user'], stderr=subprocess.STDOUT, timeout=10)

    def test_failed_qualified_name_is_not_retried_as_the_same_wbinfo_request(self):
        with patch.object(sid.pysss_nss_idmap, 'getsidbyname', return_value={}), \
                patch.object(sid.subprocess, 'check_output',
                             side_effect=subprocess.CalledProcessError(1, 'wbinfo')) as wbinfo, \
                patch.object(sid, 'log'):
            self.assertEqual(sid.get_sid('example.test', r'EXAMPLE\missing'),
                             r'local-EXAMPLE\missing')
            wbinfo.assert_called_once_with(
                ['wbinfo', '-n', r'EXAMPLE\missing'], stderr=subprocess.STDOUT, timeout=10)

    def test_short_user_and_machine_names_keep_the_existing_domain_qualification(self):
        expected = 'S-1-5-21-1-2-3-1007'
        for username in ('user', 'HOST$'):
            with self.subTest(username=username), \
                    patch.object(sid.pysss_nss_idmap, 'getsidbyname') as lookup, \
                    patch.object(sid.subprocess, 'check_output') as wbinfo:
                qualified = 'EXAMPLE.TEST\\' + username
                lookup.return_value = {qualified: {'sid': expected}}
                self.assertEqual(sid.get_sid('example.test', username), expected)
                lookup.assert_called_once_with(qualified)
                wbinfo.assert_not_called()
