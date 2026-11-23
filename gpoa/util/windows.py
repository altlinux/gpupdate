#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2020 BaseALT Ltd.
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


import ipaddress
import optparse
import os
import random
import re
from pathlib import Path
from typing import Optional

import ldb
import netifaces
from samba import NTSTATUSError
from samba.auth import system_session
from samba.credentials import Credentials
import samba.gpo

try:
    from samba import gpclass as samba_gp
    from samba.gpclass import check_refresh_gpo_list, get_dc_hostname
except ImportError:
    from samba.gp import gpclass as samba_gp
    from samba.gp.gpclass import get_dc_hostname, check_refresh_gpo_list, get_gpo_list

from samba.net import Net
from samba.netcmd.common import netcmd_get_domain_infos_via_cldap
from samba.samdb import SamDB
from storage.dconf_registry import Dconf_registry, extract_display_name_version, gpo_cache_key
from util.system import with_privileges

from storage import registry_factory

from .exceptions import GetGPOListFail
from .logging import log
from .samba import smbopts
from .samba_gpt import refresh_gpt_snapshots, relative_gpt_path
from .util import get_uid_by_username
from .windows_vars import get_kerberos_domain_info


class smbcreds (smbopts):
    strict_policy_retrieval = False

    def __init__(self, dc_fqdn=None):
        smbopts.__init__(self, 'GPO Applier')

        self.creds = Credentials()
        self.creds.guess(self.lp)
        self.creds.set_machine_account()

        self.set_dc(dc_fqdn)
        self.is_machine = True
        self.sDomain = SiteDomainScanner(self.creds, self.lp, self.selected_dc)
        self.dc_site_servers = self.sDomain.select_site_servers()
        self.all_servers = self.sDomain.select_all_servers()
        for element in self.dc_site_servers:
            if element in self.all_servers:
                self.all_servers.remove(element)
        self.pdc_emulator_server = self.sDomain.select_pdc_emulator_server()

    def get_dc(self):
        return self.selected_dc

    def set_dc(self, dc_fqdn):
        '''
        Force selection of the specified DC
        '''
        self.selected_dc = None

        try:
            if dc_fqdn is not None:
                logdata = {}
                logdata['user_dc'] = dc_fqdn
                log('D38', logdata)

                self.selected_dc = dc_fqdn
            else:
                self.selected_dc = get_dc_hostname(self.creds, self.lp)
        except Exception as exc:
            logdata = {}
            logdata['msg'] = str(exc)
            log('E10', logdata)
            raise exc

    def get_domain(self):
        '''
        Get current Active Directory domain name
        '''
        dns_domainname = None
        try:
            # Get CLDAP record about domain
            # Look and python/samba/netcmd/domain.py for more examples
            res = netcmd_get_domain_infos_via_cldap(self.lp, None, self.selected_dc)
            dns_domainname = res.dns_domain
            logdata = {'domain': dns_domainname}
            log('D18', logdata)
        except Exception as exc:
            log('E15')
            raise exc

        return dns_domainname

    def get_gpos(self, username):
        '''
        Get GPO list for the specified username for the specified DC
        hostname
        '''
        gpos = []
        dconf_dict = self.get_dconf_dict(username)

        if not self.is_machine and Dconf_registry.get_info('trust'):
            dconf_dict_machine = self.get_dconf_dict()
            allow_trust_user_policy = dconf_dict_machine.get(
                'Software/BaseALT/Policies/GPUpdate', {}).get(
                    'AllowTrustUserPolicy', False)
            allow_trust_user_policy_win =  dconf_dict_machine.get(
                'Software\\Policies\\Microsoft\\Windows\\System', {}).get(
                    'AllowX-ForestPolicy-and-RUP', False)
            if allow_trust_user_policy or allow_trust_user_policy_win:
                try:
                    info = with_privileges(username, get_kerberos_domain_info)
                    pdc_dns_name = info.get('pdc_dns_name')
                    if pdc_dns_name:
                        Dconf_registry.set_info('pdc_dns_name', pdc_dns_name)
                        if '@' in username:
                            user_part, domain_part = username.rsplit('@', 1)
                            pdc_parts = pdc_dns_name.lower().split('.')
                            domain_parts = domain_part.lower().split('.')
                            if pdc_parts[-len(domain_parts):] == domain_parts:
                                username = user_part
                        gpos = get_gpo_list(pdc_dns_name, self.creds, self.lp, username)
                        logdata = {'username': username}
                        log('I12', logdata)
                        self.process_gpos(gpos, username, dconf_dict)
                        return gpos
                    if self.strict_policy_retrieval:
                        raise OSError('No controller for trusted-domain policy')
                except Exception as exc:
                    log('D278', {'exc': str(exc)})
                    if self.strict_policy_retrieval:
                        raise
                    return []

        try:
            log('I15')
            log('D48')
            ads = samba.gpo.ADS_STRUCT(self.selected_dc, self.lp, self.creds)
            if ads.connect():
                log('D47')
                gpos = ads.get_gpo_list(username)
                logdata = {'username': username}
                log('I1', logdata)
                self.process_gpos(gpos, username, dconf_dict)
            elif self.strict_policy_retrieval:
                raise OSError('Cannot connect to the policy controller')

        except Exception as exc:
            if self.selected_dc != self.pdc_emulator_server:
                raise GetGPOListFail(exc)
            logdata = {'username': username, 'dc': self.selected_dc, 'exc': exc}
            log('E17', logdata)
            if self.strict_policy_retrieval:
                raise

        return gpos

    def get_dconf_dict(self, username=None):
        """
        Retrieve dconf dictionary either for the machine itself
        or for a specific user depending on the given username
        """
        if username is None:
            return Dconf_registry.get_dictionary_from_dconf_file_db(save_dconf_db=True)
        elif Dconf_registry.get_info('machine_name') == username:
            dconf_dict = Dconf_registry.get_dictionary_from_dconf_file_db(save_dconf_db=True)
            self.is_machine = True
        else:
            dconf_dict = Dconf_registry.get_dictionary_from_dconf_file_db(get_uid_by_username(username), save_dconf_db=True)
            self.is_machine = False
        return dconf_dict


    def process_gpos(self, gpos, username, dconf_dict):
        """
        Process GPO objects and update their file_sys_path if cached version is valid
        """
        dict_gpo_name_version = extract_display_name_version(dconf_dict, username)
        if self.strict_policy_retrieval:
            self._strict_cache = dict_gpo_name_version
            return  # Keep the SYSVOL path for verified reuse or a fresh download.
        for gpo in gpos:
            # These setters are taken from libgpo/pygpo.c
            cached_info = dict_gpo_name_version.get(gpo_cache_key(gpo.name), {})

            # Check if GPO version matches and cached path exists
            if cached_info.get('version') == str(getattr(gpo, 'version', None)):
                if cached_info.get('correct_path') and Path(cached_info['correct_path']).is_dir():
                    gpo.file_sys_path = ''
                    logdata = {
                        'gpo_name': gpo.display_name,
                        'gpo_uuid': gpo.name,
                        'file_sys_path_cache': True
                    }
                    log('I11', logdata)
                    continue
            # Default log if no cache hit
            logdata = {
                'gpo_name': gpo.display_name,
                'gpo_uuid': gpo.name,
                'file_sys_path': gpo.file_sys_path
            }
            log('I2', logdata)

    def _refresh_gpos(self, server, gpos):
        if not self.strict_policy_retrieval:
            check_refresh_gpo_list(server, self.lp, self.creds, gpos)
            return
        requests = []
        verified = getattr(self, '_strict_gpts', {})
        for gpo in gpos:
            if not gpo.file_sys_path:
                if gpo.name != 'Local Policy':
                    raise ValueError('Policy has no usable SYSVOL source')
                continue
            relative = relative_gpt_path(samba_gp, gpo.file_sys_path)
            version = int(gpo.version)
            path = verified.get((relative, version))
            cached = ({'version': str(version), 'correct_path': path} if path else
                      self._strict_cache.get(gpo_cache_key(gpo.name), {}))
            requests.append((relative, version, cached))
        self._strict_gpts = verified | refresh_gpt_snapshots(
            samba_gp, server, self.lp, self.creds, requests)

    def strict_gpt_path(self, gpo):
        if not gpo.file_sys_path:
            return None
        relative = relative_gpt_path(samba_gp, gpo.file_sys_path)
        return self._strict_gpts[relative, int(gpo.version)]

    def update_gpos(self, username):

        list_selected_dc = set()



        if self.dc_site_servers:
            self.selected_dc = self.dc_site_servers.pop()

        self.all_servers = [dc for dc in self.all_servers if dc != self.selected_dc]
        list_selected_dc.add(self.selected_dc)

        try:
            gpos = self.get_gpos(username)

        except GetGPOListFail:
            self.selected_dc = self.pdc_emulator_server
            gpos = self.get_gpos(username)

        while list_selected_dc:
            logdata = {}
            logdata['username'] = username
            logdata['dc'] = self.selected_dc
            try:
                log('D49', logdata)
                if not self.is_machine and Dconf_registry.get_info('trust'):
                    self._refresh_gpos(Dconf_registry.get_info('pdc_dns_name'), gpos)
                else:
                    self._refresh_gpos(self.selected_dc, gpos)
                log('D50', logdata)
                list_selected_dc.clear()
            except NTSTATUSError as smb_exc:
                logdata['smb_exc'] = str(smb_exc)
                if not check_scroll_enabled():
                    if self.pdc_emulator_server and self.selected_dc != self.pdc_emulator_server:
                        self.selected_dc = self.pdc_emulator_server
                        logdata['action'] = 'Selected pdc'
                        logdata['pdc'] = self.selected_dc
                        log('W11', logdata)
                    else:
                        log('F1', logdata)
                        raise smb_exc
                else:
                    if self.dc_site_servers:
                        self.selected_dc = self.dc_site_servers.pop()
                    elif self.all_servers:
                        self.selected_dc = self.all_servers.pop()
                    else:
                        self.selected_dc = self.pdc_emulator_server


                    if self.selected_dc not in list_selected_dc:
                        logdata['action'] = 'Search another dc'
                        logdata['another_dc'] = self.selected_dc
                        log('W11', logdata)
                        list_selected_dc.add(self.selected_dc)
                    else:
                        log('F1', logdata)
                        raise smb_exc
            except Exception as exc:
                logdata['exc'] = str(exc)
                log('F1', logdata)
                raise exc
        return gpos


