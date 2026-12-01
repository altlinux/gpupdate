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

from enum import Enum, unique
import os
from pathlib import Path
import stat

from samba.gp_parse.gp_pol import GPPolParser
from gpoa_lib.storage import branch_filter
from gpoa_lib.storage.dconf_registry import (
    Dconf_registry, _gpo_record_key, add_to_dict, load_preg_dconf,
)
from storage import registry_factory
import util
from util.logging import log
from util.paths import cache_dir, local_policy_cache, local_policy_path
import util.preg

from .drives import merge_drives, read_drives
from .envvars import merge_envvars, read_envvars
from .files import merge_files, read_files
from .folders import merge_folders, read_folders
from .inifiles import merge_inifiles, read_inifiles
from .networkshares import merge_networkshares, read_networkshares
from .polfile import merge_polfile, read_polfile
from .printers import merge_printers, read_printers
from .scriptsini import merge_scripts, read_scripts
from .services import merge_services, read_services
from .shortcuts import merge_shortcuts, read_shortcuts
from .tasks import merge_tasks, read_tasks


@unique
class FileType(Enum):
    PREG = 'registry.pol'
    SHORTCUTS = 'shortcuts.xml'
    FOLDERS = 'folders.xml'
    FILES = 'files.xml'
    DRIVES = 'drives.xml'
    SCHEDULEDTASKS = 'scheduledtasks.xml'
    ENVIRONMENTVARIABLES = 'environmentvariables.xml'
    INIFILES = 'inifiles.xml'
    SERVICES = 'services.xml'
    PRINTERS = 'printers.xml'
    SCRIPTS = 'scripts.ini'
    NETWORKSHARES = 'networkshares.xml'

def get_preftype(path_to_file):
    fpath = Path(path_to_file)

    if fpath.exists():
        file_name = fpath.name.lower()
        for item in FileType:
            if file_name == item.value:
                return item

    return None

def pref_parsers():
    parsers = {}

    parsers[FileType.PREG] = read_polfile
    parsers[FileType.SHORTCUTS] = read_shortcuts
    parsers[FileType.FOLDERS] = read_folders
    parsers[FileType.FILES] = read_files
    parsers[FileType.DRIVES] = read_drives
    parsers[FileType.SCHEDULEDTASKS] = read_tasks
    parsers[FileType.ENVIRONMENTVARIABLES] = read_envvars
    parsers[FileType.INIFILES] = read_inifiles
    parsers[FileType.SERVICES] = read_services
    parsers[FileType.PRINTERS] = read_printers
    parsers[FileType.SCRIPTS] = read_scripts
    parsers[FileType.NETWORKSHARES] = read_networkshares

    return parsers

def get_parser(preference_type):
    parsers = pref_parsers()
    return parsers[preference_type]

def pref_mergers():
    mergers = {}

    mergers[FileType.PREG] = merge_polfile
    mergers[FileType.SHORTCUTS] = merge_shortcuts
    mergers[FileType.FOLDERS] = merge_folders
    mergers[FileType.FILES] = merge_files
    mergers[FileType.DRIVES] = merge_drives
    mergers[FileType.SCHEDULEDTASKS] = merge_tasks
    mergers[FileType.ENVIRONMENTVARIABLES] = merge_envvars
    mergers[FileType.INIFILES] = merge_inifiles
    mergers[FileType.SERVICES] = merge_services
    mergers[FileType.PRINTERS] = merge_printers
    mergers[FileType.SCRIPTS] = merge_scripts
    mergers[FileType.NETWORKSHARES] = merge_networkshares

    return mergers

def get_merger(preference_type):
    mergers = pref_mergers()
    return mergers[preference_type]

