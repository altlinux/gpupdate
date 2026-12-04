#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2026 BaseALT Ltd.
#
# This program is free software: you may distribute it and/or modify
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

"""
GPP State Management Module.

Handles lifecycle state for GPP elements:
 - Tracking applied elements (for applyOnce)
 - Detecting removed elements (for removePolicy)
 - GPO unlink detection and cleanup
"""

import os
import shutil
from datetime import datetime
from typing import Callable, Dict, List, Set
from ast import literal_eval
from pathlib import Path

from .dconf_registry import Dconf_registry
from ..util.logging import log
from ..util.util import get_homedir
from ..util.windows_vars import expand_windows_var
from ..util.gpoa_ini_parsing import GpoaConfigObj
from ..util.safe_file import open_regular_file
from ..util.preference_paths import folder_target, hidden_target, shortcut_target
from ..util.secure_paths import get_secure_settings, resolve_secure_settings
from ..util.secure_paths_config import is_reserved_path
from ..util.secure_paths_io import read_secure_file, write_secure_file, remove_secure_file


# Actions that should be skipped during cleanup
# (DELETE actions already perform cleanup during application)
CLEANUP_SKIP_ACTIONS = {'D', 'DELETE'}


def get_previous_elements(element_type: str, username: str = None) -> List[Dict]:
    '''
    Get previously stored GPP elements from dconf.

    :param element_type: Type of element ('Inifiles', 'Files', 'Folders', etc.)
    :param username: Username for user preferences, None for machine
    :return: List of element dictionaries
    '''
    if username is None or username == 'Machine':
        prefix = 'Previous/Software/BaseALT/Policies/Preferences/Machine'
    else:
        prefix = f'Previous/Software/BaseALT/Policies/Preferences/{username}'

    registry = Dconf_registry.get_storage()
    if prefix not in registry:
        return []

    elements_data = registry[prefix].get(element_type, [])
    if not elements_data:
        return []

    try:
        if isinstance(elements_data, str):
            elements = literal_eval(elements_data)
        else:
            elements = elements_data
        return elements if isinstance(elements, list) else []
    except Exception as e:
        logdata = {'element_type': element_type, 'error': str(e)}
        log('E74', logdata)
        return []


def find_removed_elements(
    current_elements: List[Dict],
    previous_elements: List[Dict],
    key_field: str = 'uid'
) -> List[Dict]:
    '''
    Find elements that existed previously but are no longer present.

    :param current_elements:Currently active elements
    :param previous_elements: Elements from previous gpupdate run
    :param key_field: Field to use for comparison (default: 'uid')
    :return: List of removed elements that have removePolicy=True
    '''
    current_uids = set()
    for elem in current_elements:
        uid = elem.get(key_field) or elem.get('uid')
        if uid:
            current_uids.add(_preference_identity(elem, key_field))

    removed = []
    for prev_elem in previous_elements:
        uid = prev_elem.get(key_field) or prev_elem.get('uid')
        if uid and _preference_identity(prev_elem, key_field) not in current_uids:
            if prev_elem.get('remove_policy'):
                removed.append(prev_elem)

    return removed


def find_gpo_removed_elements(
    current_gpos: Set,
    previous_elements: List[Dict]
) -> List[Dict]:
    '''
    Find elements from GPOs that have been unlinked.

    :param current_gpos: Set of currently linked GPO GUIDs
    :param previous_elements: Elements from previous gpupdate run
    :return: List of elements from unlinked GPOs
    '''
    current_gpos = {tuple(str(part).casefold() for part in item) if isinstance(item, tuple)
                    else str(item).casefold() for item in current_gpos}
    removed = []
    for elem in previous_elements:
        elem_gpo = elem.get('policy_guid')
        if elem_gpo and _gpo_identity(elem) not in current_gpos:
            if elem.get('remove_policy'):
                removed.append(elem)

    return removed


def _gpo_identity(element):
    guid = str(element.get('policy_guid') or '').casefold()
    origin = str(element.get('policy_origin') or '').casefold()
    return (origin, guid) if origin else guid


def _preference_identity(element, key_field='uid'):
    return (element.get(key_field) or element.get('uid'), _gpo_identity(element),
            bool(element.get('merged_machine')))


def _same_preference(previous, current):
    # Never borrow known state from another GPO. Legacy identity-less records
    # remain compatible only with another identity-less record.
    return bool(current.get('uid')) and _preference_identity(previous) == _preference_identity(current)


