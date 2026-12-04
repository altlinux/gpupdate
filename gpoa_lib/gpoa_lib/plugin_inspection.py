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

"""Associate installed factory functions with static registry declarations."""

import ast
from dataclasses import dataclass

from .plugin_registration import PluginRegistration
from .plugin_phase import declared_execution_phase
from .plugin_source import (DYNAMIC, DeclarationError, class_declarations,
                            declarations, nested_assignments)
from .storage.policy_source import normalize_path


LEGACY_BRANCHES = (
    '_registry_branch', '__registry_branch',
    '_registry_path', '__registry_path',
    '__hklm_branch', '__hkcu_branch', '__registry_locks_branch',
    '__hklm_lock_branch', '__hkcu_lock_branch')


@dataclass(frozen=True)
class PluginDescription:
    registration: PluginRegistration
    factories: dict
    entities: dict


def _returns(body):
    for node in body:
        if isinstance(node, ast.Return):
            yield node.value
        elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                    ast.ClassDef, ast.Lambda)):
            # ExceptHandler and match_case also contain statements but are
            # not ast.stmt themselves. Visit them without entering new scopes.
            yield from _returns(ast.iter_child_nodes(node))


def _targets(function, classes):
    if function is None:  # Explicitly re-exported callable, not inspected code.
        return (), True
    returns = [node for node in _returns(function.body)
               if node is not None and not (
                   isinstance(node, ast.Constant) and node.value is None)]
    targets = []
    local = {}
    writes = {}
    for statement in function.body:
        for name in nested_assignments(statement):
            writes[name] = writes.get(name, 0) + 1
    for statement in function.body:
        if (isinstance(statement, ast.Assign) and
                isinstance(statement.value, ast.Call) and
                isinstance(statement.value.func, ast.Name) and
                statement.value.func.id in classes):
            for target in statement.targets:
                if isinstance(target, ast.Name):
                    local[target.id] = statement.value.func.id
    for node in returns:
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and
                node.func.id in classes):
            targets.append(node.func.id)
        elif (isinstance(node, ast.Name) and node.id in local and
              writes.get(node.id) == 1 and len(returns) == 1 and
              isinstance(function.body[-1], ast.Return)):
            targets.append(local[node.id])
        else:
            # A known branch cannot prove the identity of another, opaque
            # return. Such factories need module declarations and must not
            # pass a class-name allowlist using only the recognizable subset.
            return (), True
    return tuple(dict.fromkeys(targets)), bool(returns)


def _branches(values):
    if 'registry_branches' in values:
        value = values['registry_branches']
        if type(value) not in (list, tuple) or not value:
            raise DeclarationError('registry_branches needs static value paths')
        return tuple(normalize_path(branch) for branch in value)
    result = []
    for name in LEGACY_BRANCHES:
        if name in values:
            value = values[name]
            if value is None:
                continue  # An unset custom override is not a registry route.
            if type(value) is not str:
                raise DeclarationError('Legacy registry branch is not static')
            result.append(normalize_path(value))
    return tuple(dict.fromkeys(result))


def inspect_plugin(source, module):
    """Return declarations, None for helpers, or an explicit diagnostic error.

    Factory execution, arbitrary expressions and application constructors are
    never used to discover routes. A standard read-only factory is opt-in.
    """
    tree = ast.parse(source, filename=module + '.py')
    functions = {node.name: node for node in tree.body
                 if isinstance(node, ast.FunctionDef)}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                functions.setdefault(alias.asname or alias.name, None)
    application_names = ('create_machine_applier', 'create_user_applier',
                         'create_plugin')
    values, environments = {}, {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            environments[node.name] = dict(values)
        values = declarations([node], values)
    status_name = values.get('status_factory', 'create_status_checker')
    if status_name is DYNAMIC or (status_name is not None and
                                  type(status_name) is not str):
        raise DeclarationError('status_factory needs a static function name')
    if not any(name in functions for name in (*application_names,
                                               status_name or '')):
        return None
    classes = {node.name: node for node in tree.body
               if isinstance(node, ast.ClassDef)}
    for node in tree.body:
        targets = (node.targets if isinstance(node, ast.Assign) else
                   [node.target] if isinstance(node, (ast.AnnAssign,
                                                       ast.AugAssign)) else [])
        if any(isinstance(target, ast.Attribute) and
               isinstance(target.value, ast.Name) and
               target.value.id in classes and
               target.attr in ('registry_branches', *LEGACY_BRANCHES)
               for target in targets):
            raise DeclarationError('Registry attributes modified outside class')
    factories, entities, class_values = {}, {}, []
    for context in ('machine', 'user'):
        factory = 'create_' + context + '_applier'
        if factory not in functions:
            if 'create_plugin' not in functions:
                continue
            factory = 'create_plugin'
        targets, available = _targets(functions[factory], classes)
        if available:
            factories[context] = factory
            entities[context] = list(targets)
            class_values.extend(class_declarations(
                classes, target, values, environments=environments)
                                for target in targets)
    if status_name and status_name in functions:
        factories['status'] = status_name
        targets, _ = _targets(functions[status_name], classes)
        entities['status'] = list(targets)
        class_values.extend(class_declarations(
            classes, target, values, environments=environments)
                            for target in targets)
    else:
        status_name = None
    module_branches = _branches(values)
    branch_sets = [branches for data in class_values
                   if (branches := _branches(data))]
    if module_branches:
        branches = module_branches
    elif branch_sets and all(set(branches) == set(branch_sets[0])
                             for branches in branch_sets):
        branches = branch_sets[0]
    else:
        raise DeclarationError('No unambiguous static registry branches')

    def option(name, default):
        if name in values:
            result = values[name]
        else:
            candidates = [data[name] for data in class_values if name in data]
            if candidates and any(value != candidates[0]
                                  for value in candidates):
                raise DeclarationError('Conflicting class option: ' + name)
            result = candidates[0] if candidates else default
        if result is DYNAMIC:
            raise DeclarationError('Non-static plugin option: ' + name)
        return result

    inferred_contexts = tuple(context for context in ('machine', 'user')
                              if context in factories)
    contexts = option('contexts', inferred_contexts)
    if ('create_plugin' in factories.values() and 'contexts' not in values and
            not any('contexts' in data for data in class_values)):
        # A common factory alone proves no User support.
        contexts = ('machine',)
    if not contexts and status_name:
        contexts = ('machine',)
    name = module[:-8] if module.endswith('_applier') else module
    entry = PluginRegistration(
        name, module, branches, contexts,
        file_cache=option('requires_file_cache', False),
        activation_contract=option('activation_contract', 'independent'),
        status_factory=status_name,
        selection_mode=option('selection_mode', 'branch'),
        required_keys=option('required_keys', ()),
        execution_phase=declared_execution_phase(source))
    return PluginDescription(entry, factories, entities)
