# GPOA - GPO Applier for Linux
# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

"""Trusted GPO input membership, separate from effective profile values."""

import copy

from .policy_source import normalize_path, within_branch
from .branch_filter import MANAGED_ASSIGNMENTS


MANIFEST = MANAGED_ASSIGNMENTS
CONFIG = 'Software/BaseALT/Policies/GPUpdate'
EXCLUDED = ('Software/BaseALT/Policies/Preferences', 'Software/BaseALT/Policies/GpoPriority')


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
