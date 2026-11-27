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
import time
from dataclasses import dataclass
from functools import partial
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
    from samba.gpclass import check_refresh_gpo_list, get_dc_hostname, get_gpo_list
except ImportError:
    from samba.gp import gpclass as samba_gp
    from samba.gp.gpclass import get_dc_hostname, check_refresh_gpo_list, get_gpo_list

from samba.net import Net
from samba.netcmd.common import netcmd_get_domain_infos_via_cldap
from samba.samdb import SamDB
from storage.dconf_registry import Dconf_registry, extract_display_name_version, gpo_cache_key
from util.system import with_privileges

from storage import registry_factory

from .ad_identity import AccountIdentityError, account_domain_sid, resolve_account
from .exceptions import GetGPOListFail
from .logging import log
from .samba import smbopts
from .samba_gpt import StaleGptError, refresh_gpt_snapshots, relative_gpt_path
from .sid import get_sid
from .trusted_gpo_list import get_trusted_user_gpos
from .util import get_uid_by_username
from .windows_vars import get_kerberos_domain_info
from gpoa_lib.util.dc_lookup import lookup_dc


@dataclass(frozen=True)
class _GpoResult:
    """A chain and its source; no source means trusted policy is explicitly disabled."""

    gpos: list
    server: Optional[str]
    trusted: bool = False


