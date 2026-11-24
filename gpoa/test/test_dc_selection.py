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

from contextlib import ExitStack
from pathlib import Path
import tempfile
import ipaddress
import unittest
from unittest.mock import Mock, patch

from util.windows import smbcreds, SiteDomainScanner
from gpoa_lib.util.config import GPConfig


class ControllerSelectionTests(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.lp = Mock(configfile=None)
        self.lp.get.return_value = 'EXAMPLE.TEST'

        def options(obj, *args):
            obj.lp = self.lp

        stack.enter_context(patch('util.windows.smbopts.__init__', options))
        stack.enter_context(patch('util.windows.Credentials'))
        stack.enter_context(patch('util.windows.get_dc_hostname',
                                  return_value='auto.example.test'))
        self.lookup = stack.enter_context(patch('util.windows.lookup_dc', create=True))
        self.lookup.side_effect = lambda lp, server=None, **kw: {
            'server': server or 'auto.example.test', 'domain': 'example.test'}
        self.scanner = stack.enter_context(patch('util.windows.SiteDomainScanner'))
        self.scanner.return_value.select_site_servers.return_value = ['site.example.test']
        self.scanner.return_value.select_all_servers.return_value = ['outside.example.test']
        self.scanner.return_value.select_pdc_emulator_server.return_value = 'pdc.example.test'
        self.ads = stack.enter_context(patch('util.windows.samba.gpo.ADS_STRUCT'))
        self.ads.return_value.connect.return_value = True
        self.ads.return_value.get_gpo_list.return_value = []
        self.refresh = stack.enter_context(patch('util.windows.check_refresh_gpo_list'))
        stack.enter_context(patch('util.windows.extract_display_name_version', return_value={}))
        stack.enter_context(patch('util.windows.Dconf_registry'))
        stack.enter_context(patch.object(smbcreds, 'get_dconf_dict', return_value={}))
        stack.enter_context(patch('util.windows.check_scroll_enabled', return_value=True))
        stack.enter_context(patch('util.windows.log'))

    def attempted_servers(self):
        return [call.kwargs.get('server') for call in self.lookup.call_args_list]

    def test_preferred_controller_is_not_replaced_by_a_site_or_pdc(self):
        creds = smbcreds(dc_list=('first.example.test', 'second.example.test'))
        self.assertEqual(creds.get_domain(), 'example.test')
        self.assertEqual(creds.update_gpos('HOST$'), [])
        self.assertEqual(creds.update_gpos('fixture-user'), [])
        self.assertEqual(self.attempted_servers(), ['first.example.test'])
        self.assertEqual(creds.get_dc(), 'first.example.test')
        self.assertEqual([call.args[0] for call in self.ads.call_args_list],
                         ['first.example.test', 'first.example.test'])

    def test_unreachable_first_controller_uses_the_second_without_discovery(self):
        def lookup(lp, server=None, **kw):
            if server == 'first.example.test':
                raise TimeoutError('unreachable')
            return {'server': server, 'domain': 'example.test'}
        self.lookup.side_effect = lookup
        creds = smbcreds(dc_list=('first.example.test', 'second.example.test'))
        self.assertEqual(creds.update_gpos('HOST$'), [])
        self.assertEqual(creds.get_dc(), 'second.example.test')
        self.assertEqual(self.attempted_servers(),
                         ['first.example.test', 'second.example.test'])

    def test_default_fallback_discovers_site_controller_when_the_list_is_down(self):
        def lookup(lp, server=None, **kw):
            if server == 'first.example.test':
                raise OSError('unreachable')
            return {'server': server or 'auto.example.test', 'domain': 'example.test'}
        self.lookup.side_effect = lookup
        creds = smbcreds(dc_list=('first.example.test',))
        self.assertEqual(creds.update_gpos('HOST$'), [])
        self.assertEqual(creds.get_dc(), 'site.example.test')
        self.assertEqual(self.attempted_servers(),
                         ['first.example.test', None, 'site.example.test'])

    def test_no_fallback_never_discovers_or_tries_servers_outside_the_list(self):
        self.lookup.side_effect = TimeoutError('unreachable')
        with self.assertRaises(OSError):
            smbcreds(dc_list=('first.example.test', 'second.example.test'),
                     dc_fallback='none')
        self.assertEqual(self.attempted_servers(),
                         ['first.example.test', 'second.example.test'])
        self.ads.assert_not_called()

    def test_ldap_failure_switches_to_the_next_configured_controller(self):
        self.ads.return_value.connect.side_effect = [False, True]
        creds = smbcreds(dc_list=('first.example.test', 'second.example.test'),
                         dc_fallback='none')
        self.assertEqual(creds.update_gpos('HOST$'), [])
        self.assertEqual(creds.get_dc(), 'second.example.test')
        self.assertEqual([call.args[0] for call in self.ads.call_args_list],
                         ['first.example.test', 'second.example.test'])

    def test_sysvol_failure_retrieves_gpo_list_again_on_the_next_controller(self):
        self.refresh.side_effect = [OSError('share unavailable'), None]
        creds = smbcreds(dc_list=('first.example.test', 'second.example.test'),
                         dc_fallback='none')
        self.assertEqual(creds.update_gpos('HOST$'), [])
        self.assertEqual([call.args[0] for call in self.ads.call_args_list],
                         ['first.example.test', 'second.example.test'])
        self.assertEqual([call.args[0] for call in self.refresh.call_args_list],
                         ['first.example.test', 'second.example.test'])

    def test_no_controller_is_an_error_not_an_empty_successful_policy(self):
        self.ads.return_value.connect.return_value = False
        creds = smbcreds(dc_list=('first.example.test',), dc_fallback='none')
        with self.assertRaises(OSError):
            creds.update_gpos('HOST$')
        self.refresh.assert_not_called()
        self.assertEqual(self.attempted_servers(), ['first.example.test'])

    def test_without_configuration_automatic_site_selection_is_preserved(self):
        creds = smbcreds()
        self.assertEqual(creds.update_gpos('HOST$'), [])
        self.assertEqual(creds.get_dc(), 'site.example.test')
        self.assertEqual(self.attempted_servers(), [None, 'site.example.test'])

    def test_explicit_single_dc_is_not_overwritten(self):
        creds = smbcreds('first.example.test', dc_fallback='none')
        self.assertEqual(creds.update_gpos('HOST$'), [])
        self.assertEqual(creds.get_dc(), 'first.example.test')
        self.assertEqual(self.attempted_servers(), ['first.example.test'])

    def test_ldap_bootstrap_failure_tries_the_next_server(self):
        self.scanner.side_effect = [OSError('LDAP unavailable'),
                                   self.scanner.return_value]
        creds = smbcreds(dc_list=('first.example.test', 'second.example.test'),
                         dc_fallback='none')
        self.assertEqual(creds.update_gpos('HOST$'), [])
        self.assertEqual(creds.get_dc(), 'second.example.test')

    def test_discovery_budget_is_shared_and_failed_hosts_are_not_repeated(self):
        clock = [0.0]
        timeouts = []

        def lookup(lp, server=None, timeout=None):
            timeouts.append(timeout)
            clock[0] += timeout
            raise TimeoutError('unreachable')

        self.lookup.side_effect = lookup
        with patch.object(smbcreds, 'discovery_budget', 10), \
                patch('util.windows.time.monotonic', side_effect=lambda: clock[0]):
            with self.assertRaises(OSError):
                smbcreds(dc_list=('first.example.test', 'first.example.test',
                                   'second.example.test', 'third.example.test'))
        self.assertEqual(self.attempted_servers(),
                         ['first.example.test', 'second.example.test'])
        self.assertEqual(timeouts, [7, 3])

    def test_automatic_bootstrap_is_reused_when_site_controllers_are_down(self):
        def lookup(lp, server=None, **kw):
            if server == 'site.example.test':
                raise OSError('unreachable')
            return {'server': server or 'auto.example.test', 'domain': 'example.test'}

        self.lookup.side_effect = lookup
        creds = smbcreds()
        self.assertEqual(creds.update_gpos('HOST$'), [])
        self.assertEqual(creds.get_dc(), 'auto.example.test')
        self.assertEqual(self.attempted_servers(), [None, 'site.example.test'])


class ControllerBackendConfigTests(unittest.TestCase):
    def test_backend_uses_ini_list_and_fallback(self):
        from backend import backend_factory

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'gpupdate.ini'
            path.write_text('[gpoa]\nbackend=samba\n[samba]\n'
                            'dc-list=first.example.test,second.example.test\n'
                            'dc-fallback=none\n')
            config = GPConfig(str(path))
            with patch('backend.GPConfig', return_value=config), \
                    patch('backend.get_policy_uid'), \
                    patch('backend.smbcreds') as create, \
                    patch('backend.samba_backend') as backend:
                self.assertIs(backend_factory(None, 'HOST$', True), backend.return_value)
                create.assert_called_once_with(
                    None, dc_list=('first.example.test', 'second.example.test'),
                    dc_fallback='none')


class ControllerSiteTests(unittest.TestCase):
    def test_most_specific_matching_subnet_selects_the_site(self):
        scanner = SiteDomainScanner.__new__(SiteDomainScanner)
        with patch.object(scanner, 'get_ip_addresses', return_value=[
                ipaddress.ip_address('10.49.5.10'), ipaddress.ip_address('::1')]), \
                patch.object(scanner, 'get_ad_subnets_sites', return_value={
                    ipaddress.ip_network('10.0.0.0/8'): 'wide-site',
                    ipaddress.ip_network('10.49.5.0/24'): 'branch-site',
                    ipaddress.ip_network('2001:db8::/32'): 'ipv6-site'}), \
                patch.object(scanner, 'get_ad_site_servers',
                             return_value=['dc.branch.test']) as servers:
            self.assertEqual(scanner.select_site_servers(), ['dc.branch.test'])
            servers.assert_called_once_with('branch-site')
