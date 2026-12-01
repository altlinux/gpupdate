#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2025 BaseALT Ltd.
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

from enum import Enum
import json
from pathlib import Path
import stat

from util.paths import get_desktop_files_directory
from util.windows_vars import transform_windows_path
from util.xml import get_xml_root
from util.gpp_lifecycle import generate_shortcut_uid
from util.util import utc_to_local
from xdg.DesktopEntry import DesktopEntry

from .dynamic_attributes import DynamicAttributes
from .filter import Filter, parse_filters


class TargetType(Enum):
    FILESYSTEM = 'FILESYSTEM'
    URL = 'URL'

    def __str__(self):
        return self.value

def get_ttype(targetstr):
    '''
    Validation function for targetType property

    :targetstr: String representing link type.

    :returns: Object of type TargetType.
    '''
    ttype = TargetType.FILESYSTEM

    if targetstr == 'URL'or targetstr == TargetType.URL:
        ttype = TargetType.URL

    return ttype

def ttype2str(ttype):
    '''
    Transform TargetType to string for JSON serialization

    :param ttype: TargetType object
    '''
    result = 'FILESYSTEM'

    if ttype == TargetType.URL:
        result = 'URL'

    return result

def read_shortcuts(shortcuts_file):
    '''
    Read shortcut objects from GPTs XML file

    :shortcuts_file: Location of Shortcuts.xml
    '''
    shortcuts = []

    for link in get_xml_root(shortcuts_file):
        props = link.find('Properties')
        dest = props.get('shortcutPath')
        path = transform_windows_path(props.get('targetPath'))
        arguments = props.get('arguments')
        target_type = get_ttype(props.get('targetType'))

        sc = shortcut(dest, path, arguments, link.get('name'), props.get('action'), target_type)
        sc.set_changed(link.get('changed'))
        sc.set_clsid(link.get('clsid'))
        sc.set_guid(link.get('uid'))
        sc.set_usercontext(link.get('userContext', False))
        sc.set_icon(props.get('iconPath'))
        if props.get('comment'):
            sc.set_comment(props.get('comment'))
        sc.set_disabled(link.get('disabled') == '1')

        # Lifecycle attributes
        sc.set_uid(link.get('uid'))
        sc.set_remove_policy(link.get('removePolicy') == '1')
        sc.set_bypass_errors(link.get('bypassErrors') == '1')

        # Check for FilterRunOnce
        filters = link.find('Filters')
        if filters is not None:
            run_once = filters.find('FilterRunOnce')
            sc.set_apply_once(run_once is not None)
        else:
            sc.set_apply_once(False)

        # Parse and add filters
        filters = parse_filters(link)
        if filters:
            sc.filters = filters

        shortcuts.append(sc)

    return shortcuts

def merge_shortcuts(storage, shortcut_objects, policy_name, policy_guid=None):
    for shortcut in shortcut_objects:
        storage.add_shortcut(shortcut, policy_name, policy_guid)


def find_desktop_entry(binary_path):
    desktop_dir = get_desktop_files_directory()
    binary_name = ''.join(binary_path.split('/')[-1])
    desktop_file_path = Path(f"{desktop_dir}/{binary_name}.desktop")

    if desktop_file_path.exists():
        desktop_entry = DesktopEntry()
        desktop_entry.parse(desktop_file_path)
        return desktop_entry

    return None


