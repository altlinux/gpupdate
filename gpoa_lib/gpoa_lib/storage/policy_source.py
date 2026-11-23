#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2026 BaseALT Ltd.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

"""Path rules shared by explicit administrative policy inputs."""

import copy
import os
from pathlib import Path
import re


def normalize_path(value):
    if not isinstance(value, str) or any(c in value for c in '\x00\r\n'):
        raise ValueError('Registry paths must be strings without control characters')
    parts = [part for part in value.replace('\\', '/').split('/') if part]
    if not parts or any(part in ('.', '..') for part in parts):
        raise ValueError('Invalid registry path')
    return '/'.join(parts)


def within_branch(path, branch):
    path, branch = path.casefold(), branch.casefold()
    return path == branch or path.startswith(branch + '/')


def validate_db_path(db_path, db_name=None, data=None):
    """Keep explicit file paths separate from named and in-memory sources."""
    if db_path is None:
        return None
    if db_name is not None or data is not None:
        raise ValueError('db_path cannot be combined with db_name or data')
    path = os.fspath(db_path)
    if (not isinstance(path, str) or not Path(path).is_absolute() or
            any(char in path for char in '\x00\r\n')):
        raise ValueError('db_path must be an absolute filesystem path')
    return str(Path(path))


def validate_registry_profile(registry_profile, db_name=None, data=None, db_path=None):
    """A profile is an explicit source, not a fallback for another source."""
    if type(registry_profile) is not bool:
        raise ValueError('registry_profile must be a boolean')
    if registry_profile and any(value is not None for value in (db_name, data, db_path)):
        raise ValueError('registry_profile cannot be combined with db_name, data or db_path')
    return registry_profile


def read_policy_data(data=None, db_name=None, uid=None, *, db_dir=Path('/etc/dconf/db'),
                     db_path=None, registry_profile=False,
                     profile_timeout=30, profile_worker=False, profile_branches=()):
    """Read a detached typed source; never fall back after a read failure."""
    validate_registry_profile(registry_profile, db_name, data, db_path)
    db_path = validate_db_path(db_path, db_name, data)
    if registry_profile:
        from .registry_profile import read_registry_profile
        from .windows_ca_policy import WINDOWS_CA_TRANSPORT, without_windows_ca_snapshot
        verify = any(within_branch(WINDOWS_CA_TRANSPORT, branch) or
                     within_branch(branch, WINDOWS_CA_TRANSPORT)
                     for branch in profile_branches)
        values = read_registry_profile(uid, timeout=profile_timeout, _worker=profile_worker,
                                       _verify_windows_ca=verify)
        return values if verify else without_windows_ca_snapshot(values)
    if data is not None:
        return copy.deepcopy(data)
    if db_path is None and (not isinstance(db_name, str) or
            not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]*', db_name) or
            db_name in ('.', '..')):
        raise ValueError('A policy dictionary or a valid dconf database name is required')
    if uid is not None and (type(uid) is not int or uid <= 0):
        raise ValueError('User context requires a positive integer UID')
    if db_path is None and db_name == 'policy' and uid is not None:
        db_name += str(uid)
    import gi
    gi.require_version('GLib', '2.0')
    gi.require_version('Gvdb', '1.0')
    from gi.repository import GLib, Gvdb
    from .dconf_registry import decode_dconf_path, decode_dconf_segment

    path = db_path if db_path is not None else str(Path(db_dir) / db_name)
    ok, contents = GLib.file_get_contents(path)
    if not ok:
        raise OSError('Cannot read dconf database: ' + path)
    table = Gvdb.Table.new_from_bytes(GLib.Bytes.new(contents), True)
    result = {}
    for key in table.get_names():
        value = table.get_value(key)
        if value is not None:
            section, _, leaf = normalize_path(key).rpartition('/')
            if section:
                section = decode_dconf_path(section)
                leaf = decode_dconf_segment(leaf)
                result.setdefault(section, {})[leaf] = value.unpack()
    return result


def select_policy_data(data, branches, keys=None):
    """Select declared branches/exact keys without flattening structured values."""
    branches = tuple(normalize_path(branch) for branch in branches)
    if not branches:
        raise ValueError('At least one input branch is required')
    selected = None
    if keys is not None:
        if not isinstance(keys, (list, tuple)) or not keys:
            raise ValueError('keys must be a nonempty list of exact registry keys')
        selected = [normalize_path(key).casefold() for key in keys]
        if len(set(selected)) != len(selected):
            raise ValueError('Duplicate selected registry keys')
        if any(not any(within_branch(key, branch) for branch in branches) for key in selected):
            raise ValueError('Selected keys are outside the declared registry branches')
    if not isinstance(data, dict):
        raise TypeError('Policy data must be a section dictionary')
    values = {}
    for raw_section, section_values in data.items():
        section = normalize_path(raw_section)
        if not isinstance(section_values, dict):
            raise TypeError('Policy sections must contain dictionaries')
        matches = [branch for branch in branches if within_branch(section, branch)]
        if not matches:
            continue
        branch = max(matches, key=len)
        canonical = '/'.join((branch, *section.split('/')[len(branch.split('/')):]))
        for leaf, value in section_values.items():
            if not isinstance(leaf, str) or not leaf or '/' in leaf or '\\' in leaf:
                raise ValueError('Registry value names must be single path components')
            full = normalize_path(section + '/' + leaf).casefold()
            if full in values:
                raise ValueError('Ambiguous policy key: ' + full)
            values[full] = canonical, leaf, value
    wanted = list(values) if selected is None else selected
    if not wanted:
        raise ValueError('No configured keys for the selected component')
    if any(key not in values for key in wanted):
        raise ValueError('A selected registry key is missing from the data source')
    result = {}
    for key in wanted:
        section, leaf, value = values[key]
        result.setdefault(section, {})[leaf] = copy.deepcopy(value)
    return result


def select_handler_data(data, branches, keys=None, *, selection_mode='exact',
                        required_keys=()):
    """Do not truncate the input of a whole-branch configuration writer."""
    selected = select_policy_data(data, branches, keys)
    selected_keys = {
        (section + '/' + leaf).casefold()
        for section, values in selected.items() for leaf in values}
    if any(key.casefold() not in selected_keys for key in required_keys):
        raise ValueError('A required application key is not selected')
    if keys is not None and selection_mode == 'branch':
        complete = select_policy_data(data, branches)
        complete_keys = {
            (section + '/' + leaf).casefold()
            for section, values in complete.items() for leaf in values}
        if selected_keys != complete_keys:
            raise ValueError('Handler requires all configured branch keys')
    return selected
