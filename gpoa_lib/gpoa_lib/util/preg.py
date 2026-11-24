#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2024 BaseALT Ltd.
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


from .xml import get_xml_root

try:
    from samba.gp_parse.gp_pol import GPPolParser
except ImportError:
    GPPolParser = None
from ..storage.dconf_registry import SOURCE_LIST_REGISTRY_KEY, load_preg_dconf

from .logging import log


def load_preg(file_path):
    '''
    Check if file extension is .xml and load preg object from XML
    file or load object as .pol file otherwise.
    '''
    if file_path.endswith('.xml'):
        return load_xml_preg(file_path)
    return load_pol_preg(file_path)


def load_xml_preg(xml_path):
    '''
    Parse XML/PReg file and return its preg object
    '''
    logdata = {'polfile': xml_path}
    log('D36', logdata)
    gpparser = GPPolParser()
    xml_root = get_xml_root(xml_path)
    gpparser.load_xml(xml_root)
    gpparser.pol_file.__ndr_print__()

    return gpparser.pol_file


def load_pol_preg(polfile):
    '''
    Parse PReg file and return its preg object
    '''
    logdata = {'polfile': polfile}
    log('D31', logdata)
    gpparser = GPPolParser()
    data = None

    with open(polfile, 'rb') as f:
        data = f.read()
        logdata = {'polfile': polfile, 'length': len(data)}
        log('D33', logdata)
        gpparser.parse(data)

    #print(gpparser.pol_file.__ndr_print__())
    pentries = preg2entries(gpparser.pol_file)
    return pentries


def preg_keymap(preg):
    pregfile = load_preg(preg)
    keymap = {}

    for entry in pregfile.entries:
        hive_key = '{}\\{}'.format(entry.keyname, entry.valuename)
        keymap[hive_key] = entry

    return keymap


def merge_polfile(preg, sid=None, reg_name='registry', reg_path=None, policy_name='Unknown', username='Machine', gpo_info=None):
    pregfile = load_preg(preg)
    if sid is None and username == 'Machine':
        load_preg_dconf(pregfile, preg, policy_name, None, gpo_info)
    else:
        load_preg_dconf(pregfile, preg, policy_name, username, gpo_info)
    logdata = {'pregfile': preg}
    log('D32', logdata)



class entry:
    def __init__(self, e_keyname, e_valuename, e_type, e_data):
        self.keyname = e_keyname
        self.valuename = e_valuename
        self.type = e_type
        self.data = e_data
        key = e_keyname.replace('\\', '/').strip('/').casefold()
        if key == SOURCE_LIST_REGISTRY_KEY.casefold():
            # Even an invalid row can contain a URL with credentials.
            logged_data = '<APT source row>'
        elif isinstance(e_data, bytes):
            logged_data = f'<{len(e_data)} bytes>'
        else:
            logged_data = e_data
        logdata = {'keyname': self.keyname, 'valuename': self.valuename,
                   'type': self.type, 'data': logged_data}
        log('D22', logdata)

class pentries:
    def __init__(self):
        self.entries = []


def preg2entries(preg_obj):
    entries = pentries()
    for elem in preg_obj.entries:
        entry_obj = entry(elem.keyname, elem.valuename, elem.type, elem.data)
        entries.entries.append(entry_obj)
    return entries
