# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Execution phases are declarations in trusted code, never policy input."""

import ast
from .plugin_source import DeclarationError, declarations


EXECUTION_PHASES = ('before_packages', 'after_appliers')


def declared_execution_phase(source):
    value = declarations(ast.parse(source).body).get('execution_phase', 'after_appliers')
    if type(value) is not str or value not in EXECUTION_PHASES:
        raise DeclarationError('Invalid static execution_phase')
    return value
