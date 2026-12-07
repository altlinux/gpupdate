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

"""Runtime diagnostics use registered messages without corrupting CLI/IPC output."""

import ast
import gettext
import logging
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gpoa_lib import messages
from gpoa_lib.util.logging import configure_cli_logging


ROOT = Path(__file__).resolve().parents[3]
LIBRARY = Path(messages.__file__).resolve().parents[1]


def runtime_sources():
    for directory, prefix in ((ROOT / 'gpoa', 'gpoa'), (LIBRARY, 'gpoa_lib/gpoa_lib')):
        for path in sorted(directory.rglob('*')):
            if not path.is_file() or any(part in ('test', 'tests', 'locale', '__pycache__')
                                         for part in path.relative_to(directory).parts):
                continue
            if path.suffix not in ('', '.py'):
                continue
            text = path.read_text()
            if not path.suffix and not (text.startswith('#!') and 'python' in text.splitlines()[0]):
                continue
            name = prefix + '/' + path.relative_to(directory).as_posix()
            yield name, ast.parse(text, filename=str(path))


# These are results/protocols, not diagnostics. Exception-handler prints are
# forbidden even inside one of these functions. Avoid whole-file exemptions.
PRINT_OUTPUTS = {
    ('gpoa/gpoa', 'gpoa_controller.run'): 'backend listing and successful syntax-check result',
    ('gpoa/gpupdate-setup', '_enable_gp'): 'selected policy name and external installer output',
    **{('gpoa/gpupdate-setup', name): 'CLI query result' for name in (
        'act_list', 'act_list_backends', 'act_status', 'act_active_policy',
        'act_active_backend', 'act_default_policy')},
    ('gpoa_lib/gpoa_lib/util/dbus.py', '_run_oddjob_worker'): 'JSON reply',
    ('gpoa_lib/gpoa_lib/util/dbus.py', 'print_dbus_result'): 'transparent server-output relay',
    ('gpoa_lib/gpoa_lib/frontend/user_gsettings.py', '<module>'): 'JSON worker reply',
}


