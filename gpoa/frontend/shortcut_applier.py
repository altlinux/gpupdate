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

import subprocess
import shutil
import hashlib
import os

from gpt.shortcuts import shortcut
from util.logging import log
from util.util import get_homedir, get_user_info, homedir_exists, string_to_literal_eval
from util.windows_vars import expand_windows_var
from pathlib import Path

from .applier_frontend import applier_frontend, check_enabled
from storage.gpp_state import GppStateManager, get_element_type_name, cleanup_shortcut
from gpoa_lib.applier_result import ApplierResult, ItemStatus, RESULT_SUCCESS
from gpoa_lib.storage.dconf_registry import Dconf_registry, _filter_objects
from gpoa_lib.storage.gpp_state import _gpo_identity, _same_preference
from gpoa_lib.util.preference_paths import shortcut_target


def storage_get_shortcuts(storage, username=None, shortcuts_machine=None):
    '''
    Query storage for shortcuts' rows for username.
    '''
    shortcut_objs = storage.get_shortcuts(username)
    shortcuts = []
    if username and shortcuts_machine:
        shortcut_objs += shortcuts_machine

    for sc in shortcut_objs:
        if username:
            sc.set_expanded_path(expand_windows_var(sc.path, username))
        shortcuts.append(sc)

    return shortcuts


def cleanup_removed_shortcuts(state_manager, shortcuts, username=None):
    current = [dict(sc) for sc in shortcuts if not getattr(sc, 'disabled', False)]
    protected = {shortcut_target(sc['dest'], username) for sc in current if sc.get('dest')}
    state_manager.cleanup_removed('Shortcuts', current,
        lambda element, user: cleanup_shortcut(element, user, protected=protected))


def apply_shortcut(shortcut, username=None, state_manager=None):
    '''
    Apply the single shortcut file to the disk.

    :username: None means working with machine variables and paths
    '''
    dest_abspath = shortcut.dest
    if not dest_abspath.startswith('/') and not dest_abspath.startswith('%'):
        dest_abspath = '%HOME%/' + dest_abspath
    logdata = {'shortcut': dest_abspath, 'for': username}
    log('D105', logdata)
    dest_abspath = str(shortcut_target(shortcut.dest, username))

    # Check that we're working for user, not on global system level
    if username:
        # Check that link destination path starts with specification of
        # user's home directory
        if dest_abspath.startswith(get_homedir(username)):
            # Don't try to operate on non-existent directory
            if not homedir_exists(username):
                logdata = {'user': username, 'dest_abspath': dest_abspath}
                log('W7', logdata)
                return None
        else:
            logdata = {'user': username, 'bad path': dest_abspath}
            log('W8', logdata)
            return None

    if '%' in dest_abspath:
        logdata = {'dest_abspath': dest_abspath}
        log('E53', logdata)
        return None

    if not dest_abspath.startswith('/'):
        logdata = {'dest_abspath': dest_abspath}
        log('E54', logdata)
        return None
    logdata = {'file': dest_abspath}
    logdata['with_action'] = shortcut.action
    log('D106', logdata)
    written = shortcut.apply_desktop(dest_abspath)
    if written:
        mark_shortcut_trusted(dest_abspath, username)


def mark_shortcut_trusted(dest, username):
    '''Set desktop-specific trust metadata only for a file we just wrote.'''
    try:
        if not username or get_user_info(username).pw_uid != os.geteuid():
            return
        path = Path(dest)
        home = Path(get_homedir(username)).resolve()
        if path.is_symlink() or not path.is_file() or home not in path.resolve().parents:
            return
        gio = shutil.which('gio')
        if not gio:
            return
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        # GNOME uses a trust flag; XFCE verifies a checksum of the final content.
        for attribute, value in (('metadata::trusted', 'true'),
                                 ('metadata::xfce-exe-checksum', checksum)):
            command = [gio, 'set', '-t', 'string', str(path), attribute, value]
            try:
                result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, check=False, timeout=15)
                logdata = {'command': command, 'gio_out': (result.stderr or result.stdout or '').strip()}
                log('D238' if result.returncode else 'D239', logdata)
            except (OSError, subprocess.TimeoutExpired) as exc:
                log('D238', {'command': command, 'gio_out': str(exc)})
    except Exception as exc:
        log('E81', {'file': dest, 'exc': str(exc)})


class shortcut_applier(applier_frontend):
    __module_name = 'ShortcutsApplier'
    __module_experimental = False
    __module_enabled = True

    def __init__(self, storage):
        self.storage = storage
        self.__module_enabled = check_enabled(
              self.storage
            , self.__module_name
            , self.__module_experimental
        )
        self.state_manager = GppStateManager()

    def run(self):
        # Cleanup removed elements with removePolicy
        shortcuts = storage_get_shortcuts(self.storage)
        cleanup_removed_shortcuts(self.state_manager, shortcuts)

        # Apply current elements
        if shortcuts:
            for sc in shortcuts:
                if sc.disabled:
                    continue
                element_type = get_element_type_name(sc)
                sc_dict = dict(sc)
                apply_once = getattr(sc, 'apply_once', False)
                bypass_errors = getattr(sc, 'bypass_errors', False)
                if apply_once:
                    if self.state_manager.should_skip(sc_dict, element_type, sc):
                        logdata = {'uid': getattr(sc, 'uid', 'unknown')}
                        log('D240', logdata)
                        continue
                try:
                    apply_shortcut(sc)
                    if apply_once:
                        self.state_manager.mark_applied(sc_dict, element_type, element_obj=sc)
                except Exception as exc:
                    if not bypass_errors:
                        raise
                    logdata = {'uid': getattr(sc, 'uid', 'unknown'), 'exc': str(exc)}
                    log('W47', logdata)
            if len(shortcuts) > 0:
                # According to ArchWiki - this thing is needed to rebuild MIME
                # type cache in order file bindings to work. This rebuilds
                # databases located in /usr/share/applications and
                # /usr/local/share/applications
                subprocess.check_call(['/usr/bin/update-desktop-database'])
        else:
            log('D100')

    def apply(self):
        if self.__module_enabled:
            log('D98')
            self.run()
            return ApplierResult.applied('shortcuts', [ItemStatus(key='shortcuts', action='create', result=RESULT_SUCCESS)])
        else:
            log('D99')
            return ApplierResult.skipped('shortcuts')

