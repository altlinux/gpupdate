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
from unittest.mock import patch
from xml.etree.ElementTree import ParseError

from gpt.gpt import gpt
from storage import registry_factory
from storage.dconf_registry import Dconf_registry


class GptMergeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name) / 'GPT'
        Dconf_registry.reset()
        self.addCleanup(Dconf_registry.reset)

    def preference(self, scope, family, text):
        path = self.root / scope / 'Preferences' / family / (family + '.xml')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def unsupported_preferences(self, scope):
        self.preference(scope, 'Services', '''<NTServices>
          <NTService name="fixture"><Properties serviceName="fixture.service"
            serviceAction="NOCHANGE" /></NTService>
        </NTServices>''')
        self.preference(scope, 'ScheduledTasks', '''<ScheduledTasks>
          <Task name="fixture"><Properties action="C" appName="/usr/bin/true" /></Task>
        </ScheduledTasks>''')

    def network_share(self):
        self.preference('Machine', 'NetworkShares', '''<NetworkShareSettings>
          <NetShare uid="{FIXTURE-SHARE}" changed="2026-10-23 12:00:00">
            <Properties name="fixture-share" path="/var/tmp/fixture-share" action="C" />
          </NetShare>
        </NetworkShareSettings>''')

    def test_unsupported_machine_preferences_do_not_block_later_linux_families(self):
        self.unsupported_preferences('Machine')
        self.network_share()
        for strict in (False, True):
            with self.subTest(strict=strict):
                Dconf_registry.reset()
                policy = gpt(str(self.root))
                policy.set_name('Fixture policy')
                with self.assertLogs(level='WARNING') as captured:
                    policy.merge_machine(strict=strict)
                shares = registry_factory().get_networkshare()
                self.assertEqual([share.name for share in shares], ['fixture-share'])
                self.assertEqual(shares[0].policy_name, 'Fixture policy')
                warnings = '\n'.join(captured.output)
                self.assertIn('W0000060', warnings)
                self.assertIn('services', warnings)
                self.assertIn('scheduledtasks', warnings)

    def test_malformed_preference_does_not_block_other_families_in_default_mode(self):
        self.preference('Machine', 'Services', '<NTServices>')
        self.network_share()
        policy = gpt(str(self.root))
        with self.assertLogs(level='ERROR') as captured:
            policy.merge_machine()
        self.assertEqual([share.name for share in registry_factory().get_networkshare()],
                         ['fixture-share'])
        errors = '\n'.join(captured.output)
        self.assertIn('E0000028', errors)
        self.assertIn('services', errors)

    def test_malformed_preference_still_fails_closed_in_strict_mode(self):
        self.preference('Machine', 'Services', '<NTServices>')
        self.network_share()
        policy = gpt(str(self.root))
        with self.assertLogs(level='ERROR'):
            with self.assertRaises(ParseError):
                policy.merge_machine(strict=True)
        self.assertEqual(registry_factory().get_networkshare(), [])

    def test_invalid_registry_still_prevents_preference_merge(self):
        self.network_share()
        (self.root / 'Machine/Registry.pol').write_bytes(b'invalid registry data')
        for strict in (False, True):
            with self.subTest(strict=strict):
                Dconf_registry.reset()
                policy = gpt(str(self.root))
                with self.assertLogs(level='ERROR'):
                    if strict:
                        with self.assertRaises(Exception):
                            policy.merge_machine(strict=True)
                    else:
                        policy.merge_machine()
                self.assertEqual(registry_factory().get_networkshare(), [])

    def test_unreadable_scripts_ini_fails_strict_merge(self):
        path = self.root / 'Machine/Scripts/scripts.ini'
        path.parent.mkdir(parents=True)
        path.touch()
        policy = gpt(str(self.root))
        with patch('gpt.scriptsini.open', side_effect=PermissionError), \
                self.assertLogs(level='ERROR'):
            with self.assertRaises(PermissionError):
                policy.merge_machine(strict=True)

    def test_unimplemented_mergers_do_not_silently_claim_application(self):
        from gpt.services import merge_services
        from gpt.tasks import merge_tasks
        for merger, items in ((merge_services, []), (merge_tasks, None)):
            with self.subTest(merger=merger.__name__), self.assertRaises(NotImplementedError):
                merger(registry_factory(), items, 'Fixture policy')

    def test_unsupported_user_preferences_do_not_block_later_logon_scripts(self):
        self.unsupported_preferences('User')
        source = Path(self.directory.name) / 'fixture-script.sh'
        source.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        scripts = self.root / 'User/Scripts/scripts.ini'
        scripts.parent.mkdir(parents=True)
        scripts.write_text('[Logon]\n0CmdLine=' + str(source) + '\n0Parameters=--fixture\n',
                           encoding='utf-16')
        for strict in (False, True):
            with self.subTest(strict=strict):
                Dconf_registry.reset()
                policy = gpt(str(self.root), username='fixture-user')
                with self.assertLogs(level='WARNING') as captured:
                    policy.merge_user(strict=strict)
                observed = registry_factory().get_scripts('LOGON')
                self.assertEqual([script.path for script in observed], [str(source)])
                self.assertEqual(observed[0].args, '--fixture')
                warnings = '\n'.join(captured.output)
                self.assertIn('W0000060', warnings)
                self.assertIn('services', warnings)
                self.assertIn('scheduledtasks', warnings)
