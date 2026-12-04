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

"""Restore typed preferences from the last accepted, local policy database."""
from ast import literal_eval
from copy import deepcopy

from gpoa_lib.storage.branch_filter import (
    check_cached_branch, without_branch_metadata,
)
from storage.dconf_registry import Dconf_registry
from util.logging import log
from .files import fileentry
from .folders import folderentry
from .inifiles import inifile
from .envvars import envvar
from .drives import drivemap
from .printers import printer
from .scriptsini import Script
from .networkshares import networkshare
from .services import service
from .shortcuts import shortcut, get_ttype
from .filter import Filter


def _restore_filters(entries):
    filters = []
    for entry in entries:
        if not isinstance(entry, dict) or len(entry) != 1:
            raise ValueError('Invalid cached preference filter')
        name, attributes = next(iter(entry.items()))
        if not isinstance(attributes, dict):
            raise ValueError('Invalid cached filter attributes')
        filters.append(Filter(filter_type=name, **attributes))
    return filters


def load_cached_policy(username, uid, is_machine, *, snapshot=None):
    data = (deepcopy(snapshot.data) if snapshot is not None else
            Dconf_registry.get_dictionary_from_dconf_file_db(uid, strict=True))
    check_cached_branch(data)
    accepted = deepcopy(data)
    data = without_branch_metadata(data)
    prefix = 'Software/BaseALT/Policies/Preferences/' + ('Machine' if is_machine else username)
    classes = {'Files': fileentry, 'Folders': folderentry, 'Inifiles': inifile,
               'Environmentvariables': envvar, 'Drives': drivemap, 'Printers': printer,
               'Scripts': Script, 'Networkshares': networkshare, 'Services': service,
               'Shortcuts': shortcut}
    restored = {}
    for name, cls in classes.items():
        entries = data.get(prefix, {}).get(name, [])
        if isinstance(entries, str):
            entries = literal_eval(entries)
        if not isinstance(entries, list):
            raise ValueError('Invalid cached preferences: ' + name)
        objects = []
        for values in entries:
            if not isinstance(values, dict):
                raise ValueError('Invalid cached preference item: ' + name)
            if cls is shortcut and 'is_in_user_context' not in values:
                # Old caches omitted this field. Never guess a privileged context.
                log('W7', {'reason': 'Refresh required for cached shortcut context'})
                continue
            obj = cls.__new__(cls)
            obj.__dict__.update({k: deepcopy(v) for k, v in values.items()
                                 if not k.startswith('_') and not callable(getattr(cls, k, None))})
            if hasattr(obj, 'filters'):
                obj.filters = _restore_filters(obj.filters)
            if cls is shortcut:
                obj.type = get_ttype(obj.type)
                obj.expanded_path = obj.desktop_file_template = None
            objects.append(obj)
        restored[name.lower()] = objects
    # Publish only after the entire cache has been decoded successfully.
    Dconf_registry.global_registry_dict = data
    Dconf_registry._gpt_read_flag = True
    Dconf_registry._dconf_db = deepcopy(data)
    Dconf_registry.global_registry_dict.setdefault('Previous/' + prefix, deepcopy(data.get(prefix, {})))
    for name, objects in restored.items():
        setattr(Dconf_registry, name, objects)
    return accepted
