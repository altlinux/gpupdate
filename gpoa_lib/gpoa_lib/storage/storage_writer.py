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

import json
import os
from pathlib import Path
import re

from .dconf_registry import Dconf_registry, create_dconf_file_locks
from .policy_source import validate_db_path
from ..util.gpoa_ini_parsing import GpoaConfigObj
from ..util.logging import log
from ..util.paths import get_dconf_db_path, get_dconf_db_file


def _read_config(content):
    # GVariant needs an explicit type for an empty array; ConfigObj's literal
    # reader does not understand that annotation. Keep scalar strings intact.
    content = re.sub(r'(?m)^(\s*[^=\n]+\s*=\s*)@as \[\]\s*$', r'\g<1>[]', content)
    return GpoaConfigObj(content.split('\n'), unrepr=True)


class StorageWriter:
    '''
    Write policy data to an arbitrary dconf database.

    Each ``write()`` or ``write_keys()`` call merges new data with the
    existing INI file.  Duplicate sections are never created.

    Parameters
    ----------
    db_name : str
        Database name under ``/etc/dconf/db/``.  For example ``'local'``
        writes to ``/etc/dconf/db/local.d/local.ini``.
    uid : int, optional
        User UID for per-user databases (appended to db_name).

    Examples
    --------
    ::

        from gpoa_lib import StorageWriter

        writer = StorageWriter('local')
        writer.write({'Software/BaseALT/Policies/Control': {'sshd-gssapi-auth': '1'}})
        writer.compile()

        writer.write_keys({'Software/BaseALT/Policies/Control/sshd': '1'})
        writer.compile()

        writer.clear().write({'Section': {'key': 'val'}}).compile()
    '''

    def __init__(self, db_name=None, uid=None, *, db_path=None):
        self.db_path = validate_db_path(db_path, db_name)
        if self.db_path is not None and Path(self.db_path).is_dir():
            raise IsADirectoryError(self.db_path)
        if db_name is None and self.db_path is None:
            raise ValueError('A database name or db_path is required')
        self.db_name = db_name + str(uid) if uid and db_name is not None else db_name
        self.uid = uid

    def _get_ini_path(self):
        if self.db_path is not None:
            return os.path.join(self._get_ini_dir(), Path(self.db_path).name + '.ini')
        return get_dconf_db_file(self.db_name)

    def _get_ini_dir(self):
        if self.db_path is not None:
            return self.db_path + '.d/'
        return get_dconf_db_path(self.db_name)

    def write(self, data):
        ini_path = self._get_ini_path()
        ini_dir = self._get_ini_dir()

        os.makedirs(ini_dir, exist_ok=True)

        if os.path.exists(ini_path):
            with open(ini_path, 'r') as f:
                content = f.read()
            config = _read_config(content)
        else:
            config = GpoaConfigObj([])

        for section, section_data in data.items():
            if not section or not isinstance(section_data, dict):
                continue
            if section not in config:
                config[section] = {}
            for key, value in section_data.items():
                if key:
                    config[section][key] = value

        with open(ini_path, 'w') as f:
            for section, section_data in config.items():
                if not section:
                    continue
                f.write(f'[{section}]\n')
                if isinstance(section_data, dict):
                    for key, value in section_data.items():
                        if not key:
                            continue
                        if isinstance(value, int):
                            f.write(f'{key} = {value}\n')
                        elif isinstance(value, (list, tuple)) and all(type(item) is str for item in value):
                            from gi.repository import GLib
                            f.write(f'{key} = {GLib.Variant("as", list(value)).print_(True)}\n')
                        else:
                            f.write(f'{key} = {json.dumps(str(value), ensure_ascii=False)}\n')
                f.write('\n')

        logdata = {'path': ini_path, 'db_name': self.db_name}
        log('D209', logdata)
        create_dconf_file_locks(ini_path, data)
        return self

    def write_keys(self, keys_dict):
        '''
        Write a flat dict ``{full_path: value}`` to the database INI file.

        The path is split into section and value name at the last ``/``.

        Parameters
        ----------
        keys_dict : dict
            Flat dict mapping full registry paths to values.
            Example: ``{'Software/BaseALT/Policies/Control/sshd': '1'}``
        '''
        grouped = {}
        for full_path, value in keys_dict.items():
            norm = full_path.replace('\\', '/').lstrip('/')
            parts = norm.rsplit('/', 1)
            if len(parts) == 2:
                section = grouped.setdefault(parts[0], {})
                section[parts[1]] = value
            else:
                section = grouped.setdefault(norm, {})
                section['_value'] = value
        return self.write(grouped)

    def delete_keys(self, keys):
        '''
        Remove specific keys from the database INI file.

        Rewrites the INI file excluding the listed keys.

        Parameters
        ----------
        keys : list[str]
            Full registry paths to remove.
        '''
        ini_path = self._get_ini_path()
        if not os.path.exists(ini_path):
            return self

        normalized = set()
        for k in keys:
            normalized.add(k.replace('\\', '/').lstrip('/'))

        with open(ini_path, 'r') as f:
            content = f.read()

        config = _read_config(content)

        for section_key in list(config.keys()):
            section_norm = section_key.replace('\\', '/').lstrip('/')
            if isinstance(config[section_key], dict):
                for val_key in list(config[section_key].keys()):
                    full = f'{section_norm}/{val_key}'
                    if full in normalized:
                        del config[section_key][val_key]
                if not config[section_key]:
                    del config[section_key]

        os.makedirs(self._get_ini_dir(), exist_ok=True)
        with open(ini_path, 'w') as f:
            for section, section_data in config.items():
                if not section:
                    continue
                f.write(f'[{section}]\n')
                if isinstance(section_data, dict):
                    for key, value in section_data.items():
                        if not key:
                            continue
                        if isinstance(value, int):
                            f.write(f'{key} = {value}\n')
                        elif isinstance(value, (list, tuple)) and all(type(item) is str for item in value):
                            from gi.repository import GLib
                            f.write(f'{key} = {GLib.Variant("as", list(value)).print_(True)}\n')
                        else:
                            f.write(f'{key} = {json.dumps(str(value), ensure_ascii=False)}\n')
                f.write('\n')

        logdata = {'path': ini_path, 'deleted': len(normalized)}
        log('D209', logdata)
        return self

    def clear(self):
        '''
        Remove the INI file for this database.

        The compiled binary database is not affected; call ``compile()``
        after clearing to regenerate it.

        Returns ``self`` for method chaining.

        Example
        -------
        ::

            writer.clear().write(data).compile()
        '''
        ini_path = self._get_ini_path()
        if os.path.exists(ini_path):
            os.remove(ini_path)
        return self

    def compile(self):
        '''
        Compile the database from its INI sources.

        Calls ``dconf compile`` for this database.
        Raises subprocess errors on a nonzero exit or timeout, and OSError
        when the compiler cannot be started.
        '''
        if self.db_path is not None:
            Dconf_registry.dconf_update(db_path=self.db_path, strict=True)
        else:
            Dconf_registry.dconf_update(uid=self.uid, db_name=self.db_name, strict=True)