def is_element_applied(element: Dict, element_type: str, username: str = None) -> bool:
    '''
    Check if an element with applyOnce has already been applied.

    :param element: Element dictionary
    :param element_type: Type of element
    :param username: Username for user preferences, None for machine
    :return: True if element was already applied (should skip)
    '''
    if not element.get('apply_once'):
        return False
    # Cached current preferences carry the latest successful receipt. Previous
    # must remain the older generation so interrupted withdrawals can retry.
    if element.get('applied'):
        return True

    previous = get_previous_elements(element_type, username)
    elem_uid = element.get('uid')

    logdata = {
        'element_type': element_type,
        'uid': elem_uid,
        'previous_count': len(previous)
    }
    log('D251', logdata)

    for prev_elem in previous:
        if _same_preference(prev_elem, element):
            applied = prev_elem.get('applied')
            logdata = {'uid': elem_uid, 'applied': applied}
            log('D252', logdata)
            if applied:
                element['applied'] = applied
                return True

    return False


def mark_element_applied(
    element: Dict,
    element_type: str,
    username: str = None,
    element_obj=None
) -> None:
    '''
    Mark an element as applied in dconf storage.

    :param element: Element dictionary
    :param element_type: Type of element
    :param username: Username for user preferences, None for machine
    :param element_obj: Original element object to set applied attribute on
    '''
    elem_uid = element.get('uid')
    if not elem_uid:
        return

    timestamp = datetime.now().astimezone().strftime('%d.%m.%Y %H:%M:%S')
    element['applied'] = timestamp

    if element_obj is not None:
        element_obj.applied = timestamp


def get_current_gpo_guids() -> Set:
    '''
    Get linked GPO identities; trusted origins qualify otherwise equal GUIDs.

    :return: GUID strings, or (origin, GUID) pairs for qualified policies
    '''
    guids = set()

    registry = Dconf_registry.get_storage()
    priority_prefix = Dconf_registry._GpoPriority

    for key in registry.keys():
        if key.startswith(priority_prefix + '/'):
            parts = key.split('/')
            if len(parts) >= 3:
                gpo_info = registry.get(key, {})
                if isinstance(gpo_info, dict):
                    name = gpo_info.get('name')
                    if name and name != 'Unknown' and name != 'Local Policy':
                        guids.add(_gpo_identity(dict(policy_guid=name, policy_origin=gpo_info.get('policy_origin'))))

    return guids


class GppStateManager:
    '''
    Manages GPP element state across gpupdate runs.
    '''

    def __init__(self, username: str = None):
        self.username = username
        self.is_machine = (username is None or username == 'Machine')

        self.current_gpos = get_current_gpo_guids()

        self._previous_elements: Dict[str, List[Dict]] = {}
        self._removed_elements: Dict[str, List[Dict]] = {}
        self.applied_markers = []

    def get_previous(self, element_type: str) -> List[Dict]:
        '''
        Get previous elements for a type, caching the result.

        :param element_type: Type of element
        :return: List of previous element dictionaries
        '''
        if element_type not in self._previous_elements:
            self._previous_elements[element_type] = get_previous_elements(
                element_type, self.username
            )
        return self._previous_elements[element_type]

    def find_removed(self, element_type: str, current: List[Dict]) -> List[Dict]:
        '''
        Find removed elements for a type.

        :param element_type: Type of element
        :param current: Current element list
        :return: List of removed elements
        '''
        previous = self.get_previous(element_type)
        removed = find_removed_elements(current, previous)

        seen = {_preference_identity(element) for element in removed}
        for element in find_gpo_removed_elements(self.current_gpos, previous):
            identity = _preference_identity(element)
            if identity not in seen:
                removed.append(element)
                seen.add(identity)

        self._removed_elements[element_type] = removed
        return removed

    def should_skip(self, element: Dict, element_type: str, element_obj=None) -> bool:
        '''
        Check if element should be skipped (applyOnce already applied).

        :param element: Element dictionary
        :param element_type: Type of element
        :return: True if should skip application
        '''
        skipped = is_element_applied(element, element_type, self.username)
        if skipped and element.get('applied') and element_obj is not None:
            element_obj.applied = element['applied']
        if skipped and element.get('applied'):
            self._record_marker(element, element_type)
        return skipped

    def restore_file_targets(self, element, element_obj):
        for previous in self.get_previous('Files'):
            if _same_preference(previous, element):
                paths = previous.get('managed_targets', [])
                if isinstance(paths, list) and all(isinstance(p, str) for p in paths):
                    element_obj.managed_targets = list(paths)
                return

    def mark_applied(self, element: Dict, element_type: str, element_obj=None) -> None:
        '''
        Mark element as applied.

        :param element: Element dictionary
        :param element_type: Type of element
        :param element_obj: Original element object to set applied attribute on
        '''
        mark_element_applied(element, element_type, self.username, element_obj=element_obj)
        if element.get('applied'):
            self._record_marker(element, element_type)

    def _record_marker(self, element, element_type):
        self.applied_markers.append({
            'type': element_type, 'uid': element.get('uid'),
            'policy_guid': element.get('policy_guid'), 'applied': element['applied'],
            'merged_machine': bool(element.get('merged_machine')),
            **({'policy_origin': element['policy_origin']} if element.get('policy_origin') else {}),
        })

    def cleanup_removed(self, element_type: str, current: List[Dict],
                        handler, *, allow_bypass_errors=True) -> None:
        '''
        Find and cleanup removed elements for a type.

        :param element_type: Type of element ('Files', 'Shortcuts', etc.)
        :param current: List of current element dicts (from dict(obj))
        :param handler: Callable(element_dict, username) performing cleanup
        :param allow_bypass_errors: False when cleanup failures must reach the
            caller, including safety checks for filesystem preferences
        '''
        removed = self.find_removed(element_type, current)

        for element in removed:
            if element.get('action') in CLEANUP_SKIP_ACTIONS:
                continue

            try:
                handler(element, self.username)
            except Exception as exc:
                uid = element.get('uid', 'unknown')
                if allow_bypass_errors and element.get('bypass_errors'):
                    log('W47', {'uid': uid, 'exc': str(exc)})
                else:
                    raise


