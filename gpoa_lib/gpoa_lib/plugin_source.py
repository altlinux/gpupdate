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

"""Read literal Python declarations without evaluating executable code."""

import ast


class DeclarationError(ValueError):
    pass


DYNAMIC = object()


def literal(node, values):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name) and node.id in values:
        value = values[node.id]
        if value is not DYNAMIC:
            return value
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        items = [literal(item, values) for item in node.elts]
        if isinstance(node, ast.Tuple):
            return tuple(items)
        return set(items) if isinstance(node, ast.Set) else items
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = literal(node.left, values), literal(node.right, values)
        if type(left) is type(right) and type(left) in (str, tuple, list):
            return left + right
    raise DeclarationError('Declaration is not a static literal')


def assignment_names(node):
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
        targets = [node.target]
    else:
        return []
    return [target.id for target in targets if isinstance(target, ast.Name)]


def nested_assignments(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                         ast.Lambda)):
        return []
    result = assignment_names(node)
    for child in ast.iter_child_nodes(node):
        result.extend(nested_assignments(child))
    return result


def declarations(body, inherited=None):
    """Conditional writes are unknown, not a guessed execution branch."""
    values = dict(inherited or {})
    for node in body:
        names = assignment_names(node)
        if names:
            try:
                if isinstance(node, ast.AugAssign):
                    raise DeclarationError('Augmented declaration is dynamic')
                value = literal(node.value, values)
            except (DeclarationError, AttributeError, TypeError):
                value = DYNAMIC
            for name in names:
                values[name] = value
        else:
            for name in nested_assignments(node):
                values[name] = DYNAMIC
    return values


def class_declarations(classes, name, module_values, seen=(),
                       environments=None):
    if name in seen:
        raise DeclarationError('Cyclic local class inheritance')
    node = classes[name]
    inherited = {}
    for base in node.bases:
        if isinstance(base, ast.Name) and base.id in classes:
            values = class_declarations(classes, base.id, module_values,
                                        (*seen, name), environments)
            for key, value in values.items():
                if key in inherited and inherited[key] != value:
                    raise DeclarationError('Ambiguous local class inheritance')
                inherited[key] = value
    scope = (environments or {}).get(name, module_values)
    evaluated = declarations(node.body, scope)
    own_names = set()
    for statement in node.body:
        own_names.update(assignment_names(statement))
        own_names.update(nested_assignments(statement))
    return {**inherited, **{key: evaluated[key] for key in own_names}}
