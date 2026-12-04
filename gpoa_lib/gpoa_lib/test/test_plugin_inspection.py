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

"""Discover class/factory bindings without importing or constructing code."""

import unittest

from gpoa_lib.plugin_inspection import inspect_plugin
from gpoa_lib.plugin_source import DeclarationError


LEGACY = '''
raise AssertionError('must not import')
class CustomApplier(FrontendPlugin):
    __registry_path = 'Software/Unfamiliar/Feature'
    def __init__(self, *args):
        raise AssertionError('must not construct')
def create_machine_applier(data, username=None, fs_file_cache=None):
    return CustomApplier(data, username, fs_file_cache)
def create_user_applier(*args):
    pass
'''


class PluginInspectionTests(unittest.TestCase):
    def test_unfamiliar_legacy_class_needs_no_registration_or_name_table(self):
        description = inspect_plugin(LEGACY, 'unfamiliar_applier')
        self.assertEqual(description.registration.name, 'unfamiliar')
        self.assertEqual(description.registration.branches,
                         ('Software/Unfamiliar/Feature',))
        self.assertEqual(description.registration.contexts, ('machine',))
        self.assertEqual(description.entities['machine'], ['CustomApplier'])
        self.assertNotIn('user', description.factories)
        source = LEGACY.replace('    __registry_path',
                                '    _registry_path = None\n'
                                '    __registry_path')
        self.assertEqual(inspect_plugin(source, 'custom').registration.branches,
                         ('Software/Unfamiliar/Feature',))

    def test_public_class_declarations_supply_application_capabilities(self):
        source = LEGACY.replace(
            "__registry_path = 'Software/Unfamiliar/Feature'",
            "registry_branches = ('Software/First', 'Software/Second')\n"
            "    selection_mode = 'exact'\n"
            "    required_keys = ('Software/First/Enabled',)\n"
            "    activation_contract = 'context'\n"
            "    requires_file_cache = True")
        entry = inspect_plugin(source, 'custom').registration
        self.assertEqual(entry.branches, ('Software/First', 'Software/Second'))
        self.assertEqual(entry.selection_mode, 'exact')
        self.assertEqual(entry.required_keys, ('Software/First/Enabled',))
        self.assertEqual(entry.activation_contract, 'context')
        self.assertTrue(entry.file_cache)

    def test_reexported_checker_can_declare_branches_in_its_module(self):
        source = ("from gpoa_lib.status_example import create_status_checker\n"
                  "registry_branches = ('Software/Example/FileMetadata',)\n"
                  "contexts = ('machine', 'user')\n")
        result = inspect_plugin(source, 'reference')
        self.assertEqual(result.registration.status_factory,
                         'create_status_checker')
        self.assertEqual(result.registration.contexts, ('machine', 'user'))

    def test_a_status_method_does_not_opt_in_an_application_constructor(self):
        result = inspect_plugin(LEGACY.replace(
            '    def __init__(self, *args):',
            '    def status(self):\n        return True\n'
            '    def __init__(self, *args):'), 'custom')
        self.assertIsNone(result.registration.status_factory)

    def test_common_factory_respects_class_declared_user_support(self):
        source = LEGACY.split('def create_user_applier', 1)[0].replace(
            'create_machine_applier', 'create_plugin').replace(
            '    __registry_path', "    contexts = ('machine', 'user')\n"
            '    __registry_path')
        self.assertEqual(inspect_plugin(source, 'custom').registration.contexts,
                         ('machine', 'user'))

    def test_branch_constants_are_read_at_class_definition_time(self):
        source = "BASE = 'Software/First'\n" + LEGACY.replace(
            "'Software/Unfamiliar/Feature'", 'BASE')
        source += "BASE = 'Software/Second'\n"
        self.assertEqual(inspect_plugin(source, 'custom').registration.branches,
                         ('Software/First',))

    def test_factory_local_object_binding_can_identify_its_entity(self):
        source = LEGACY.replace(
            'return CustomApplier(data, username, fs_file_cache)',
            'obj = CustomApplier(data, username, fs_file_cache)\n'
            '    return obj')
        self.assertEqual(inspect_plugin(source, 'custom').entities['machine'],
                         ['CustomApplier'])
        source = source.replace('    return obj',
                                '    obj = external_factory()\n    return obj')
        with self.assertRaises(DeclarationError):
            inspect_plugin(source, 'custom')

    def test_dynamic_or_conflicting_routes_are_not_guessed(self):
        for source in (LEGACY.replace(
                "'Software/Unfamiliar/Feature'", 'discover_branch()'),
                LEGACY + "registry_branches = load_configuration()\n",
                LEGACY + "registry_branches = ('Software/Safe',)\n"
                "if external_condition():\n"
                "    registry_branches = ('Software/Other',)\n",
                LEGACY + "CustomApplier.registry_branches = get_branch()\n"):
            with self.subTest(source=source[-80:]):
                with self.assertRaises(DeclarationError):
                    inspect_plugin(source, 'custom')

    def test_helper_modules_without_entrypoints_are_not_plugins(self):
        self.assertIsNone(inspect_plugin('raise AssertionError()', 'helper'))
