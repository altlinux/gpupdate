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

"""Complete documented plugin entrypoints must support static SDK discovery."""

import ast
from pathlib import Path
import re
import unittest

from gpoa_lib.plugin_inspection import inspect_plugin


ROOT = Path(__file__).resolve().parents[3]
MACHINE = ('machine',)
BOTH = ('machine', 'user')
EXAMPLE = 'Software/BaseALT/Policies/Example'
EXPECTED = {
    'EXAMPLES.md': {
        'MyPlugin': ('Software/MyOrg/Policies/MyPlugin', MACHINE),
        'DualPlugin': ('Software/MyOrg/Policies/Dual', BOTH),
        'LocalizedPlugin': ('Software/MyOrg/Localized', MACHINE)},
    'PLUGIN_DEVELOPMENT_GUIDE.md': {
        'ExamplePlugin': (EXAMPLE, MACHINE),
        'AdaptedPlugin': (EXAMPLE, MACHINE),
        'ExampleApplier': (EXAMPLE, BOTH)},
    'PLUGIN_DEVELOPMENT_GUIDE_RU.md': {
        'ExamplePlugin': (EXAMPLE, MACHINE),
        'AdaptedPlugin': (EXAMPLE, MACHINE),
        'ExampleApplier': (EXAMPLE, BOTH)},
    'API_REFERENCE.md': {
        'MyPlugin': ('Software/MyOrg/Policies', BOTH)},
    'API_REFERENCE_RU.md': {
        'MyPlugin': ('Software/MyOrg/Policies', BOTH)},
}


def python_blocks(text):
    language, content, start = None, [], 0
    for number, line in enumerate(text.splitlines(), 1):
        line = re.sub(r'^(?:>\s*)+', '', line)
        fence = re.fullmatch(r'\s*```([^\s`]*)\s*', line)
        if fence:
            if language is None:
                language, content, start = fence.group(1), [], number + 1
            else:
                if language in ('python', 'py'):
                    yield start, '\n'.join(content)
                language = None
        elif language is not None:
            content.append(line)


class DocumentedPluginTests(unittest.TestCase):
    def test_overview_links_to_the_complete_sdk_and_plugin_guides(self):
        overview = (ROOT / 'README.md').read_text()
        self.assertEqual(list(python_blocks(overview)), [])
        for filename in EXPECTED:
            with self.subTest(document=filename):
                self.assertIn('](' + filename + ')', overview)

    def test_complete_entrypoints_declare_routes_and_factory_contexts(self):
        for filename, examples in EXPECTED.items():
            seen = set()
            for line, source in python_blocks((ROOT / filename).read_text()):
                if not re.search(
                        r'^def create_'
                        r'(?:machine_applier|user_applier|plugin)\(',
                        source, re.M):
                    continue
                tree = ast.parse(source, filename=filename)
                classes = [node.name for node in tree.body
                           if isinstance(node, ast.ClassDef) and any(
                               isinstance(base, ast.Name) and
                               base.id == 'FrontendPlugin'
                               for base in node.bases)]
                if not classes:  # Factory protocol fragments are not plugins.
                    continue
                with self.subTest(document=filename, line=line):
                    self.assertEqual(len(classes), 1)
                    name = classes[0]
                    self.assertIn(name, examples)
                    self.assertNotIn(name, seen)
                    seen.add(name)
                    branch, contexts = examples[name]
                    description = inspect_plugin(source, 'documented_applier')
                    self.assertIsNotNone(description)
                    self.assertEqual(description.registration.branches,
                                     (branch,))
                    self.assertEqual(description.registration.contexts,
                                     contexts)
                    for context in contexts:
                        self.assertEqual(description.entities[context], [name])
                        self.assertEqual(description.factories[context],
                                         'create_' + context + '_applier')
            self.assertEqual(seen, set(examples), filename)
