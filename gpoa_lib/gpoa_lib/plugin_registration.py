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

"""Trusted registrations for explicit plugin execution, not policy data."""

from dataclasses import dataclass
import re

from .storage.policy_source import normalize_path


_IDENTIFIER = re.compile(r'[A-Za-z_][A-Za-z0-9_]*\Z')


@dataclass(frozen=True)
class PluginRegistration:
    """Declare an installed entrypoint and its supported inputs and contexts.

    ``module`` is a basename under /usr/lib/gpoa/plugins, never a path or an
    import expression supplied by policy. File cache creation is opt-in.
    """

    name: str
    module: str
    branches: tuple
    contexts: tuple = ('machine',)
    file_cache: bool = False
    activation_contract: str = 'independent'
    status_factory: str = None
    selection_mode: str = 'branch'
    required_keys: tuple = ()
    execution_phase: str = 'after_appliers'

    def __post_init__(self):
        for value in (self.name, self.module):
            if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
                raise ValueError('Plugin names and modules must be simple identifiers')
        if not isinstance(self.branches, (tuple, list)) or not self.branches:
            raise ValueError('At least one registry branch is required')
        if (not isinstance(self.contexts, (tuple, list)) or not self.contexts or
                any(c not in ('machine', 'user') for c in self.contexts)):
            raise ValueError('Plugin contexts must be machine and/or user')
        if type(self.file_cache) is not bool:
            raise ValueError('file_cache must be a boolean')
        if self.activation_contract not in ('independent', 'context'):
            raise ValueError('activation_contract must be independent or context')
        if self.status_factory is not None and (type(self.status_factory) is not str or
                                                not _IDENTIFIER.fullmatch(self.status_factory)):
            raise ValueError('status_factory must be a simple factory name or None')
        if self.selection_mode not in ('exact', 'branch'):
            raise ValueError('selection_mode must be exact or branch')
        if self.execution_phase not in ('before_packages', 'after_appliers'):
            raise ValueError('Invalid plugin execution phase')
        object.__setattr__(self, 'branches', tuple(normalize_path(b) for b in self.branches))
        object.__setattr__(self, 'contexts', tuple(self.contexts))
        if type(self.required_keys) not in (list, tuple):
            raise ValueError('required_keys must be a list/tuple of exact keys')
        required = tuple(normalize_path(key) for key in self.required_keys)
        if (len({key.casefold() for key in required}) != len(required) or
                any('/' not in key or not any(
                    key.casefold().startswith(branch.casefold() + '/')
                    for branch in self.branches) for key in required)):
            raise ValueError('Required keys must be distinct branch values')
        object.__setattr__(self, 'required_keys', required)