ELEMENT_TYPE_MAP = {
    'inifile': 'Inifiles',
    'fileentry': 'Files',
    'folderentry': 'Folders',
    'shortcut': 'Shortcuts',
    'drivemap': 'Drives',
    'envvar': 'Environmentvariables',
    'networkshare': 'Networkshares',
    'printer': 'Printers',
    'service': 'Services',
}


def merge_applied_markers(markers):
    """Merge only successful stamps into current parent-owned preferences."""
    attributes = {'Files': 'files', 'Folders': 'folders', 'Inifiles': 'inifiles',
                  'Shortcuts': 'shortcuts', 'Environmentvariables': 'environmentvariables'}
    if not isinstance(markers, list):
        return
    for marker in markers:
        if not isinstance(marker, dict) or not marker.get('uid') or not isinstance(marker.get('applied'), str):
            continue
        attribute = attributes.get(marker.get('type'))
        if attribute is None:
            continue
        for obj in getattr(Dconf_registry, attribute):
            if (_same_preference(marker, {
                    field: getattr(obj, field, None) for field in ('uid', 'policy_guid', 'policy_origin', 'merged_machine')})
                    and getattr(obj, 'apply_once', False)):
                obj.applied = marker['applied']


def get_element_type_name(element) -> str:
    '''
    Get the dconf storage type name for an element.

    :param element: GPP element object
    :return: Type name string
    '''
    class_name = element.__class__.__name__
    return ELEMENT_TYPE_MAP.get(class_name, class_name)


