#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2026 BaseALT Ltd.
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


from ...util.arguments import (
      FileAction
    , action_letter2enum
)
from ...util.logging import log
from pathlib import Path
from ...util.windows_vars import expand_windows_var
from ...util.util import get_homedir
from ...util.gpoa_ini_parsing import GpoaConfigObj
from ...util.secure_paths import apply_secure_permissions, get_secure_settings, resolve_secure_settings
from ...util.secure_paths_config import load_secure_path_policy, is_reserved_path, SecurePathsError
from ...util.secure_paths_io import read_secure_file, write_secure_file, remove_secure_file


class Ini_file:
    def __init__(
        self,
        ini_obj,
        username=None,
        allow_empty_sections=False,
        allow_unquoted_commas=False,
        allow_special_chars=False,
        skip_if_matches=False,
        secure_permissions=True,
        write_empty_values=False,
        *,
        secure_path_policy=None,
    ):
        path = expand_windows_var(ini_obj.path, username).replace('\\', '/')
        if is_reserved_path(path):
            raise SecurePathsError('Secure-path configuration requires computer preflight')
        self.path = check_path(path, username)
        if self.path and is_reserved_path(self.path):
            raise SecurePathsError('Secure-path configuration requires computer preflight')
        self.modified = False
        self._valid = False
        if not self.path:
            logdata = {'path': ini_obj.path}
            log('D175', logdata)
            return
        self.action = action_letter2enum(ini_obj.action)
        self.section = ini_obj.get_original_value('section')
        self.key = ini_obj.get_original_value('property')
        self.value = ini_obj.get_original_value('value')
        self.allow_empty_sections = allow_empty_sections
        self.allow_unquoted_commas = allow_unquoted_commas
        self.allow_special_chars = allow_special_chars
        self.write_empty_values = write_empty_values
        self.skip_if_matches = skip_if_matches
        self.username = username
        self.secure_permissions = secure_permissions
        self.secure_path_policy = (load_secure_path_policy() if secure_path_policy is None
                                   else secure_path_policy)
        self.secure_settings = (
            get_secure_settings(self.path, username, policy=self.secure_path_policy)
            if secure_permissions else None
        )
        if self.secure_settings is not None:
            self.secure_settings = resolve_secure_settings(self.secure_settings)
        try:
            source = (read_secure_file(self.path) if self.secure_settings is not None else None)
            self.config = GpoaConfigObj(
                ((source or b'').splitlines(True) if self.secure_settings is not None
                 else str(self.path)),
                unrepr=False,
                allow_unquoted_commas=allow_unquoted_commas,
                allow_special_chars=allow_special_chars,
                write_empty_values=write_empty_values,
                **({'interpolation': False} if self.secure_settings is not None else {}),
            )
        except Exception as exc:
            logdata = {'exc': exc}
            log('D176', logdata)
            if self.secure_settings is not None:
                raise
            return

        self._valid = True
        self.act()

    def __bool__(self):
        return self._valid

    def _is_empty_section(self):
        if not self.section:
            return True
        return self.section.strip('"\'') == ''

    def _write_config(self):
        if self.secure_settings is None:
            self.config.write()
        else:
            write_secure_file(self.path, lambda stream: self.config.write(outfile=stream),
                              self.secure_settings)

    def _remove_file(self):
        if self.secure_settings is None:
            self.path.unlink()
        else:
            remove_secure_file(self.path)

    def _value_already_matches(self):
        if self.allow_empty_sections and self._is_empty_section():
            if self.key in self.config and self.config[self.key] == self.value:
                return True
        else:
            if self.section in self.config and self.key in self.config[self.section] and self.config[self.section][self.key] == self.value:
                return True
        return False

    def _create_action(self):
        if self.path.is_dir():
            return

        if self.skip_if_matches and self.action in (FileAction.CREATE, FileAction.UPDATE):
            if self._value_already_matches():
                section = (self.config if self.allow_empty_sections and self._is_empty_section()
                           else self.config[self.section])
                if (self.write_empty_values and self.value == '' and
                        self.config.empty_value_needs_normalization(section, self.key)):
                    # Normalize matching legacy entries without discarding comments.
                    self._write_config()
                    self.modified = True
                else:
                    logdata = {'path': str(self.path), 'section': self.section, 'key': self.key}
                    log('D250', logdata)
                return

        if self.allow_empty_sections and self._is_empty_section():
            self.config[self.key] = self.value
            if hasattr(self.config, 'inline_comments'):
                self.config.inline_comments[self.key] = ''
        else:
            if self.section not in self.config:
                self.config[self.section] = {}
            self.config[self.section][self.key] = self.value
            if hasattr(self.config[self.section], 'inline_comments'):
                self.config[self.section].inline_comments[self.key] = ''

        self._write_config()
        self.modified = True

    def _delete_action(self):
        if not self.path.exists() or self.path.is_dir():
            return

        if self.allow_empty_sections and self._is_empty_section():
            if self.key:
                if self.key in self.config:
                    self.config.pop(self.key)
                    self._write_config()
                    self.modified = True
            else:
                self._remove_file()
                self.modified = True
            return

        if not self.section:
            self._remove_file()
            self.modified = True
            return
        if self.section in self.config:
            if not self.key:
                self.config.pop(self.section)
            elif self.key in self.config[self.section]:
                self.config[self.section].pop(self.key)
        self._write_config()
        self.modified = True

    def act(self):
        try:
            if self.action == FileAction.CREATE:
                self._create_action()
            if self.action == FileAction.UPDATE:
                self._create_action()
            if self.action == FileAction.DELETE:
                self._delete_action()
            if self.action == FileAction.REPLACE:
                self._create_action()
            if self.secure_settings is not None and self.path.is_file():
                changed = apply_secure_permissions(
                    self.path, self.username, settings=self.secure_settings
                )
                self.modified = self.modified or changed
        except Exception as exc:
            logdata = {}
            logdata['action'] = self.action
            logdata['exc'] = exc
            log('W23', logdata)
            self._valid = False
            raise


def check_path(path_to_check, username = None):
    '''
    Function for checking the right path for Inifile
    '''
    checking = Path(path_to_check)
    if checking.exists():
        if username and path_to_check == '/':
            return Path(get_homedir(username))
        return checking
    #Check for path directory without '/nameIni' suffix
    elif (len(path_to_check.split('/')) > 2
          and Path(path_to_check.replace(path_to_check.split('/')[-1], '')).is_dir()):
        return checking
    elif username:
        target_path = Path(get_homedir(username))
        res = target_path.joinpath(path_to_check
                                    if path_to_check[0] != '/'
                                    else path_to_check[1:])
        return check_path(str(res))
    else:
        return False