class SiteDomainScanner:
    def __init__(self, smbcreds, lp, dc):
        self.samdb = SamDB(url='ldap://{}'.format(dc), session_info=system_session(), credentials=smbcreds, lp=lp)
        Dconf_registry.set_info('samdb', self.samdb)
        self.pdc_emulator = self._search_pdc_emulator()

    @staticmethod
    def _get_ldb_single_message_attr(ldb_message, attr_name, encoding='utf8'):
        if attr_name in ldb_message:
            return ldb_message[attr_name][0].decode(encoding)
        else:
            return None

    @staticmethod
    def _get_ldb_single_result_attr(ldb_result, attr_name, encoding='utf8'):
        if len(ldb_result) == 1 and attr_name in ldb_result[0]:
            return ldb_result[0][attr_name][0].decode(encoding)
        else:
            return None

    def _get_server_hostname(self, ds_service_name):
        ds_service_name_dn = ldb.Dn(self.samdb, ds_service_name)
        server_dn = ds_service_name_dn.parent()
        res = self.samdb.search(server_dn, scope=ldb.SCOPE_BASE)
        return self._get_ldb_single_result_attr(res, 'dNSHostName')

    def _search_pdc_emulator(self):
        res = self.samdb.search(self.samdb.domain_dn(), scope=ldb.SCOPE_BASE)
        pdc_settings_object = self._get_ldb_single_result_attr(res, 'fSMORoleOwner')
        return self._get_server_hostname(pdc_settings_object)

    def get_ip_addresses(self):
        interface_list = netifaces.interfaces()
        addresses = []
        for iface in interface_list:
            address_entry = netifaces.ifaddresses(iface)
            if netifaces.AF_INET in address_entry:
                addresses.extend(ipaddress.ip_address(ipv4_address_entry['addr']) for ipv4_address_entry in address_entry[netifaces.AF_INET])
            if netifaces.AF_INET6 in address_entry:
                addresses.extend(ipaddress.ip_address(ipv6_address_entry['addr']) for ipv6_address_entry in address_entry[netifaces.AF_INET6])
        return addresses

    def get_ad_subnets_sites(self):
        subnet_dn = ldb.Dn(self.samdb, "CN=Subnets,CN=Sites")
        config_dn = self.samdb.get_config_basedn()
        subnet_dn.add_base(config_dn)
        res = self.samdb.search(subnet_dn, ldb.SCOPE_ONELEVEL, expression='objectClass=subnet', attrs=['cn', 'siteObject'])
        subnets = {ipaddress.ip_network(self._get_ldb_single_message_attr(msg, 'cn')): self._get_ldb_single_message_attr(msg, 'siteObject') for msg in res}
        return subnets

    def get_ad_site_servers(self, site):
        servers_dn = ldb.Dn(self.samdb, "CN=Servers")
        site_dn = ldb.Dn(self.samdb, site)
        servers_dn.add_base(site_dn)
        res = self.samdb.search(servers_dn, ldb.SCOPE_ONELEVEL, expression='objectClass=server', attrs=['dNSHostName'])
        servers = [self._get_ldb_single_message_attr(msg, 'dNSHostName') for msg in res]
        random.shuffle(servers)
        return servers

    def get_ad_all_servers(self):
        sites_dn = ldb.Dn(self.samdb, "CN=Sites")
        config_dn = self.samdb.get_config_basedn()
        sites_dn.add_base(config_dn)
        res = self.samdb.search(sites_dn, ldb.SCOPE_SUBTREE, expression='objectClass=server', attrs=['dNSHostName'])
        servers = [self._get_ldb_single_message_attr(msg, 'dNSHostName') for msg in res]
        random.shuffle(servers)
        return servers

    def check_ip_in_subnets(self, ip_addresses, subnets_sites):
        return next((subnets_sites[subnet] for subnet in subnets_sites.keys()
                     if any(ip_address in subnet for ip_address in ip_addresses)), None)

    def select_site_servers(self):
        try:
            ip_addresses = self.get_ip_addresses()
            subnets_sites = self.get_ad_subnets_sites()

            our_site = self.check_ip_in_subnets(ip_addresses, subnets_sites)

            servers = []
            if our_site:
                servers = self.get_ad_site_servers(our_site)
            random.shuffle(servers)
            return servers
        except Exception as exc:
            log('D279', {'exc': str(exc)})
            return []

    def select_all_servers(self):
        try:
            servers = self.get_ad_all_servers()
            random.shuffle(servers)
            return servers
        except Exception as exc:
            log('D280', {'exc': str(exc)})
            return []

    def select_pdc_emulator_server(self):
        return self.pdc_emulator

def check_scroll_enabled():
    storage = registry_factory()
    enable_scroll = '/Software/BaseALT/Policies/GPUpdate/ScrollSysvolDC'
    entry = storage.get_hklm_entry(enable_scroll)
    if entry and entry.data:
        try:
            return bool(int(entry.data))
        except (ValueError, TypeError):
            pass
    return False