class gpt:
    def __init__(self, gpt_path, username='Machine', gpo_info=None):
        self.path = gpt_path
        self.username = username
        self.storage = registry_factory()
        self.storage._gpt_read_flag = True
        self.gpo_info = gpo_info
        self.policy_origin = getattr(gpo_info, 'policy_origin', None)
        self.name = ''
        self.guid = self.path.rpartition('/')[2]
        if 'default' == self.guid:
            self.guid = 'Local Policy'

        self._machine_path = find_dir(self.path, 'Machine')
        self._user_path = find_dir(self.path, 'User')
        self._scripts_machine_path = find_dir(self._machine_path, 'Scripts')
        self._scripts_user_path = find_dir(self._user_path, 'Scripts')

        self.settings_list = [
              'shortcuts'
            , 'drives'
            , 'environmentvariables'
            , 'printers'
            , 'folders'
            , 'files'
            , 'inifiles'
            , 'services'
            , 'scheduledtasks'
            , 'scripts'
            , 'networkshares'
        ]
        self.settings = {}
        self.settings['machine'] = {}
        self.settings['user'] = {}
        self.settings['machine']['regpol'] = find_file(self._machine_path, 'registry.pol')
        self.settings['user']['regpol'] = find_file(self._user_path, 'registry.pol')
        for setting in self.settings_list:
            machine_preffile = find_preffile(self._machine_path, setting)
            user_preffile = find_preffile(self._user_path, setting)
            mlogdata = {'setting': setting, 'prefpath': machine_preffile}
            log('D24', mlogdata)
            self.settings['machine'][setting] = machine_preffile
            ulogdata = {'setting': setting, 'prefpath': user_preffile}
            log('D23', ulogdata)
            self.settings['user'][setting] = user_preffile

        self.settings['machine']['scripts'] = find_file(self._scripts_machine_path, 'scripts.ini')
        self.settings['user']['scripts'] = find_file(self._scripts_user_path, 'scripts.ini')


    def set_name(self, name):
        '''
        Set human-readable GPT name.
        '''
        self.name = name

    def _settings_for(self, scope, strict):
        if not strict:
            return self.settings[scope]
        root = find_dir(self.path, scope, strict=True)
        scripts = find_dir(root, 'Scripts', strict=True)
        result = {name: find_preffile(root, name, strict=True)
                  for name in self.settings_list if name != 'scripts'}
        result['scripts'] = find_file(scripts, 'scripts.ini', strict=True)
        result['regpol'] = find_file(root, 'registry.pol', strict=True)
        return result

    def _merge_registry(self, scope):
        # The filter belongs to this hive, not to the merged registry. Check it
        # before parsing preferences or running any mergers.
        root = find_dir(self.path, scope, strict=True)
        path = find_file(root, 'registry.pol', strict=True)
        if not path:
            return True
        log('D34' if scope == 'machine' else 'D35', {'polfile': path})
        policy = util.preg.load_preg(path)
        allowed = branch_filter.allowed_branches(policy.entries)
        if allowed:
            metadata = Dconf_registry._branch_filter_metadata
            stamp = metadata.get(branch_filter.SNAPSHOT)
            current = (stamp['Branch'] if stamp is not None
                       else branch_filter.current_branch())
            metadata[branch_filter.SNAPSHOT] = {'Branch': current}
            if current not in allowed:
                # The accepted merge keeps linked-GPO/cache metadata even when
                # this branch's values are filtered out.
                self._record_branch_skip(current, allowed, metadata)
                return False
        username = None if scope == 'machine' else self.username
        load_preg_dconf(policy, path, self.name, username, self.gpo_info)
        return True

    def _record_branch_skip(self, current, allowed, metadata):
        root = branch_filter.SKIPPED_GPOS
        if self.gpo_info is None:
            key, version = root + '/local', 'unknown'
        else:
            key = _gpo_record_key(root, self.gpo_info.name,
                                  self.gpo_info.cache_source)
            version = str(self.gpo_info.version)
            if not key:
                raise branch_filter.BranchFilterError(
                    'Cannot identify GPO skipped by the branch filter')
        metadata[key] = {
            'Reason': 'branch-mismatch', 'CurrentBranch': current,
            'AllowedBranches': list(allowed), 'Version': version,
        }

    def _merge_preferences(self, scope, strict, settings):
        for preference_name, preference_path in settings.items():
            if preference_name == 'regpol' or not preference_path:
                continue
            try:
                preference_type = get_preftype(preference_path)
                log('D28' if scope == 'machine' else 'D29', {'pref': preference_type.value})
                preference_parser = get_parser(preference_type)
                preference_merger = get_merger(preference_type)
                preference_objects = preference_parser(preference_path)
                origin = getattr(self, 'policy_origin', None)
                if origin and isinstance(preference_objects, (list, tuple)):
                    for item in preference_objects:
                        item.policy_origin = origin
                preference_merger(self.storage, preference_objects, self.name, self.guid)
            except NotImplementedError as exc:
                log('W60', {'gpt': self.name, 'scope': scope,
                            'preference': preference_name, 'reason': str(exc)})
            except Exception as exc:
                if strict:
                    raise
                log('E28' if scope == 'machine' else 'E29',
                    {'gpt': self.name, 'preference': preference_name, 'msg': str(exc)})

    def merge_machine(self, strict=False):
        '''
        Merge machine settings to storage.
        '''
        add_to_dict(self.path, None, self.gpo_info)
        try:
            if self._merge_registry('machine'):
                settings = self._settings_for('machine', strict)
                self._merge_preferences('machine', strict, settings)
        except branch_filter.BranchFilterError:
            raise
        except Exception as exc:
            logdata = {}
            logdata['gpt'] = self.name
            logdata['msg'] = str(exc)
            log('E28', logdata)
            if strict:
                raise

    def merge_user(self, strict=False):
        '''
        Merge user settings to storage.
        '''
        add_to_dict(self.path, self.username, self.gpo_info)
        try:
            if self._merge_registry('user'):
                settings = self._settings_for('user', strict)
                self._merge_preferences('user', strict, settings)
        except branch_filter.BranchFilterError:
            raise
        except Exception as exc:
            logdata = {}
            logdata['gpt'] = self.name
            logdata['msg'] = str(exc)
            log('E29', logdata)
            if strict:
                raise

