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


from ...util.arguments import (
      FileAction
    , action_letter2enum
)
from .folder import str2bool
from ...util.logging import log
from ...util.secure_paths import (
      get_secure_permission
    , get_secure_dir_permission
    , get_secure_ownership
    , get_secure_dir_ownership
)
import shutil
from pathlib import Path
from ...util.windows_vars import expand_windows_var
from ...util.util import get_homedir, get_user_info
from ...util.exceptions import NotUNCPathError
from ...util.paths import UNCPath
from ...util.preference_paths import hidden_target
import fnmatch
import pwd
import grp
import os
import tempfile

class Files_cp:
    def __init__(self, file_obj, file_cache, exe_check, username=None, secure_permissions=True):
        self.file_cache = file_cache
        self.file_obj = file_obj
        self.managed_targets = list(getattr(file_obj, 'managed_targets', []))
        file_obj.managed_targets = list(self.managed_targets)
        self.exe_check = exe_check
        self.secure_permissions = secure_permissions
        targetPath = expand_windows_var(file_obj.targetPath, username).replace('\\', '/')
        self.targetPath = check_target_path(targetPath, username)
        if not self.targetPath:
            raise ValueError('File preference has no target path')
        self.fromPath = (expand_windows_var(file_obj.fromPath, username).replace('\\', '/')
                        if file_obj.fromPath else None)
        self.isTargetPathDirectory = False
        self.action = action_letter2enum(file_obj.action)
        self.readOnly = str2bool(file_obj.readOnly)
        self.archive = str2bool(file_obj.archive)
        self.hidden = str2bool(file_obj.hidden)
        self.suppress = str2bool(file_obj.suppress)
        self.executable = str2bool(file_obj.executable)
        self.username = username
        self.pw = get_user_info(username) if username else None
        self.fromPathFiles = []
        if self.fromPath:
            if targetPath[-1] == '/' or self.is_pattern(Path(self.fromPath).name):
                self.isTargetPathDirectory = True
            if self.action != FileAction.DELETE:
                self.get_list_files()
        if self.action != FileAction.DELETE and not self.fromPathFiles:
            raise FileNotFoundError('No source files found for {}'.format(self.fromPath))
        self.act()

    def get_target_file(self, targetPath:Path, fromFile:str) -> Path:
        try:
            if fromFile:
                fromFileName = Path(fromFile).name
                if self.isTargetPathDirectory:
                    targetPath.mkdir(parents = True, exist_ok = True)
                    self._set_secure_dir_mode(targetPath)
                else:
                    targetPath.parent.mkdir(parents = True, exist_ok = True)
                    self._set_secure_dir_mode(targetPath.parent)
                    targetPath = targetPath.parent
                    fromFileName = self.targetPath.name
                return hidden_target(targetPath / fromFileName, self.hidden)

            else:
                return hidden_target(targetPath, self.hidden)
        except Exception as exc:
            logdata = {}
            logdata['targetPath'] = targetPath
            logdata['fromFile'] = fromFile
            logdata['exc'] = exc
            log('D163', logdata)
            raise

        return None

    def copy_target_file(self, targetFile:Path, fromFile:str):
        try:
            uri_path = UNCPath(fromFile)
            self.file_cache.store(fromFile, targetFile, checked=True)
        except NotUNCPathError as exc:
            fromFilePath = Path(fromFile)
            targetFile.write_bytes(fromFilePath.read_bytes())
        except Exception as exc:
            logdata = {}
            logdata['targetFile'] = targetFile
            logdata['fromFile'] = fromFile
            logdata['exc'] = exc
            log('W15', logdata)
            raise

    def set_exe_file(self, targetFile, fromFile):
        if self.executable:
            return True
        if Path(fromFile).suffix in self.exe_check.get_list_markers():
            targetPath = targetFile.parent
            for i in self.exe_check.get_list_paths():
                if targetPath == Path(i):
                    return True
        return False

    def set_mod_file(self, targetFile, fromFile):
        if not targetFile.is_file():
            return
        if self.secure_permissions:
            secure_mode = get_secure_permission(str(targetFile), self.username)
            if secure_mode is not None:
                shutil.os.chmod(targetFile, secure_mode)
                logdata = {'path': str(targetFile), 'mode': oct(secure_mode)}
                log('D260', logdata)
                self._set_secure_ownership(targetFile)
                return
        if self.set_exe_file(targetFile, fromFile):
            if self.readOnly:
                shutil.os.chmod(targetFile, 0o555)
            else:
                shutil.os.chmod(targetFile, 0o755)
        else:
            if self.readOnly:
                shutil.os.chmod(targetFile, 0o444)
            else:
                shutil.os.chmod(targetFile, 0o644)

    def _set_secure_dir_mode(self, dirpath):
        if not self.secure_permissions:
            return
        dir_mode = get_secure_dir_permission(str(dirpath), self.username)
        if dir_mode is not None:
            try:
                shutil.os.chmod(dirpath, dir_mode)
                logdata = {'path': str(dirpath), 'mode': oct(dir_mode)}
                log('D260', logdata)
                self._set_secure_ownership(dirpath)
            except OSError as exc:
                log('D289', {'exc': str(exc)})

    def _set_secure_ownership(self, targetPath):
        secure_own = get_secure_ownership(str(targetPath), self.username)
        if secure_own is None:
            dir_own = get_secure_dir_ownership(str(targetPath), self.username)
            if dir_own is not None:
                secure_own = dir_own
        if secure_own is None:
            return
        owner_user, owner_group = secure_own
        try:
            uid = pwd.getpwnam(owner_user).pw_uid
            gid = grp.getgrnam(owner_group).gr_gid
            stat_info = targetPath.stat()
            if stat_info.st_uid != uid or stat_info.st_gid != gid:
                shutil.os.chown(targetPath, uid, gid)
                logdata = {'path': str(targetPath), 'user': owner_user, 'group': owner_group}
                log('D262', logdata)
        except (KeyError, OSError) as exc:
            log('D290', {'exc': str(exc)})

    def _create_action(self):
        logdata = {}
        for fromFile in self.fromPathFiles:
            targetFile = None

            try:
                targetFile = self.get_target_file(self.targetPath, fromFile)
                if targetFile and not targetFile.exists():
                    self.copy_target_file(targetFile, fromFile)
                    if self.username:
                        group_name = grp.getgrgid(self.pw.pw_gid).gr_name
                        chown_home_path(targetFile, username=self.username, group=group_name)
                    self.set_mod_file(targetFile, fromFile)
                    self._record_target(targetFile)
                    logdata['File'] = targetFile
                    log('D191', logdata)
            except Exception as exc:
                logdata['exc'] = exc
                logdata['fromPath'] = fromFile
                logdata['targetPath'] = self.targetPath
                logdata['targetFile'] = targetFile
                log('D164', logdata)
                raise

    def _delete_action(self):
        list_target = [self.targetPath.name]
        if self.is_pattern(self.targetPath.name) and self.targetPath.parent.exists() and self.targetPath.parent.is_dir():
            list_target = fnmatch.filter([str(x.name) for x in self.targetPath.parent.iterdir() if x.is_file()], self.targetPath.name)
        logdata = {}
        for targetFile in list_target:
            targetFile = self.targetPath.parent.joinpath(targetFile)
            try:
                if targetFile.exists():
                    targetFile.unlink()
                    logdata['File'] = targetFile
                    log('D193', logdata)

            except Exception as exc:
                logdata['exc'] = exc
                logdata['targetPath'] = self.targetPath
                logdata['targetFile'] = targetFile
                log('D165', logdata)
                raise

    def _update_action(self):
        logdata = {}
        for fromFile in self.fromPathFiles:
            targetFile = self.get_target_file(self.targetPath, fromFile)
            try:
                self.copy_target_file(targetFile, fromFile)
                if self.username:
                    # A user preference may legitimately target a system directory.
                    # Only home descendants are transferred by chown_home_path.
                    if not self.targetPath.is_dir():
                        shutil.chown(targetFile, self.username)
                    group_name = grp.getgrgid(self.pw.pw_gid).gr_name
                    chown_home_path(targetFile, username=self.username, group=group_name)
                self.set_mod_file(targetFile, fromFile)
                self._record_target(targetFile)
                logdata['File'] = targetFile
                log('D192', logdata)
            except Exception as exc:
                logdata['exc'] = exc
                logdata['fromPath'] = self.fromPath
                logdata['targetPath'] = self.targetPath
                logdata['targetFile'] = targetFile
                log('D166', logdata)
                raise

    def act(self):
        if self.action == FileAction.CREATE:
            self._create_action()
        if self.action == FileAction.UPDATE:
            self._update_action()
        if self.action == FileAction.DELETE:
            self._delete_action()
        if self.action == FileAction.REPLACE:
            self._replace_action()

    def _replace_action(self):
        # Each wildcard member is published independently, after acquisition.
        for source in self.fromPathFiles:
            target = self.get_target_file(self.targetPath, source)
            fd, name = tempfile.mkstemp(prefix='.gpupdate-', dir=target.parent)
            os.close(fd)
            staged = Path(name)
            try:
                self.copy_target_file(staged, source)
                os.replace(staged, target)
                if self.username:
                    group = grp.getgrgid(self.pw.pw_gid).gr_name
                    chown_home_path(target, self.username, group)
                self.set_mod_file(target, source)
                self._record_target(target)
            finally:
                staged.unlink(missing_ok=True)

    def _record_target(self, target):
        path = str(target.absolute())
        if path not in self.managed_targets:
            self.managed_targets.append(path)
        self.file_obj.managed_targets = list(self.managed_targets)

    def is_pattern(self, name):
        if name.find('*') != -1 or name.find('?') != -1:
            return True
        else:
            return False

    def get_list_files(self):
        logdata = {}
        logdata['targetPath'] = str(self.targetPath)
        fromFilePath = Path(self.fromPath)
        if not self.is_pattern(fromFilePath.name):
            self.fromPathFiles.append(self.fromPath)
        else:
            fromPathDir = self.fromPath[:self.fromPath.rfind('/')]

            try:
                uri_path = UNCPath(fromPathDir)
                ls_files = self.file_cache.get_ls_smbdir(fromPathDir, checked=True)
                if ls_files:
                    filtered_ls_files = fnmatch.filter(ls_files, fromFilePath.name)
                    if filtered_ls_files:
                        self.fromPathFiles = [fromPathDir + '/' + file_s for file_s in filtered_ls_files]
            except NotUNCPathError as exc:
                try:
                    exact_path = Path(fromPathDir)
                    if exact_path.is_dir():
                        self.fromPathFiles = [str(fromFile) for fromFile in exact_path.iterdir()
                                              if fromFile.is_file()
                                              and fnmatch.fnmatch(fromFile.name, fromFilePath.name)]
                except Exception as exc:
                    logdata['fromPath'] = self.fromPath
                    logdata['exc'] = exc
                    log('W3316', logdata)
                    raise
            except Exception as exc:
                logdata['fromPath'] = self.fromPath
                logdata['exc'] = exc
                log('W3317', logdata)
                raise

