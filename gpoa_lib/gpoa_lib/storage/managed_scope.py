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

"""Trusted GPO input membership, separate from effective profile values."""

import copy
from dataclasses import dataclass
from functools import lru_cache

from .policy_source import normalize_path, within_branch
from .branch_filter import MANAGED_ASSIGNMENTS


MANIFEST = MANAGED_ASSIGNMENTS
CONFIG = 'Software/BaseALT/Policies/GPUpdate'
EXCLUDED = ('Software/BaseALT/Policies/Preferences', 'Software/BaseALT/Policies/GpoPriority')


@lru_cache(maxsize=1)
def _browser_branches():
    from ..handler_catalog import builtin_handlers
    handlers = builtin_handlers()
    return tuple(handlers[name].branches[0] for name in
                 ('firefox', 'thunderbird', 'chromium', 'yandex_browser'))


def registry_identity(path):
    """Registry branches fold case; emitted browser/KConfig names do not."""
    path = normalize_path(path)
    for branch in (*_browser_branches(), 'Software/BaseALT/Policies/KDE',
                   'Software/BaseALT/Policies/KDELocks'):
        if within_branch(path, branch) and len(path) > len(branch):
            return branch.casefold() + path[len(branch):]
    return path.casefold()


@dataclass(frozen=True)
class ResourcePlan:
    apply: frozenset
    capture: frozenset
    restore: frozenset


def plan_resources(current, records, *, source, complete):
    """Pure set planning. Missing targets are actionable only within authority."""
    current, saved = frozenset(current), frozenset(records)
    removed = saved - current
    if not complete:
        removed = frozenset(resource for resource in removed if records[resource]['source'] == source)
    return ResourcePlan(current, current - saved, removed)


def policy_paths(data):
    return tuple(sorted(section.rstrip('/') + '/' + key
                        for section, values in data.items()
                        if section.split('/')[0].casefold() == 'software'
                        and not any(within_branch(section, branch) for branch in EXCLUDED)
                        and isinstance(values, dict) for key in values))


def assignment_paths(data, *, required=False):
    if MANIFEST not in data:
        if required:
            raise ValueError('Cached policy requires a GPO assignment manifest; refresh policy')
        return policy_paths(data)
    manifest = data[MANIFEST]
    paths = manifest.get('Keys') if isinstance(manifest, dict) else None
    if (type(manifest) is not dict or type(manifest.get('Version')) is not int or manifest['Version'] != 1 or
            manifest.get('Source') not in ('local', 'domain') or
            type(manifest.get('Complete')) is not int or manifest['Complete'] not in (0, 1) or
            type(paths) is not list or len(paths) > 65536 or
            any(type(path) is not str or normalize_path(path) != path or
                not path.casefold().startswith('software/') for path in paths) or
            len({path.casefold() for path in paths}) != len(paths)):
        raise ValueError('Invalid GPO assignment manifest')
    return tuple(paths)


def assignment_context(data):
    assignment_paths(data, required=True)
    manifest = data[MANIFEST]
    return manifest['Source'], bool(manifest['Complete'])


def with_assignment_manifest(data, *, source='domain', complete=True):
    if source not in ('local', 'domain') or type(complete) is not bool:
        raise ValueError('Invalid GPO snapshot context')
    result = copy.deepcopy(data)
    result[MANIFEST] = {'Version': 1, 'Keys': list(policy_paths(data)), 'Source': source, 'Complete': int(complete)}
    return result


def resource_aliases(paths, uid=None):
    result = set(paths)
    from ..frontend.appliers.control import control_subst
    control = 'Software/BaseALT/Policies/Control'
    for path in tuple(result):
        branch, _, leaf = path.rpartition('/')
        if branch.casefold() == control.casefold():
            facility = control_subst(leaf)
            result.update(control + '/' + name for name in (facility, facility.replace('+', '_'))
                          if control_subst(name) == facility)
    if uid is not None:
        from ..frontend.gsettings_mapping import WINDOWS_GSETTINGS
        wanted = {path.casefold() for path in result}
        for alias, (schema, key) in WINDOWS_GSETTINGS.items():
            canonical = 'Software/BaseALT/Policies/gsettings/' + schema + '.' + key
            if {alias.casefold(), canonical.casefold()} & wanted:
                result.update((alias, canonical))
    return frozenset(registry_identity(path) for path in result)


def select_registry(data, paths, *, configuration=True):
    from .windows_ca_policy import reserved_windows_ca_key
    selected = {}
    for section, values in data.items():
        entries = {key: copy.deepcopy(value) for key, value in values.items()
                    if registry_identity(section + '/' + key) in paths or
                    reserved_windows_ca_key(section) or
                    configuration and section.casefold() == CONFIG.casefold()}
        if entries:
            selected[section] = entries
    return selected