def _find_strict(search_path, name, is_expected_type):
    matches = [entry for entry in os.listdir(search_path) if entry.casefold() == name.casefold()]
    if len(matches) > 1:
        raise ValueError('Ambiguous policy file or directory')
    if matches:
        path = os.path.join(search_path, matches[0])
        if not is_expected_type(os.stat(path).st_mode):
            raise ValueError('Unexpected policy file or directory type')
        return path
    return None


def find_dir(search_path, name, *, strict=False):
    '''
    Attempt for case-insensitive search of directory

    :param search_path: Path to get file list from
    :param name: Name of the directory to search for
    '''
    if not search_path:
        return None
    if strict:
        return _find_strict(search_path, name, stat.S_ISDIR)

    try:
        file_list = os.listdir(search_path)
        for entry in file_list:
            dir_path = os.path.join(search_path, entry)
            if os.path.isdir(dir_path) and name.lower() == str(entry).lower():
                return dir_path
    except Exception as exc:
        log('D276', {'path': search_path, 'name': name, 'exc': str(exc)})

    return None

def find_file(search_path, name, *, strict=False):
    '''
    Attempt for case-insensitive file search in directory.
    '''
    if not search_path:
        return None

    if not name:
        return None
    if strict:
        return _find_strict(search_path, name, stat.S_ISREG)

    try:
        file_list = os.listdir(search_path)
        for entry in file_list:
            file_path = os.path.join(search_path, entry)
            if os.path.isfile(file_path) and name.lower() == str(entry).lower():
                return file_path
    except Exception as exc:
        log('D277', {'path': search_path, 'name': name, 'exc': str(exc)})

    return None

def find_preferences(search_path):
    '''
    Find 'Preferences' directory
    '''
    if not search_path:
        return None

    return find_dir(search_path, 'Preferences')

def find_preffile(search_path, prefname, *, strict=False):
    '''
    Find file with path like Preferences/prefname/prefname.xml
    '''
    # Look for 'Preferences' directory
    prefdir = (find_dir(search_path, 'Preferences', strict=True) if strict
               else find_preferences(search_path))

    if not prefdir:
        return None

    # Then search for preference directory
    pref_dir = find_dir(prefdir, prefname, strict=strict)
    file_name = '{}.xml'.format(prefname)
    # And then try to find the corresponding file.
    pref_file = find_file(pref_dir, file_name, strict=strict)

    return pref_file

def lp2gpt():
    '''
    Convert local-policy to full-featured GPT.
    '''
    lppath = os.path.join(local_policy_path(), 'Machine/Registry.pol.xml')

    # Load settings from XML PolFile
    polparser = GPPolParser()
    polfile = util.preg.load_preg(lppath)
    polparser.pol_file = polfile

    # Create target default policy directory if missing
    destdir = os.path.join(local_policy_cache(), 'Machine')
    os.makedirs(destdir, exist_ok=True)

    # Write PReg
    polparser.write_binary(os.path.join(destdir, 'Registry.pol'))

def get_local_gpt():
    '''
    Convert default policy to GPT and create object out of it.
    '''
    log('D25')
    lp2gpt()
    local_policy = gpt(str(local_policy_cache()))
    local_policy.set_name('Local Policy')

    return local_policy
