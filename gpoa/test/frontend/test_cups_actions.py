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

from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from frontend.cups_applier import cups_applier, cups_applier_user
from gpt.printers import read_printers


class FakeCups:
    def __init__(self, existing=()):
        self.queues = {name: {'device': 'old-device'} for name in existing}
        self.calls = []

    def getPrinters(self):
        return dict(self.queues)

    def addPrinter(self, **kwargs):
        self.calls.append(('add', kwargs['name']))
        name = next((name for name in self.queues if name.lower() == kwargs['name'].lower()),
                    kwargs['name'])
        self.queues[name] = kwargs

    def deletePrinter(self, name):
        self.calls.append(('delete', name))
        actual = next(key for key in self.queues if key.lower() == name.lower())
        del self.queues[actual]


class CupsPreferenceActionsTests(unittest.TestCase):
    def decode(self, items):
        xml = '<Printers>' + ''.join(
            '<SharedPrinter name="{name}" disabled="{disabled}">'
            '<Properties localName="{name}" path="\\\\server\\printer"{action} />'
            '</SharedPrinter>'.format(name=name, disabled=int(disabled),
                                      action='' if action is None else ' action="' + action + '"')
            for name, action, disabled in items) + '</Printers>'
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'Printers.xml'
            path.write_text(xml, encoding='utf-8')
            return read_printers(str(path))

    def apply(self, items, connection, username=None, enabled=True):
        storage = MagicMock()
        storage.get_printers.return_value = self.decode(items)
        with patch('frontend.cups_applier.check_enabled', return_value=enabled), \
                patch('frontend.cups_applier.is_rpm_installed', return_value=True), \
                patch('frontend.cups_applier.cups.Connection', return_value=connection):
            if username:
                applier = cups_applier_user(storage, username)
                return applier.admin_context_apply()
            return cups_applier(storage).apply()

    def test_delete_preference_never_creates_a_queue(self):
        for username in (None, 'fixture-user'):
            with self.subTest(username=username):
                connection = FakeCups(['fixture-delete'])
                result = self.apply([('fixture-delete', 'D', False)], connection, username)
                self.assertNotIn('fixture-delete', connection.queues)
                self.assertEqual(connection.calls, [('delete', 'fixture-delete')])
                self.assertEqual(result.status, 'applied')
                self.assertEqual(result.items[0].action, 'delete')

    def test_create_replace_update_and_default_actions_preserve_unrelated_queues(self):
        for username in (None, 'fixture-user'):
            with self.subTest(username=username):
                connection = FakeCups(['fixture-create', 'fixture-replace', 'unrelated'])
                result = self.apply([('fixture-create', 'C', False), ('fixture-replace', 'R', False),
                                     ('fixture-update', 'U', False), ('fixture-default', None, False)],
                                    connection, username)
                self.assertEqual(connection.queues['fixture-create']['device'], 'old-device')
                self.assertEqual(connection.queues['unrelated']['device'], 'old-device')
                self.assertEqual(connection.calls, [('delete', 'fixture-replace'), ('add', 'fixture-replace'),
                                                    ('add', 'fixture-update'), ('add', 'fixture-default')])
                self.assertEqual(result.status, 'applied')
                self.assertEqual(result.skipped_count, 1)

    def test_missing_delete_disabled_items_and_disabled_applier_are_noops(self):
        connection = FakeCups(['fixture-disabled'])
        result = self.apply([('fixture-absent', 'D', False), ('fixture-disabled', 'D', True)], connection)
        self.assertEqual(connection.calls, [])
        self.assertIn('fixture-disabled', connection.queues)
        self.assertEqual(result.skipped_count, 2)
        result = self.apply([('fixture-disabled', 'D', False)], connection, enabled=False)
        self.assertEqual(connection.calls, [])
        self.assertEqual(result.status, 'skipped')

    def test_unknown_actions_and_cups_errors_are_reported_without_creating_queues(self):
        connection = FakeCups()
        connection.addPrinter = MagicMock(side_effect=RuntimeError('CUPS denied the request'))
        result = self.apply([('fixture-invalid', 'invalid', False), ('fixture-denied', 'U', False)], connection)
        self.assertEqual(result.status, 'partial')
        self.assertEqual(result.failed_count, 2)
        self.assertEqual(connection.queues, {})
        connection.addPrinter.assert_called_once()
        self.assertIn('CUPS denied', result.items[1].detail)

    def test_missing_action_keeps_legacy_update_behavior(self):
        connection = FakeCups(['fixture-legacy'])
        result = self.apply([('fixture-legacy', None, False)], connection)
        self.assertEqual(connection.calls, [('add', 'fixture-legacy')])
        self.assertEqual(result.status, 'applied')

    def test_queue_names_match_cups_case_insensitive_identity(self):
        for username in (None, 'fixture-user'):
            for action, calls in (
                    ('C', []), ('D', [('delete', 'Office')]),
                    ('R', [('delete', 'Office'), ('add', 'office')]),
                    ('U', [('add', 'Office')])):
                with self.subTest(username=username, action=action):
                    connection = FakeCups(['Office', 'unrelated'])
                    result = self.apply([('office', action, False)], connection, username)
                    self.assertEqual(result.status, 'applied')
                    self.assertEqual(connection.calls, calls)
                    self.assertEqual(connection.queues['unrelated'], {'device': 'old-device'})
                    if action == 'C':
                        self.assertEqual(connection.queues['Office'], {'device': 'old-device'})
                        self.assertEqual(result.skipped_count, 1)
                    elif action == 'D':
                        self.assertEqual(set(connection.queues), {'unrelated'})
                    else:
                        self.assertEqual(len(connection.queues), 2)