class shortcut(DynamicAttributes):
    _ignore_fields = {"desktop_file_template", "desktop_file", "expanded_path"}

    def __init__(self, dest, path, arguments, name=None, action=None, ttype=TargetType.FILESYSTEM):
        self.dest = self.replace_slashes(dest)
        self.path = path
        self.expanded_path = None
        self.arguments = arguments
        self.name = self.replace_name(name)
        self.action = action
        self.changed = ''
        self.icon = None
        self.comment = ''
        self.is_in_user_context = self.set_usercontext()
        self.type = ttype
        self.desktop_file_template = None
        self.disabled = False
        self.uid = None
        self.remove_policy = False
        self.bypass_errors = False
        self.apply_once = False


    def items(self):
        return ((k, v) for k, v in super().items() if k not in self._ignore_fields)

    @classmethod
    def from_machine_dict(cls, values):
        '''Restore a machine preference for application in the user's context.'''
        sc = cls('', '', '', name='')
        # These values have already been normalized when the XML was read.
        # Do not transform destination paths again or copy machine apply stamps.
        fields = ('dest', 'path', 'arguments', 'name', 'action', 'changed',
                  'icon', 'comment', 'disabled', 'uid', 'guid', 'clsid',
                  'remove_policy', 'bypass_errors', 'apply_once',
                  'policy_name', 'policy_guid', 'policy_origin')
        for key in fields:
            if key in values:
                setattr(sc, key, values[key])
        sc.set_type(get_ttype(values.get('type', values.get('target_type'))))
        sc.filters = []
        for entry in values.get('filters', []):
            if not isinstance(entry, dict) or len(entry) != 1:
                raise ValueError('Invalid machine shortcut filter')
            name, attributes = next(iter(entry.items()))
            if not isinstance(attributes, dict):
                raise ValueError('Invalid machine shortcut filter attributes')
            sc.filters.append(Filter(filter_type=name, **attributes))
        sc.set_usercontext(1)
        sc.merged_machine = True
        return sc

    def __iter__(self):
        return iter(self.items())


    def replace_slashes(self, input_path):
        if input_path.startswith('%'):
            index = input_path.find('%', 1)
            if index != -1:
                replace_path = input_path[:index + 2] + input_path[index + 2:].replace('/','-')
                return replace_path
        return input_path.replace('/','-')

    def replace_name(self, input_name):
        if input_name.startswith('%'):
            index = input_name.find('%', 1)
            if index != -1:
                replace_name = input_name[index + 2:]
                return replace_name
        return input_name

    def to_json(self):
        return json.dumps(dict(self), ensure_ascii=False)

    def __str__(self):
        result = self.to_json()
        return result

    def set_changed(self, change_date):
        '''
        Set object change date, converting UTC to local timezone
        '''
        self.changed = utc_to_local(change_date)

    def set_clsid(self, clsid):
        self.clsid = clsid

    def set_guid(self, uid):
        self.guid = uid

    def set_icon(self, icon_name):
        self.icon = icon_name

    def set_comment(self, comment):
        self.comment = comment

    def set_type(self, ttype):
        '''
        Set type of the hyperlink - FILESYSTEM or URL

        :ttype: - object of class TargetType
        '''
        self.type = ttype

    def set_usercontext(self, usercontext=False):
        ctx = False

        if usercontext in [1, '1', True]:
            ctx = True

        self.is_in_user_context = ctx
        return ctx

    def set_expanded_path(self, path):
        self.expanded_path = path

    def set_disabled(self, disabled):
        self.disabled = disabled

    def set_uid(self, uid):
        if uid:
            self.uid = uid
        else:
            self.uid = generate_shortcut_uid(self)

    def set_remove_policy(self, remove_policy):
        self.remove_policy = remove_policy

    def set_bypass_errors(self, bypass_errors):
        self.bypass_errors = bypass_errors

    def set_apply_once(self, apply_once):
        self.apply_once = apply_once

    def is_usercontext(self):
        return self.is_in_user_context

    def desktop(self, dest=None):
        '''
        Returns desktop file object which may be written to disk.
        '''
        if dest:
            self.desktop_file = DesktopEntry(dest)
        else:
            self.desktop_file_template = find_desktop_entry(self.path)
            self.desktop_file = DesktopEntry()
            self.desktop_file.addGroup('Desktop Entry')
            self.desktop_file.set('Version', '1.0')
        self._update_desktop()

        return self.desktop_file

    def _update_desktop(self):
        '''
        Update desktop file object from internal data.
        '''
        if get_ttype(self.type) == TargetType.URL:
            self.desktop_file.set('Type', 'Link')
        else:
            self.desktop_file.set('Type', 'Application')

        self.desktop_file.set('Name', self.name)

        desktop_path = self.path
        if self.expanded_path:
            desktop_path = self.expanded_path
        if get_ttype(self.type) == TargetType.URL:
            self.desktop_file.set('URL', desktop_path)
        else:
            str2bool_lambda = (lambda boolstr: boolstr if isinstance(boolstr, bool)
                               else boolstr and boolstr.lower() in ['True', 'true', 'yes', '1'])
            if self.desktop_file_template:
                terminal_state = str2bool_lambda(self.desktop_file_template.get('Terminal'))
                self.desktop_file.set('Terminal', 'true' if terminal_state else 'false')
            self.desktop_file.set('Exec', '{} {}'.format(desktop_path, self.get_original_value('arguments')))
            self.desktop_file.set('Comment', self.comment)

        if self.icon:
            self.desktop_file.set('Icon', self.icon)
        elif self.desktop_file_template and self.desktop_file_template.get('Icon', False):
            self.desktop_file.set('Icon', self.desktop_file_template.get('Icon'))

    def _write_desktop(self, dest, create_only=False, read_firstly=False):
        '''
        Write .desktop file to disk using path 'dest'. Please note that
        .desktop files must have executable bit set in order to work in
        GUI.
        '''
        sc = Path(dest)
        if sc.exists() and create_only:
            return False

        if sc.exists() and read_firstly:
            self.desktop(dest).write(dest)
        else:
            self.desktop().write(dest)

        sc.chmod(sc.stat().st_mode | stat.S_IEXEC)
        return True

    def _remove_desktop(self, dest):
        '''
        Remove .desktop file fromo disk using path 'dest'.
        '''
        sc = Path(dest)
        if sc.exists():
            sc.unlink()

    def apply_desktop(self, dest):
        '''
        Apply .desktop file by action.
        '''
        if self.action == 'U':
            return self._write_desktop(dest, read_firstly=True)
        elif self.action == 'D':
            self._remove_desktop(dest)
        elif self.action == 'R':
            self._remove_desktop(dest)
            return self._write_desktop(dest)
        elif self.action == 'C':
            return self._write_desktop(dest, create_only=True)
        return False
