# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

"""SDK and GPO application own disjoint, fixed Polkit output names."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import jinja2

from gpoa_lib import ApplierPluginRunner, ApplierRunner, StorageWriter
from gpoa_lib.frontend.appliers.polkit import polkit


POLKIT = 'Software/BaseALT/Policies/Polkit'
LOCKS = 'Software/BaseALT/Policies/PolkitLocks'
DENY = 'Software/Policies/Microsoft/Windows/RemovableStorageDevices'
SETTINGS = 'Software/BaseALT/Policies/GPUpdate'
MACHINE_FILES = ('49-gpoa_disk_permissions.rules', '49-alt_group_policy_permissions.rules',
                 '47-alt_group_policy_permissions.rules')
API_FILES = ('49-z-gpupdate-api-49-gpoa_disk_permissions.rules',
             '49-z-gpupdate-api-49-alt_group_policy_permissions.rules',
             '49-z-gpupdate-api-47-alt_group_policy_permissions.rules')


class PolkitOutputTests(unittest.TestCase):
    def test_sdk_named_and_batch_calls_write_and_clear_only_api_files(self):
        templates = Path(__file__).resolve().parents[3] / 'gpoa/templates'
        data = {SETTINGS: {'PolkitApplier': 1}, DENY: {'Deny_All': 1},
                POLKIT: {'org.example.normal': 'Yes', 'org.example.locked': 'No'},
                LOCKS: {'org.example.locked': 1}}
        empty = {SETTINGS: {'PolkitApplier': 1}, DENY: {'Deny_All': 0},
                 LOCKS: {'org.example.locked': 0}}
        def apply(mode, rows):
            if mode == 'runner':
                return ApplierRunner(data=rows).run('polkit')
            runner = ApplierPluginRunner(data=rows)
            if mode == 'named':
                return runner.run('polkit')
            return runner.run(keys=[section + '/' + key for section, fields in rows.items()
                                    if section != SETTINGS for key in fields])
        for mode in ('runner', 'named', 'batch'):
            with self.subTest(mode=mode), TemporaryDirectory() as temporary:
                rules = Path(temporary)
                before = {name: ('existing GPO ' + name).encode() for name in MACHINE_FILES}
                for name, content in before.items():
                    (rules / name).write_bytes(content)
                with patch.object(polkit, '_polkit__policy_dir', str(rules)), \
                        patch.object(polkit, '_polkit__template_environment',
                                     jinja2.Environment(loader=jinja2.FileSystemLoader(templates))):
                    result = apply(mode, data)
                    self.assertTrue(result, result.error)
                    self.assertEqual({name: (rules / name).read_bytes() for name in MACHINE_FILES}, before)
                    self.assertTrue(all((rules / name).is_file() for name in API_FILES))
                    self.assertLess(max(MACHINE_FILES), min(API_FILES))
                    self.assertIn('polkit.Result.NO', (rules / API_FILES[2]).read_text())
                    self.assertIn('polkit.Result.YES', (rules / API_FILES[1]).read_text())
                    result = apply(mode, empty)
                    self.assertTrue(result, result.error)
                    self.assertEqual({path.name for path in rules.iterdir()}, set(MACHINE_FILES))
                    self.assertEqual({name: (rules / name).read_bytes() for name in MACHINE_FILES}, before)

    def test_database_and_profile_sources_do_not_select_policy_output_names(self):
        templates = Path(__file__).resolve().parents[3] / 'gpoa/templates'
        data = {SETTINGS: {'PolkitApplier': 1}, POLKIT: {'org.example.api': 'Yes'}}
        for runner_type in (ApplierRunner, ApplierPluginRunner):
            for source in ('db_path', 'registry_profile'):
                with self.subTest(runner=runner_type.__name__, source=source), TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    database = root / 'policy'
                    StorageWriter(db_path=database).write(data).compile()
                    rules = root / 'rules'; rules.mkdir()
                    target = rules / MACHINE_FILES[1]
                    target.write_text('existing GPO')
                    options = {'db_path': database} if source == 'db_path' else {'registry_profile': True}
                    with patch.object(polkit, '_polkit__policy_dir', str(rules)), \
                            patch.object(polkit, '_polkit__template_environment',
                                         jinja2.Environment(loader=jinja2.FileSystemLoader(templates))), \
                            patch('gpoa_lib.storage.registry_profile.read_registry_profile', return_value=data):
                        result = runner_type(**options).run('polkit')
                    self.assertTrue(result, result.error)
                    self.assertEqual(target.read_text(), 'existing GPO')
                    self.assertIn('org.example.api', (rules / API_FILES[1]).read_text())