class shortcut_applier_user(applier_frontend):
    __module_name = 'ShortcutsApplierUser'
    __module_experimental = False
    __module_enabled = True
    __REGISTRY_PATH_SHORTCATSMERGE= '/Software/BaseALT/Policies/GPUpdate/ShortcutsMerge'
    __DCONF_REGISTRY_PATH_PREFERENCES_MACHINE = 'Software/BaseALT/Policies/Preferences/Machine'

    def __init__(self, storage, username):
        self.storage = storage
        self.username = username
        self.__module_enabled = check_enabled(self.storage, self.__module_name, self.__module_experimental)
        self.state_manager = GppStateManager(username)
        if self.__module_enabled and self.check_enabled_shortcuts_merge():
            merged = self.get_machine_shortcuts() or []
            for sc in merged:
                self.state_manager.current_gpos.add(_gpo_identity(dict(sc)))
                if not any(_same_preference(dict(old), dict(sc))
                           for old in Dconf_registry.shortcuts):
                    Dconf_registry.shortcuts.append(sc)

    def get_machine_shortcuts(self):
        result = []
        try:
            if getattr(self.storage, '_contextual', False) is True:
                _, complete = self.storage.machine_policy_context()
                if not complete:
                    raise ValueError('Merged shortcuts require a complete Machine snapshot')
                storage_machine_dict = self.storage.get_policy_data()
            else:
                storage_machine_dict = self.storage.get_dictionary_from_dconf_file_db()
            machine_shortcuts = storage_machine_dict.get(
                self.__DCONF_REGISTRY_PATH_PREFERENCES_MACHINE, {}).get('Shortcuts', [])
            shortcut_objs = string_to_literal_eval(machine_shortcuts)
            if not isinstance(shortcut_objs, list) or not all(isinstance(obj, dict) for obj in shortcut_objs):
                raise ValueError('Invalid Machine shortcut preferences')
            for obj in shortcut_objs:
                result.append(shortcut.from_machine_dict(obj))
        except Exception as exc:
            if getattr(self.storage, '_contextual', False) is True:
                raise
            log('D207', {'exc': str(exc)})
            return None
        return _filter_objects(result, self.username)

    def check_enabled_shortcuts_merge(self):
        return self.storage.get_key_value(self.__REGISTRY_PATH_SHORTCATSMERGE)

    def run(self, in_usercontext):
        shortcuts = storage_get_shortcuts(self.storage, self.username)

        if shortcuts:
            # Apply current elements first
            for sc in shortcuts:
                if sc.disabled:
                    continue
                element_type = get_element_type_name(sc)
                sc_dict = dict(sc)
                apply_once = getattr(sc, 'apply_once', False)
                bypass_errors = getattr(sc, 'bypass_errors', False)
                if apply_once:
                    if self.state_manager.should_skip(sc_dict, element_type, sc):
                        logdata = {'uid': getattr(sc, 'uid', 'unknown')}
                        log('D240', logdata)
                        continue
                try:
                    if bool(in_usercontext) != bool(sc.is_usercontext()):
                        continue
                    if in_usercontext and sc.is_usercontext():
                        apply_shortcut(sc, self.username)
                    if not in_usercontext and not sc.is_usercontext():
                        apply_shortcut(sc, self.username)
                    if apply_once:
                        self.state_manager.mark_applied(sc_dict, element_type, element_obj=sc)
                except Exception as exc:
                    if not bypass_errors:
                        raise
                    logdata = {'uid': getattr(sc, 'uid', 'unknown'), 'exc': str(exc)}
                    log('W47', logdata)

        else:
            logdata = {'username': self.username}
            log('D100', logdata)
        # Also clean up when the last effective shortcut disappeared.
        if not in_usercontext:
            cleanup_removed_shortcuts(self.state_manager, shortcuts, self.username)

    def user_context_apply(self):
        if self.__module_enabled:
            log('D101')
            self.run(True)
            return ApplierResult.applied('shortcuts_user', [ItemStatus(key='shortcuts', action='create', result=RESULT_SUCCESS)])
        else:
            log('D102')
            return ApplierResult.skipped('shortcuts_user')

    def apply(self, **kwargs):
        return self.admin_context_apply()

    def admin_context_apply(self):
        if self.__module_enabled:
            log('D103')
            self.run(False)
            return ApplierResult.applied('shortcuts_user', [ItemStatus(key='shortcuts', action='create', result=RESULT_SUCCESS)])
        else:
            log('D104')
            return ApplierResult.skipped('shortcuts_user')
