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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

"""Prepare administrative protection rules before ordinary preferences run."""

from contextlib import nullcontext
import io
import os
from pathlib import Path

from ..applier_result import ItemStatus, RESULT_SUCCESS, RESULT_SKIPPED
from ..util.gpoa_ini_parsing import GpoaConfigObj
from ..util.secure_paths_config import (CONFIG_PATH, SecurePathPolicy, SecurePathsError,
    MAX_CONFIG_BYTES, config_update_lock, is_control_path, read_secure_paths_text)
from ..util.secure_paths_io import write_secure_file, remove_secure_file
from ..util.windows_vars import expand_windows_var
from ..util.paths import UNCPath
from ..util.exceptions import NotUNCPathError
from ..util.preference_paths import hidden_target


def _value(entry, key, default=None):
    if isinstance(entry, dict):
        return entry.get(key, default)
    reader = getattr(entry, 'get_original_value', None)
    value = reader(key) if reader is not None else getattr(entry, key, None)
    return default if value is None else value


def _target(entry, config_path, username=None):
    path = expand_windows_var(_value(entry, 'path', ''), username).replace('\\', '/')
    return is_control_path(path, config_path)


def is_config_file_preference(entry, config_path=None, username=None):
    from .appliers.folder import str2bool
    path = expand_windows_var(_value(entry, 'targetPath', _value(entry, 'target', '')),
                              username).replace('\\', '/')
    source = _value(entry, 'fromPath', '').replace('\\', '/')
    if path.endswith('/'):
        path += os.path.basename(source)
    path = hidden_target(Path(path), str2bool(_value(entry, 'hidden', False)))
    return is_control_path(path, config_path)


class _BoundedOutput(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_CONFIG_BYTES:
            raise SecurePathsError('Secure-path configuration exceeds 1 MiB')
        return super().write(data)


def _file_change(text, entry, applier):
    action = _value(entry, 'action', 'C')
    if action == 'D':
        return None
    if action == 'C' and text is not None:
        return text
    if action not in ('C', 'U', 'R'):
        raise SecurePathsError('Unsupported secure-path File action')
    source = expand_windows_var(_value(entry, 'fromPath', ''), None).replace('\\', '/')
    output = _BoundedOutput()
    try:
        UNCPath(source)
    except NotUNCPathError:
        with open(source, 'rb') as stream:
            output.write(stream.read(MAX_CONFIG_BYTES + 1))
    else:
        applier.file_cache.copy_to(source, output)
    try:
        return output.getvalue().decode('utf-8-sig')
    except UnicodeError as exc:
        raise SecurePathsError('Secure-path configuration must be UTF-8') from exc


def _serialize(config):
    output = _BoundedOutput()
    config.write(outfile=output)
    return output.getvalue().decode('utf-8-sig')


def _ini_change(text, entry, applier, *, cleanup=False):
    from .ini_applier import (_is_unquoted_commas_allowed, _is_special_chars_allowed,
                              _is_write_empty_values_enabled)
    if cleanup and text is None:
        return text
    config = GpoaConfigObj((text or '').splitlines(), interpolation=False,
        unrepr=False, raise_errors=True,
        allow_unquoted_commas=_is_unquoted_commas_allowed(applier.storage),
        allow_special_chars=_is_special_chars_allowed(applier.storage),
        write_empty_values=_is_write_empty_values_enabled(applier.storage))
    section = _value(entry, 'section')
    key = _value(entry, 'property')
    action = 'D' if cleanup else _value(entry, 'action', 'C')
    if action not in ('C', 'U', 'R', 'D'):
        raise SecurePathsError('Unsupported secure-path INI action')
    if action == 'D':
        if not section:
            return None
        if section in config:
            if not key:
                del config[section]
            elif key in config[section]:
                del config[section][key]
                if not config[section]:
                    del config[section]
    else:
        if not section or not key:
            raise SecurePathsError('Secure-path INI preferences require a section and key')
        if section not in config:
            config[section] = {}
        config[section][key] = _value(entry, 'value', '')
        config[section].inline_comments[key] = ''
    return _serialize(config)


def prepare_secure_paths(appliers, *, is_machine, username=None, config_path=None):
    """Publish all control-file edits together, then share a detached policy.

    Only the computer context may update this administrative input. A user
    handler running in the parent's root phase is not computer authority.
    """
    path = Path(CONFIG_PATH if config_path is None else config_path)
    operations = []
    for name, family, attribute, matches in (
            ('files', 'Files', 'files', is_config_file_preference),
            ('ini', 'Inifiles', 'inifiles_info', _target)):
        applier = appliers.get(name)
        if (applier is None or getattr(applier, 'secure_config_family', None) != family
                or not applier.enabled):
            continue
        entries = getattr(applier, attribute)
        current = [dict(entry) for entry in entries if not entry.disabled]
        for entry in applier.state_manager.find_removed(family, current):
            if entry.get('action') not in ('D', 'DELETE') and matches(entry, path, username):
                operations.append((family, applier, entry, True))
        for entry in entries:
            if not entry.disabled and matches(entry, path, username):
                operations.append((family, applier, entry, False))
    changing = bool(operations)
    if changing and (not is_machine or os.geteuid() != 0):
        raise SecurePathsError('Only computer preferences may change secure-path configuration')
    receipts = []
    statuses = []
    with config_update_lock(path) if changing else nullcontext():
        original = read_secure_paths_text(path)
        candidate = original
        for family, applier, entry, cleanup in operations:
            if cleanup:
                candidate = (None if family == 'Files' else
                             _ini_change(candidate, entry, applier, cleanup=True))
                continue
            data = dict(entry)
            if entry.apply_once and applier.state_manager.should_skip(data, family, entry):
                statuses.append((applier, entry, ItemStatus(key=entry.uid, action='skip', result=RESULT_SKIPPED)))
                continue
            previous = candidate
            candidate = (_file_change(candidate, entry, applier) if family == 'Files'
                         else _ini_change(candidate, entry, applier))
            changed = previous != candidate
            statuses.append((applier, entry, ItemStatus(key=entry.uid, action='set',
                            result=RESULT_SUCCESS if changed or family == 'Files' else RESULT_SKIPPED)))
            if family == 'Files':
                applier.state_manager.restore_file_targets(data, entry)
                if candidate is not None and (_value(entry, 'action') != 'C' or previous is None):
                    receipts.append((applier, data, entry, family, 'manifest'))
            if entry.apply_once and (changed or family == 'Files'):
                receipts.append((applier, data, entry, family, 'applied'))
        policy = SecurePathPolicy.from_text(candidate or '')
        if candidate != original:
            if candidate is None:
                remove_secure_file(path)
            else:
                payload = candidate.encode('utf-8')
                write_secure_file(path, lambda output: output.write(payload), (0o644, (0, 0)))
        for applier, data, entry, family, receipt in receipts:
            if receipt == 'manifest':
                entry.managed_targets = [str(path)]
            else:
                applier.state_manager.mark_applied(data, family, element_obj=entry)
    for applier, entry, status in statuses:
        applier.prepared_config_items[id(entry)] = status
    for applier in appliers.values():
        if getattr(applier, 'secure_config_family', None) in ('Files', 'Inifiles', 'Folders'):
            applier.secure_path_policy = policy
            applier.secure_config_prepared = True
            applier.secure_config_path = str(path)
    return policy
