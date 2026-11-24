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

"""Execution phases are declarations in trusted code, never policy input."""

import ast
from .plugin_source import DeclarationError, declarations


EXECUTION_PHASES = ('before_packages', 'after_appliers')


def declared_execution_phase(source):
    value = declarations(ast.parse(source).body).get('execution_phase', 'after_appliers')
    if type(value) is not str or value not in EXECUTION_PHASES:
        raise DeclarationError('Invalid static execution_phase')
    return value
