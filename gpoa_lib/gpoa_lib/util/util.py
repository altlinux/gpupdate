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


import ast
import os
from pathlib import Path
import pwd
import re
import subprocess
from datetime import datetime, timezone
from functools import lru_cache

from .logging import log
from .samba import smbopts


def utc_to_local(utc_str):
    '''
    Convert UTC datetime string to local timezone string.
    Windows GPP stores changed timestamp in UTC format like "2026-04-14 08:21:48".
    This function converts it to local timezone.

    :param utc_str: UTC datetime string in format "YYYY-MM-DD HH:MM:SS"
    :return: Local datetime string in format "DD.MM.YYYY HH:MM:SS", or original string on error
    '''
    if not utc_str:
        return utc_str
    try:
        dt_utc = datetime.strptime(utc_str, '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
        dt_local = dt_utc.astimezone()
        return dt_local.strftime('%d.%m.%Y %H:%M:%S')
    except (ValueError, TypeError):
        return utc_str


def get_machine_name():
    '''
    Get localhost name looking like DC0$
    '''
    loadparm = smbopts()
    result = loadparm.get_machine_name()

    return result


def is_machine_name(name):
    '''
    Check if supplied username is machine name in fact.
    '''
    return name == get_machine_name()


def traverse_dir(root_dir):
    '''
    Recursively fetch all files from directory and its subdirectories.
    '''
    filelist = []
    for root, dirs, files in os.walk(root_dir):
        for filename in files:
            filelist.append(os.path.join(root, filename))
    return filelist


@lru_cache(maxsize=128)
def get_user_info(username):
    '''
    Get user information with caching.
    '''
    try:
        return pwd.getpwnam(username)
    except KeyError as exc:
        # Clear cache to retry on next call
        get_user_info.cache_clear()
        # Log the error for debugging
        from .logging import log
        logdata = {'username': username, 'exception': str(exc)}
        log('D237', logdata)
        raise

def get_homedir(username):
    '''
    Query password database for user's home directory.
    '''
    return get_user_info(username).pw_dir

def homedir_exists(username):
    '''
    Check that home directory exists for specified user.

    :param username: string representing user name to work with
    :return: True in case home directory exists and False otherwise
    '''
    hd = Path(get_homedir(username))

    if hd.exists() and hd.is_dir():
        return True

    return False

def mk_homedir_path(username, homedir_path):
    '''
    Create a relative subdirectory below an existing user's $HOME.

    Only newly created directories receive the user's ownership. Absolute
    paths, parent traversal and symlink components are not followed.
    '''
    parts = homedir_path.split('/')
    if homedir_path.startswith('/') or '..' in parts or '\0' in homedir_path:
        raise ValueError('Home subdirectory must be a relative path without parent traversal')
    user_info = get_user_info(username)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    directory_fd = os.open(user_info.pw_dir, flags)
    try:
        for part in parts:
            if part in ('', '.'):
                continue
            created = False
            try:
                os.mkdir(part, dir_fd=directory_fd)
                created = True
            except FileExistsError:
                pass
            child_fd = os.open(part, flags, dir_fd=directory_fd)
            try:
                if created:
                    os.fchown(child_fd, user_info.pw_uid, user_info.pw_gid)
            except BaseException:
                os.close(child_fd)
                raise
            os.close(directory_fd)
            directory_fd = child_fd
    finally:
        os.close(directory_fd)

def runcmd(command_name):
    '''
    Run application.
    '''
    try:
        with subprocess.Popen(command_name, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            value = proc.stdout.read().decode('utf-8')
            proc.wait(timeout=30)
            rc = proc.returncode
            return (rc, value)
    except Exception as exc:
        log('D318', {'command': str(command_name), 'exc': str(exc)})

def get_backends():
    '''
    Get the list of backends supported by GPOA
    '''
    return ['local', 'samba', 'freeipa']

def get_default_policy_name():
    '''
    Determine the preferred Local Policy template name according to
    ALT distribution type
    '''
    localpolicy = 'workstation'
    dcpolicy = 'ad-domain-controller'

    try:
        if smbopts().get_server_role() == 'active directory domain controller':
            return dcpolicy
    except Exception as exc:
        log('D301', {'exc': str(exc)})

    try:
        release = '/etc/altlinux-release'
        if os.path.isfile(release):
            with open(release) as f:
                s = f.readline()
            if re.search('server', s, re.I):
                localpolicy = 'server'
    except Exception as exc:
        log('D302', {'exc': str(exc)})

    return localpolicy

def get_policy_entries(directory):
    '''
    Get list of directories representing "Local Policy" templates.
    '''
    filtered_entries = []
    if os.path.isdir(directory):
        entries = [os.path.join(directory, entry) for entry in os.listdir(directory)]

        for entry in entries:
            if os.path.isdir(os.path.join(entry)):
                if not os.path.islink(os.path.join(entry)):
                    if not entry.rpartition('/')[2] == 'default':
                        filtered_entries.append(entry)

    return filtered_entries

def get_policy_variants():
    '''
    Get the list of local policy variants deployed on this system.
    Please note that is case overlapping names the names in
    /etc/local-policy must override names in /usr/share/local-policy
    '''
    policy_dir = '/usr/share/local-policy'
    etc_policy_dir = '/etc/local-policy'

    system_policies = get_policy_entries(policy_dir)
    user_policies = get_policy_entries(etc_policy_dir)

    general_listing = []
    general_listing.extend(system_policies)
    general_listing.extend(user_policies)

    return general_listing

def string_to_literal_eval(string):
    if not isinstance(string, str):
        return string
    if not string:
        return string
    try:
        return ast.literal_eval(string)
    except Exception:
        return string

def try_dict_to_literal_eval(string):
    """Quietly probe text for an optional dictionary literal."""
    if not isinstance(string, str) or not string:
        return None
    try:
        literaleval = ast.literal_eval(string)
        if isinstance(literaleval ,dict):
            return literaleval
        else:
            return None
    except Exception:
        return None

def touch_file(filename):
    path = Path(filename)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()

def get_uid_by_username(username):
    try:
        user_info = get_user_info(username)
        return user_info.pw_uid
    except KeyError:
        return None


def get_policy_uid(username, is_machine=False):
    """Resolve a user target without falling back to the machine database."""
    if is_machine:
        return None
    uid = get_uid_by_username(username)
    if uid is None or uid <= 0:
        raise ValueError('User policy requires a resolvable non-root account: {}'.format(username))
    return uid

def add_prefix_to_keys(dictionary: dict, prefix: str='Previous/') -> dict:
    """
    Adds a prefix to each key in the dictionary.
    Args: Input dictionary whose keys need to be modified
    prefix string to be added to each key. Defaults to 'Previous/'
    Returns: New dictionary with modified keys having the specified prefix
    """
    from .browser_policy import is_browser_json_value

    result = {}
    for key, value in dictionary.items():
        new_key = f'{prefix}{key}'
        if isinstance(value, dict):
            result[new_key] = {
                deep_key: clean_data(val) if isinstance(val, str)
                and not is_browser_json_value(key, val) else val
                for deep_key, val in value.items()
            }
        else:
            result[new_key] = value
    return result


def remove_keys_with_prefix(dictionary: dict, prefix: tuple=('Previous/', 'Source/')) -> dict:
    """
    Removes all keys that start with the specified prefix from the dictionary.
    By default, removes keys starting with 'Previous/' and 'Source/' prefix.
    """
    return {key: value for key, value in dictionary.items() if not key.startswith(prefix)}

def remove_prefix_from_keys(dictionary: dict, prefix: str) -> dict:
    """
    Removes the specified prefix from the keys of the dictionary.
    If a key starts with the prefix, it is removed.
    """
    return {key[len(prefix):] if key.startswith(prefix) else key: value for key, value in dictionary.items()}


def get_trans_table():
    return str.maketrans({
                    '\n': '',
                    '\r': '',
                    '"': "'",
                    '\\': '\\\\'
                    })

def clean_data(data):
    try:
        cleaned_string = data.translate(get_trans_table())
        return cleaned_string
    except Exception as exc:
        log('D275', {'exc': str(exc)})

def check_local_user_exists(username):
    """
    Checks if a local user with the given username exists on a Linux system.
    """
    try:
        # Try to get user information from the password database
        get_user_info(username)
        return True
    except Exception as exc:
        log('D317', {'username': username, 'exc': str(exc)})
        return False
