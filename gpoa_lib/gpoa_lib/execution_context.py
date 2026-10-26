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

"""Activation intent supplied by a trusted caller, never by policy values.

Explicit intent replaces automatic GPO enablement only. It does not grant OS
privileges, validate settings, suppress errors, or make a component supported.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ExecutionContext:
    activation: str = 'policy'

    def __post_init__(self):
        if not isinstance(self.activation, str) or self.activation not in ('policy', 'explicit'):
            raise ValueError('activation must be policy or explicit')

    @property
    def is_explicit(self):
        return self.activation == 'explicit'


def policy_context(context=None):
    if context is None:
        return ExecutionContext()
    if not isinstance(context, ExecutionContext):
        raise TypeError('Expected ExecutionContext, not policy data')
    return context
