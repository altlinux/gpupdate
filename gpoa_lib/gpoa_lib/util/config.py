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


from configparser import ConfigParser
import re

from .util import get_backends, get_default_policy_name


class GPConfig:
    __config_path = '/etc/gpupdate/gpupdate.ini'

    def __init__(self, config_path=None):
        if config_path:
            self.__config_path = config_path

        self.full_config = ConfigParser()
        self.full_config.read(self.__config_path)

    def get_backend(self):
        '''
        Fetch the name of the backend from configuration file.
        '''
        if 'gpoa' in self.full_config:
            if 'backend' in self.full_config['gpoa']:
                if self.full_config['gpoa']['backend'] in get_backends():
                    return self.full_config['gpoa']['backend']

        return 'samba'

    def get_registry_view(self):
        """Select CLI registry inputs without changing explicit SDK sources."""
        value = self.full_config.get('gpoa', 'registry-view', fallback='profile')
        if value not in ('legacy', 'profile', 'policy'):
            raise ValueError('registry-view must be legacy, profile or policy')
        return value

    def set_backend(self, backend_name='local'):
        self.full_config['gpoa']['backend'] = backend_name
        self.write_config()

    # This function is not expected corresponding "set_dc()" function
    # because we have no way to automatically determine such kind
    # of setting.
    def get_dc(self):
        '''
        Fetch Domain Controller from configuration file.
        '''
        if 'samba' in self.full_config:
            if 'dc' in self.full_config['samba']:
                return self.full_config['samba']['dc']

    def get_dc_list(self):
        """Ordered preferred DNS hosts; an absent list keeps discovery enabled."""
        if not self.full_config.has_option('samba', 'dc-list'):
            return ()
        if self.full_config.has_option('samba', 'dc'):
            raise ValueError('Specify either samba.dc or samba.dc-list, not both')
        value = self.full_config.get('samba', 'dc-list', raw=True)
        hosts = value.replace(',', ' ').split()
        if not hosts or len(hosts) > 32:
            raise ValueError('samba.dc-list requires between 1 and 32 DNS host names')
        result = []
        for host in hosts:
            host = host.lower()
            if host.endswith('.'):
                host = host[:-1]
            labels = host.split('.')
            if (len(host) > 253 or len(labels) < 2 or
                    any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                        for label in labels)):
                raise ValueError('samba.dc-list requires fully qualified DNS host names')
            if host not in result:
                result.append(host)
        return tuple(result)

    def get_dc_fallback(self):
        """Automatic discovery remains the default after configured hosts fail."""
        value = self.full_config.get('samba', 'dc-fallback', fallback='auto')
        if value not in ('auto', 'none'):
            raise ValueError('samba.dc-fallback must be auto or none')
        if value == 'none' and not (self.get_dc_list() or self.get_dc()):
            raise ValueError('samba.dc-fallback=none requires dc or dc-list')
        return value

    def get_local_policy_template(self):
        '''
        Fetch the name of chosen Local Policy template from
        configuration file.
        '''
        if 'gpoa' in self.full_config:
            if 'local-policy' in self.full_config['gpoa']:
                return self.full_config['gpoa']['local-policy']

        return get_default_policy_name()

    def set_local_policy_template(self, template_name='default'):
        self.full_config['gpoa']['local-policy'] = template_name
        self.write_config()

    def write_config(self):
        with open(self.__config_path, 'w') as config_file:
            self.full_config.write(config_file)