class OutputVisitor(ast.NodeVisitor):
    def __init__(self, path):
        self.path = path
        self.context = []
        self.exception_depth = 0
        self.violations = []

    def visit_ClassDef(self, node):
        self.context.append(node.name)
        self.generic_visit(node)
        self.context.pop()

    visit_FunctionDef = visit_ClassDef
    visit_AsyncFunctionDef = visit_ClassDef

    def visit_ExceptHandler(self, node):
        self.exception_depth += 1
        self.generic_visit(node)
        self.exception_depth -= 1

    def visit_Call(self, node):
        function = node.func
        if isinstance(function, ast.Name) and function.id == 'print':
            context = '.'.join(self.context) or '<module>'
            if self.exception_depth or (self.path, context) not in PRINT_OUTPUTS:
                self.violations.append(f'{self.path}:{node.lineno}: print in {context}')
        if (isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name)
                and function.value.id == 'logging' and function.attr in (
                    'error', 'exception', 'critical', 'fatal', 'warning', 'warn', 'info', 'debug', 'log')
                and self.path not in ('gpoa_lib/gpoa_lib/util/logging.py',
                                      'gpoa_lib/gpoa_lib/plugin/plugin_log.py')):
            self.violations.append(f'{self.path}:{node.lineno}: direct logging.{function.attr}')
        if (isinstance(function, ast.Attribute) and isinstance(function.value, ast.Attribute)
                and isinstance(function.value.value, ast.Name) and function.value.value.id == 'sys'
                and function.value.attr in ('stdout', 'stderr') and function.attr == 'write'):
            self.violations.append(f'{self.path}:{node.lineno}: direct stream write')
        if (isinstance(function, ast.Attribute) and isinstance(function.value, ast.Name)
                and function.value.id == 'sys' and function.attr == 'exit' and node.args
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            self.violations.append(f'{self.path}:{node.lineno}: uncoded sys.exit message')
        self.generic_visit(node)


class LoggingContractTests(unittest.TestCase):
    def test_cli_defaults_do_not_replace_embedding_handlers_or_levels(self):
        root = logging.getLogger()
        handler = logging.NullHandler()
        with patch.object(root, 'handlers', [handler]), patch.object(root, 'level', logging.CRITICAL), \
                patch('gettext.bindtextdomain') as bind, patch('gettext.textdomain') as domain:
            configure_cli_logging(logging.INFO, locale_dir='/fixture/locale')
            self.assertEqual(root.handlers, [handler])
            self.assertEqual(root.level, logging.CRITICAL)
        bind.assert_called_once_with('gpoa', '/fixture/locale')
        domain.assert_called_once_with('gpoa')

    def test_runtime_output_has_a_documented_owner(self):
        violations = []
        sources = list(runtime_sources())
        self.assertTrue(sources, 'No runtime source files were checked')
        for path, tree in sources:
            visitor = OutputVisitor(path)
            visitor.visit(tree)
            violations.extend(visitor.violations)
        self.assertEqual(violations, [])

    def test_literal_core_codes_are_registered(self):
        catalog = {letter: getattr(messages, '_' + name + '_MESSAGES') for letter, name in (
            ('I', 'INFO'), ('E', 'ERROR'), ('W', 'WARNING'), ('D', 'DEBUG'), ('F', 'FATAL'))}
        missing = []
        for path, tree in runtime_sources():
            names = {alias.asname or alias.name for node in ast.walk(tree)
                     if isinstance(node, ast.ImportFrom) and (node.module or '').endswith('logging')
                     for alias in node.names if alias.name == 'log'}
            for node in ast.walk(tree):
                if (not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name)
                        or node.func.id not in names or not node.args
                        or not isinstance(node.args[0], ast.Constant)
                        or not isinstance(node.args[0].value, str)):
                    continue
                code = node.args[0].value
                if code in catalog:  # Existing one-letter compatibility API.
                    continue
                if not re.fullmatch('[IEWDF][0-9]+', code) or int(code[1:]) not in catalog[code[0]]:
                    missing.append(f'{path}:{node.lineno}: {code}')
        self.assertEqual(missing, [])

    def test_catalog_has_no_duplicate_numeric_ids(self):
        tree = ast.parse(Path(messages.__file__).read_text())
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
                keys = [ast.literal_eval(key) for key in node.value.keys]
                self.assertEqual(len(keys), len(set(keys)), ast.unparse(node.targets[0]))

    @unittest.skipUnless(shutil.which('msgfmt'), 'gettext tools are required')
    def test_russian_catalog_translates_output_diagnostics(self):
        source = ROOT / 'gpoa/locale/ru_RU/LC_MESSAGES/gpoa.po'
        if not source.is_file():
            self.skipTest('CLI translation source is not available in the SDK distribution')
        with TemporaryDirectory(prefix='gpoa-diagnostics-locale-') as directory:
            output = Path(directory) / 'ru_RU/LC_MESSAGES/gpoa.mo'
            output.parent.mkdir(parents=True)
            subprocess.run(['msgfmt', '--check', '-o', str(output), str(source)],
                           check=True, capture_output=True)
            with output.open('rb') as stream:
                translation = gettext.GNUTranslations(stream)
            old_domain = gettext.textdomain()
            old_directory = gettext.bindtextdomain('gpoa')
            try:
                with patch.dict('os.environ', LANGUAGE='ru_RU'), patch('logging.basicConfig'):
                    configure_cli_logging(locale_dir=directory)
                    text = messages.message_with_code('E83')
                    self.assertIn('core[E0000083]', text)
                    self.assertIn('Не удалось обработать групповые политики', text)
            finally:
                gettext.bindtextdomain('gpoa', old_directory)
                gettext.textdomain(old_domain)
        for code in ([f'E{number}' for number in range(83, 98)] +
                     [f'I{number}' for number in range(44, 51)] +
                     ['W61', 'W62', 'W63', 'W64', 'W902', 'W3316', 'W3317', 'D900']):
            with self.subTest(code=code):
                message = messages.get_message(code)
                self.assertNotIn('Unknown', message)
                self.assertNotEqual(message, translation.gettext(message))