def cleanup_file(element: Dict, username: str = None, *, secure_path_policy=None,
                 secure_permissions=True) -> None:
    target_dir = element.get('targetPath') or element.get('target')
    if not target_dir:
        return

    target_dir = expand_windows_var(target_dir, username)
    target_dir = target_dir.replace('\\', '/')

    target_path = Path(target_dir)

    def remove(path):
        if is_reserved_path(path):
            raise ValueError('Secure-path configuration requires computer preflight')
        settings = (get_secure_settings(path, username, policy=secure_path_policy)
                    if secure_permissions else None)
        if settings is not None:
            remove_secure_file(path)
        else:
            path.unlink()

    managed = element.get('managed_targets')
    if managed is not None:
        if not isinstance(managed, list):
            raise ValueError('Invalid managed file manifest')
        from ..frontend.appliers.folder import str2bool
        source = element.get('fromPath', '').replace('\\', '/')
        directory = target_dir.endswith('/') or any(c in os.path.basename(source) for c in '*?') or target_path.is_dir()
        effective = hidden_target(target_path, str2bool(element.get('hidden')))
        for value in managed:
            path = Path(value)
            # Restrict persisted paths to this preference's effective target.
            if not path.is_absolute() or (path.parent != target_path if directory else path != effective):
                raise ValueError('Managed file is outside the preference target')
            if path.is_file() or path.is_symlink():
                remove(path)
        return

    from ..frontend.appliers.folder import str2bool
    import fnmatch
    source = element.get('fromPath', '').replace('\\', '/')
    basename = os.path.basename(source)
    if any(c in basename for c in '*?'):
        # Old snapshots cannot prove which wildcard members were managed.
        return
    is_directory = target_dir.endswith('/') or any(c in basename for c in '*?') or target_path.is_dir()
    if is_directory:
        if not basename or not target_path.is_dir():
            return
        pattern = hidden_target(Path(basename), str2bool(element.get('hidden'))).name
        for file_path in target_path.iterdir():
            if fnmatch.fnmatch(file_path.name, pattern) and (file_path.is_file() or file_path.is_symlink()):
                remove(file_path)
    else:
        target_path = hidden_target(target_path, str2bool(element.get('hidden')))
        if target_path.is_file() or target_path.is_symlink():
            remove(target_path)


def cleanup_shortcut(element: Dict, username: str = None, *, protected=()) -> None:
    dest = element.get('dest') or element.get('path')
    if not dest:
        return

    dest = shortcut_target(dest, username)
    if dest in protected:
        return

    if dest.exists():
        dest.unlink()


def cleanup_folder(element: Dict, username: str = None) -> None:
    path = element.get('path')
    if not path:
        return

    from ..frontend.appliers.folder import str2bool
    path = folder_target(path, username, str2bool(element.get('hidden_folder')))

    if path.exists() and path.is_dir():
        delete_files = str2bool(element.get('delete_files', False))
        delete_sub_folders = str2bool(element.get('delete_sub_folders', False))
        delete_folder = str2bool(element.get('delete_folder', False))
        if not any([delete_files, delete_sub_folders, delete_folder]):
            delete_folder = True
        from ..frontend.appliers.folder import remove_dir_tree
        remove_dir_tree(path, delete_files, delete_folder, delete_sub_folders)


def cleanup_envvar(element: Dict, username: str = None) -> None:
    name = element.get('name')
    if not name:
        return

    if username:
        home = get_homedir(username)
        if not home:
            return

        env_files = [
            Path(home) / '.pam_environment',
            Path(home) / '.bashrc',
        ]

        for env_file in env_files:
            if not env_file.exists():
                continue

            lines = []
            with open_regular_file(env_file, 'r') as f:
                for line in f:
                    if not line.strip().startswith(f'{name}='):
                        lines.append(line)

            with open_regular_file(env_file, 'w') as f:
                f.writelines(lines)
    else:
        env_file = Path('/etc/environment')

        if not env_file.exists():
            return

        lines = []
        with open_regular_file(env_file, 'r') as f:
            for line in f:
                if not line.strip().startswith(f'{name}='):
                    lines.append(line)

        with open_regular_file(env_file, 'w') as f:
            f.writelines(lines)


def cleanup_inifile(element: Dict, username: str = None, *,
                    allow_unquoted_commas=False, allow_special_chars=False,
                    write_empty_values=False, secure_path_policy=None,
                    secure_permissions=True) -> None:
    path = expand_windows_var(element.get('path', ''), username)
    path = Path(path.replace('\\', '/'))
    if is_reserved_path(path):
        raise ValueError('Secure-path configuration requires computer preflight')

    if not path.exists() or path.is_dir():
        return

    section = element.get('section')
    prop = element.get('property')

    settings = (get_secure_settings(path, username, policy=secure_path_policy)
                if secure_permissions else None)
    if settings is not None:
        settings = resolve_secure_settings(settings)
        source = read_secure_file(path)
        if source is None:
            return

    config = GpoaConfigObj(
        source.splitlines(True) if settings is not None else str(path),
        allow_unquoted_commas=allow_unquoted_commas,
        allow_special_chars=allow_special_chars,
        write_empty_values=write_empty_values)

    if section and prop:
        if section in config and prop in config[section]:
            del config[section][prop]
            if not config[section]:
                del config[section]
            if settings is None:
                config.write()
            else:
                write_secure_file(path, lambda output: config.write(outfile=output), settings)
