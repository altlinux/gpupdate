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

"""Source inspection must not execute imports, calls or conditional writes."""

import ast
import unittest

from gpoa_lib.plugin_source import (
    DYNAMIC, DeclarationError, class_declarations, declarations)


class PluginSourceTests(unittest.TestCase):
    def test_literals_constants_and_concatenation_are_supported(self):
        body = ast.parse("BASE = 'Software/Example'\n"
                         "registry_branches = (BASE + '/One', BASE + '/Two')\n"
                         "selection_mode: str = 'exact'\n").body
        values = declarations(body)
        self.assertEqual(values['registry_branches'],
                         ('Software/Example/One', 'Software/Example/Two'))
        self.assertEqual(values['selection_mode'], 'exact')

    def test_executable_values_and_conditional_changes_are_unknown(self):
        body = ast.parse("registry_branches = ('Software/Example',)\n"
                         "if choose_context():\n"
                         "    registry_branches = ('Software/Other',)\n"
                         "required_keys = dangerous_call()\n").body
        values = declarations(body)
        self.assertIs(values['registry_branches'], DYNAMIC)
        self.assertIs(values['required_keys'], DYNAMIC)
        values = declarations(ast.parse(
            "registry_branches = ('Software/First',)\n"
            "registry_branches += ('Software/Second',)\n").body)
        self.assertIs(values['registry_branches'], DYNAMIC)

    def test_class_metadata_can_inherit_without_instantiating(self):
        tree = ast.parse("BASE = 'Software/Example'\n"
                         "class Parent(FrontendPlugin):\n"
                         "    registry_branches = (BASE,)\n"
                         "class Child(Parent):\n"
                         "    selection_mode = 'exact'\n"
                         "    def __init__(self):\n"
                         "        raise AssertionError('not constructed')\n")
        values = declarations(tree.body)
        classes = {node.name: node for node in tree.body
                   if isinstance(node, ast.ClassDef)}
        result = class_declarations(classes, 'Child', values)
        self.assertEqual(result['registry_branches'], ('Software/Example',))
        self.assertEqual(result['selection_mode'], 'exact')

    def test_inheritance_cycles_are_not_followed(self):
        tree = ast.parse('class First(Second): pass\n'
                         'class Second(First): pass\n')
        classes = {node.name: node for node in tree.body}
        with self.assertRaises(DeclarationError):
            class_declarations(classes, 'First', {})