def check_target_path(path_to_check, username = None):
    '''
    Function for checking the correctness of the path
    '''
    if not path_to_check:
        return None

    checking = Path(path_to_check)
    rootpath = Path('/')
    if username:
        rootpath = Path(get_homedir(username))

    return rootpath.joinpath(checking)

class Execution_check():

    __extension_marker_key_name = 'ExtensionMarker'
    __marker_usage_path_key_name = 'MarkerUsagePath'
    __hklm_branch = 'Software\\BaseALT\\Policies\\GroupPolicies\\Files'

    def __init__(self, storage):
        extension_marker_branch = '{}\\{}%'.format(self.__hklm_branch, self.__extension_marker_key_name)
        marker_usage_path_branch = '{}\\{}%'.format(self.__hklm_branch, self.__marker_usage_path_key_name)
        self.extension_marker = storage.filter_hklm_entries(extension_marker_branch)
        self.marker_usage_path = storage.filter_hklm_entries(marker_usage_path_branch)
        self.list_paths = self._strings(self.marker_usage_path)
        self.list_markers = self._strings(self.extension_marker)

    @staticmethod
    def _strings(entries):
        result = []
        for entry in entries:
            values = entry.data if isinstance(entry.data, (list, tuple)) else (entry.data,)
            result.extend(value for value in values if isinstance(value, str))
        return result

    def get_list_paths(self):
        return self.list_paths

    def get_list_markers(self):
        return self.list_markers


def chown_home_path(path: Path, username: str, group: str) -> None:
    """
    Change ownership (user and group) of the given path and all its parent
    directories up to (but NOT including) the user's home directory.

    If the path is not inside the user's home directory, do nothing.

    :param path: Path to a file or directory.
    :param user: Username to set as owner.
    :param group: Group name to set as group.
    """
    path = path.resolve()
    home_root = Path(get_homedir(username))

    # Check if the path is inside user's home directory
    if home_root not in path.parents:
        return  # Not inside user's home - do nothing

    # Walk upwards from the given path until just above home_root
    current = path
    while True:
        if current == home_root:
            break  # do not change ownership of the home directory itself
        shutil.chown(current, user=username, group=group)
        if current.parent == current:  # Safety check: reached root (/)
            break
        current = current.parent