class smbcreds (smbopts):
    strict_policy_retrieval = False
    discovery_budget = 60.0
    controller_timeout = 7.0

    def __init__(self, dc_fqdn=None, *, dc_list=(), dc_fallback='auto'):
        if dc_fqdn and dc_list:
            raise ValueError('Specify either dc or dc_list')
        if dc_fallback not in ('auto', 'none'):
            raise ValueError('dc_fallback must be auto or none')
        if dc_fallback == 'none' and not (dc_fqdn or dc_list):
            raise ValueError('Disabling DC discovery requires a configured controller')
        smbopts.__init__(self, 'GPO Applier')

        self.creds = Credentials()
        self.creds.guess(self.lp)
        self.creds.set_machine_account()

        self.is_machine = True
        servers = (dc_fqdn,) if dc_fqdn else tuple(dc_list)
        self._pending_dcs = [(server, 'config') for server in dict.fromkeys(servers)]
        self._dc_fallback = dc_fallback
        self._failed_dcs = set()
        self._ready_dcs = {}
        self._automatic_lookup_done = False
        self._automatic_candidates_loaded = False
        self._lookup_remaining = self.discovery_budget
        self.dc_site_servers = []
        self.all_servers = []
        self.pdc_emulator_server = None
        self._advance_controller()

    def get_dc(self):
        return self.selected_dc

    def set_dc(self, dc_fqdn):
        """Select an explicit controller without allowing site replacement."""
        if dc_fqdn:
            self._pending_dcs.insert(0, (dc_fqdn, 'config'))
        self._advance_controller()

    def _lookup_controller(self, server=None):
        if self._lookup_remaining <= 0:
            raise TimeoutError('DC discovery budget exhausted')
        timeout = (min(self.controller_timeout, self._lookup_remaining)
                   if server else self._lookup_remaining)
        started = time.monotonic()
        try:
            return lookup_dc(self.lp, server=server, timeout=timeout)
        finally:
            self._lookup_remaining -= time.monotonic() - started

    def _load_automatic_candidates(self, scanner, bootstrap=None):
        """Site servers precede the bootstrap DC; other sites require ScrollSysvolDC."""
        self._automatic_candidates_loaded = True
        self.dc_site_servers = scanner.select_site_servers()
        self.pdc_emulator_server = scanner.select_pdc_emulator_server()
        self.all_servers = scanner.select_all_servers() if check_scroll_enabled() else []
        candidates = [(server, 'site') for server in self.dc_site_servers]
        if bootstrap:
            candidates.append((bootstrap, 'domain'))
        candidates.extend((server, 'domain') for server in self.all_servers)
        if self.pdc_emulator_server:
            candidates.append((self.pdc_emulator_server, 'pdc'))
        seen = set()
        for server, source in candidates:
            if not server:
                continue
            identity = server.rstrip('.').casefold()
            if identity not in seen:
                seen.add(identity)
                self._pending_dcs.append((server, source))

    def _advance_controller(self):
        while True:
            if not self._pending_dcs:
                if self._dc_fallback == 'none' or self._lookup_remaining <= 0:
                    raise OSError('No available configured DC; DC discovery is disabled '
                                  'or its time budget is exhausted')
                if not self._automatic_lookup_done:
                    self._automatic_lookup_done = True
                    log('D337', {'remaining': round(self._lookup_remaining, 3)})
                    info = self._lookup_controller()
                    server = info['server']
                    self._pending_dcs.append((server, 'domain'))
                    self._ready_dcs[server.rstrip('.').casefold()] = (info, None)
                elif not self._automatic_candidates_loaded and hasattr(self, 'sDomain'):
                    self._load_automatic_candidates(self.sDomain)
                    continue
                else:
                    raise OSError('No available domain controller')
            server, source = self._pending_dcs.pop(0)
            identity = server.rstrip('.').casefold()
            if identity in self._failed_dcs:
                continue
            started = time.monotonic()
            try:
                info, scanner = self._ready_dcs.get(identity, (None, None))
                if info is None:
                    info = self._lookup_controller(server)
                if scanner is None:
                    scanner = SiteDomainScanner(self.creds, self.lp, server)
                self._ready_dcs[identity] = (info, scanner)
                self.sDomain = scanner
                if source == 'domain' and not self._automatic_candidates_loaded:
                    self._load_automatic_candidates(scanner, bootstrap=server)
                    continue
                self.selected_dc = server
                self._domain_info = info
                Dconf_registry.set_info('samdb', scanner.samdb)
                if source == 'config':
                    log('D38', {'user_dc': server})
                log('D335', {'dc': server, 'source': source,
                             'elapsed': round(time.monotonic() - started, 3)})
                return
            except Exception as exc:
                self._failed_dcs.add(identity)
                log('D336', {'dc': server, 'source': source,
                             'error_type': type(exc).__name__,
                             'elapsed': round(time.monotonic() - started, 3)})

    def get_domain(self):
        '''
        Get current Active Directory domain name
        '''
        dns_domainname = None
        try:
            # Get CLDAP record about domain
            # Look and python/samba/netcmd/domain.py for more examples
            dns_domainname = self._domain_info['domain']
            logdata = {'domain': dns_domainname}
            log('D18', logdata)
        except Exception as exc:
            log('E15')
            raise exc

        return dns_domainname

    def get_gpos(self, username, *, account_sid=None):
        """Return a GPO list while keeping the original NSS identity intact."""
        return self._get_gpo_result(username, account_sid=account_sid).gpos

    def _get_gpo_result(self, username, *, account_sid=None):
        '''
        Get GPO list for the specified username for the specified DC
        hostname
        '''
        gpos = []
        dconf_dict = self.get_dconf_dict(username)
        policy_name = username
        trusted = False
        if not self.is_machine:
            if account_sid is None:
                account_sid = get_sid(self.get_domain(), username)
            trusted = account_domain_sid(account_sid) != str(self.sDomain.samdb.get_domain_sid())
            if not trusted:
                identity = resolve_account(self.sDomain.samdb, username, account_sid)
                policy_name = identity.sam_account_name

        if trusted:
            try:
                return self._get_trusted_gpo_result(username, account_sid, dconf_dict)
            except AccountIdentityError:
                raise
            except Exception as exc:
                log('D278', {'exc': str(exc)})
                raise AccountIdentityError(
                    'Unable to retrieve trusted-domain policy: {}'.format(exc)) from exc

        try:
            log('I15')
            log('D48')
            ads = samba.gpo.ADS_STRUCT(self.selected_dc, self.lp, self.creds)
            if ads.connect():
                log('D47')
                gpos = ads.get_gpo_list(policy_name)
                logdata = {'username': username}
                log('I1', logdata)
                self.process_gpos(gpos, username, dconf_dict)
            else:
                raise OSError('Cannot connect to the policy controller')

        except Exception as exc:
            if self.selected_dc != self.pdc_emulator_server:
                raise GetGPOListFail(str(exc)) from exc
            logdata = {'username': username, 'dc': self.selected_dc, 'exc': exc}
            log('E17', logdata)
            raise

        return _GpoResult(gpos, self.selected_dc)

    def _get_trusted_gpo_result(self, username, account_sid, dconf_dict):
        try:
            # This is an authorization read, not the User pass's Previous data.
            machine_policy = Dconf_registry.get_dictionary_from_dconf_file_db(strict=True)
        except Exception:
            path = Path(Dconf_registry._path_bin_system)
            if path.exists() or path.is_symlink():
                raise
            machine_policy = {}
        allow = machine_policy.get('Software/BaseALT/Policies/GPUpdate', {}).get(
            'AllowTrustUserPolicy', False)
        allow_win = machine_policy.get(
            'Software/Policies/Microsoft/Windows/System', {}).get(
                'AllowX-ForestPolicy-and-RUP', False)
        if allow != 1 and allow_win != 1:
            return _GpoResult([], None, trusted=True)

        if self._lookup_remaining <= 0:
            raise AccountIdentityError('Trusted-domain controller discovery budget exhausted')
        started = time.monotonic()
        try:
            info = with_privileges(
                username, partial(get_kerberos_domain_info, timeout=self._lookup_remaining))
        finally:
            self._lookup_remaining -= time.monotonic() - started
        server = info.get('pdc_dns_name')
        if not isinstance(server, str) or not server:
            raise AccountIdentityError('No controller for trusted-domain policy')
        samdb = SamDB(url='ldap://{}'.format(server), session_info=system_session(),
                      credentials=self.creds, lp=self.lp)
        identity = resolve_account(samdb, username, account_sid)
        if self.strict_policy_retrieval:
            gpos = get_trusted_user_gpos(samdb, self.lp, identity.dn, samba_gp)
        else:
            gpos = get_gpo_list(server, self.creds, self.lp, identity.sam_account_name)
        log('I12', {'username': username})
        self.process_gpos(gpos, username, dconf_dict)
        return _GpoResult(gpos, server, trusted=True)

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

    def update_gpos(self, username, *, account_sid=None):
        """Retry acquisition, never policy application, on another controller."""
        while True:
            logdata = {'username': username, 'dc': self.selected_dc}
            result = None
            try:
                result = self._get_gpo_result(username, account_sid=account_sid)
                if result.server is None:
                    return result.gpos
                logdata['dc'] = result.server
                log('D49', logdata)
                self._refresh_gpos(result.server, result.gpos)
                log('D50', logdata)
                return result.gpos
            except (GetGPOListFail, NTSTATUSError, OSError, ldb.LdbError, StaleGptError) as exc:
                if result is not None and result.trusted:
                    raise  # Machine-domain DC failover cannot repair a trusted-domain failure.
                logdata['error_type'] = type(exc).__name__
                log('W11', logdata)
                self._failed_dcs.add(self.selected_dc.rstrip('.').casefold())
                # A new controller must supply its own list and verified snapshot.
                self._strict_gpts = {}
                self._strict_cache = {}
                try:
                    self._advance_controller()
                except OSError as discovery_error:
                    if isinstance(exc, GetGPOListFail) and exc.__cause__ is not None:
                        raise exc.__cause__ from discovery_error
                    raise exc from discovery_error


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
        matches = [subnet for subnet in subnets_sites
                   if any(address.version == subnet.version and address in subnet
                          for address in ip_addresses)]
        if not matches:
            return None
        subnet = max(matches, key=lambda value: value.prefixlen)
        return subnets_sites[subnet]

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
    entry = storage.get_single_entry(enable_scroll)
    if entry and entry.data:
        try:
            return bool(int(entry.data))
        except (ValueError, TypeError):
            pass
    return False
