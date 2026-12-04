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

"""Packaged CA trust uses common plugin flags, stays early and Machine-only."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gpoa_lib import ApplierPluginRunner
from gpoa_lib.plugin.plugin_manager import plugin_manager


SETTINGS = 'Software/BaseALT/Policies/GPUpdate'
BRANCH = 'Software/BaseALT/Policies/Certificates/TrustedCA'


class PackagedCertificatesTests(unittest.TestCase):
    def manager(self, directory, flags, *, machine=True, disabled=False, policy=None):
        data = {**(policy or {}), SETTINGS: flags}
        view = SimpleNamespace(uid=None if machine else 1001,
                               get_policy_data=lambda uid=None: data)
        return plugin_manager(machine, None if machine else 'fixture-user',
                              phase='before_packages', registry_view=view,
                              plugin_dirs=[directory], plugins_disabled=disabled)

    def test_builtin_route_exists_without_an_external_plugin(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', Path(directory)):
            runner = ApplierPluginRunner(data={BRANCH: {}})
            self.assertEqual(runner.resolve(BRANCH + '/sha256-' + 'a' * 64), 'certificates')
            self.assertTrue(runner.check('certificates'))
            info = next(item for item in runner.list_handlers(detailed=True)
                        if item['name'] == 'certificates')
            self.assertEqual(info['module'], 'gpoa_lib.frontend_plugins.certificates_applier')
            self.assertEqual(info['contexts'], ['machine'])

    def test_named_profile_creation_keeps_windows_only_ca_inputs(self):
        from gpoa_lib.storage.windows_ca_policy import WINDOWS_CA_TRANSPORT, WINDOWS_CA_VALUE
        data = {WINDOWS_CA_TRANSPORT: {WINDOWS_CA_VALUE: ['1', '1', 'fixture-origin', 'thumb', 'blob']}}
        with tempfile.TemporaryDirectory() as directory, \
                patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', Path(directory)), \
                patch('gpoa_lib.storage.registry_profile.read_registry_profile', return_value=data):
            created = ApplierPluginRunner(registry_profile=True).create('certificates')
        self.assertTrue(created, created.error)
        self.assertEqual(created.data.applier.dict_dconf_db, data)

    def test_old_external_entrypoint_is_not_imported_when_packaged_plugin_is_disabled(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'certificates_applier.py').write_text(
                "execution_phase = 'before_packages'\n"
                "registry_branches = ('Software/Old/Certificates',)\n"
                "raise AssertionError('old external implementation imported')\n"
                "class CertificatesApplier(FrontendPlugin):\n"
                "    pass\n"
                "def create_machine_applier(*args):\n"
                "    return CertificatesApplier(*args)\n")
            for flags, disabled in (
                    ({}, False),
                    ({'Plugins': 1, 'PluginsList': []}, False),
                    ({'Plugins': 1, 'PluginsList': ['OtherPlugin']}, False),
                    ({'Plugins': 0, 'PluginsList': ['CertificatesApplier']}, False),
                    ({'Plugins': 1, 'PluginsList': ['CertificatesApplier']}, True)):
                with self.subTest(flags=flags, disabled=disabled):
                    manager = self.manager(root, flags, disabled=disabled)
                    manager.run()
                    self.assertEqual(manager.plugins, [])
                    self.assertEqual(manager.results, [])
                    self.assertTrue(manager.packages_ready)

    def test_enabled_packaged_factory_load_failure_blocks_packages(self):
        for flags in ({'Plugins': 1},
                      {'Plugins': 1, 'PluginsList': ['CertificatesApplier']}):
            with self.subTest(flags=flags), tempfile.TemporaryDirectory() as directory, \
                    patch('gpoa_lib.plugin.plugin_manager.importlib.import_module',
                          side_effect=ImportError('missing dependency')):
                manager = self.manager(Path(directory), flags)
                manager.run()
                self.assertEqual(manager.plugins, [])
                self.assertEqual([result.status for result in manager.results], ['failed'])
                self.assertFalse(manager.packages_ready)

    def test_packaged_activation_follows_common_plugin_settings(self):
        for flags, disabled, machine, enabled in (
                ({}, False, True, False),
                ({'Plugins': 0}, False, True, False),
                ({'Plugins': '0'}, False, True, False),
                ({'Plugins': 1}, False, True, True),
                ({'Plugins': '1'}, False, True, True),
                ({'Plugins': 1, 'PluginsList': None}, False, True, True),
                ({'Plugins': 1, 'PluginsList': 'not-a-list'}, False, True, True),
                ({'Plugins': 1, 'PluginsList': ('OtherPlugin',)}, False, True, True),
                ({'Plugins': 1, 'PluginsList': []}, False, True, False),
                ({'Plugins': 1, 'PluginsList': '[]'}, False, True, False),
                ({'Plugins': 1, 'PluginsList': ['OtherPlugin']}, False, True, False),
                ({'Plugins': 1, 'PluginsList': ['CertificatesApplier']}, False, True, True),
                ({'Plugins': 1}, True, True, False),
                ({'Plugins': 1, 'PluginsList': ['CertificatesApplier']}, True, True, False),
                ({'Plugins': 1}, False, False, False),
                ({'Plugins': 1, 'PluginsList': ['CertificatesApplier']}, False, False, False)):
            with self.subTest(flags=flags, disabled=disabled, machine=machine), \
                    tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                module = SimpleNamespace(__file__=str(root / 'packaged.py'))
                instance = object()
                with patch('gpoa_lib.plugin.plugin_manager.importlib.import_module',
                           return_value=module) as load, \
                        patch.object(plugin_manager, '_instantiate_plugin',
                                     return_value=instance) as create:
                    manager = self.manager(root, flags, machine=machine, disabled=disabled)
                self.assertEqual(manager.plugins, [instance] if enabled else [])
                self.assertEqual(manager.results, [])
                if enabled:
                    load.assert_called_once_with('gpoa_lib.frontend_plugins.certificates_applier')
                    create.assert_called_once_with(module, 'certificates_applier', Path(module.__file__))
                else:
                    load.assert_not_called()
                    create.assert_not_called()

    def test_user_phase_does_not_load_or_check_packaged_machine_ca(self):
        flags = {'Plugins': 1, 'PluginsList': ['CertificatesApplier']}
        data = {SETTINGS: flags, BRANCH: {'bad-user-row': 'not a certificate'}}
        read = Mock(side_effect=lambda uid: data if uid == 1001 else self.fail('Machine policy read'))
        view = SimpleNamespace(uid=1001, get_policy_data=read)
        with tempfile.TemporaryDirectory() as directory, \
                patch('gpoa_lib.status_execution.execute_status') as status, \
                patch('gpoa_lib.plugin.plugin_manager.importlib.import_module') as load:
            manager = plugin_manager(False, 'fixture-user', phase='before_packages',
                                     registry_view=view, plugin_dirs=[directory])
            manager.run()
            load.assert_not_called()
            status.assert_not_called()
            read.assert_called_once_with(1001)
            self.assertTrue(manager.packages_ready)
            self.assertEqual(manager.plugins, [])
            self.assertEqual(manager.results, [])

    def test_builtin_catalog_matches_the_packaged_static_declaration(self):
        from gpoa_lib.frontend_plugins import certificates_applier as module
        from gpoa_lib.handler_catalog import builtin_handlers
        from gpoa_lib.plugin_inspection import inspect_plugin

        declared = inspect_plugin(Path(module.__file__).read_bytes(), 'certificates_applier')
        entry = builtin_handlers()['certificates']
        self.assertEqual(entry.branches, declared.registration.branches)
        self.assertEqual(entry.contexts, declared.registration.contexts)
        self.assertEqual(entry.execution_phase, declared.registration.execution_phase)
        self.assertEqual(entry.selection_mode, declared.registration.selection_mode)
        self.assertEqual([entry.entity], declared.entities['machine'])
        self.assertEqual(declared.registration.activation_contract, 'context')

    def test_machine_manager_applies_one_packaged_instance_and_reuses_old_state(self):
        from gpoa_lib.frontend_plugins import certificates_applier as module
        from gpoa_lib.test import test_certificates as fixtures

        fixture = fixtures.CertificatesTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        policy = {BRANCH: dict([fixtures.certificate('Packaged CA')])}
        factory = module.create_machine_applier

        def private_factory(data, username=None, fs_file_cache=None, *, execution_context=None):
            return factory(data, username, fs_file_cache, anchors=fixture.store,
                           state_store=fixture.state, execution_context=execution_context)

        flags = {'Plugins': 1}
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(module, 'create_machine_applier', private_factory):
            root = Path(directory)
            (root / 'certificates_applier.py').write_text(
                "raise AssertionError('old implementation must never be imported')\n")
            manager = self.manager(root, flags, policy=policy)
            self.assertEqual([obj.plugin_name for obj in manager.plugins], ['CertificatesApplier'])
            manager.run()
            self.assertTrue(manager.packages_ready, [result.to_dict() for result in manager.results])
            self.assertEqual(fixture.extract_count, 1)
            before = fixture.state.path.read_bytes()
            manager = self.manager(root, flags, policy=policy)
            manager.run()
            self.assertFalse(manager.results[0].metadata['changed'])
            self.assertEqual(fixture.state.path.read_bytes(), before)
            self.assertEqual(fixture.extract_count, 1)
            with patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', root):
                explicit = ApplierPluginRunner(data=policy).run('certificates')
            self.assertTrue(explicit, explicit.error)
            self.assertFalse(explicit.data.metadata['changed'])
            self.assertEqual(fixture.state.path.read_bytes(), before)

    def test_explicit_factory_forwards_context_and_user_execution_is_rejected(self):
        from gpoa_lib.frontend_plugins import certificates_applier as module
        with tempfile.TemporaryDirectory() as directory, \
                patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', Path(directory)):
            runner = ApplierPluginRunner(data={BRANCH: {'bad-row': 'bad-value'}})
            created = runner.create('certificates')
            self.assertTrue(created, created.error)
            self.assertIs(created.data.applier.execution_context, runner.execution_context)
            user = ApplierPluginRunner(data={}, uid=1001)
            self.assertFalse(user.check('certificates'))
            with patch.object(module, 'create_machine_applier',
                              side_effect=AssertionError('User constructed Machine apply')):
                self.assertFalse(user.create('certificates'))
            self.assertEqual(user.status('certificates').status, 'error')

    def test_legacy_external_declaration_cannot_replace_the_builtin_route(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'certificates_applier.py').write_text(
                "registry_branches = ('Software/Old/Certificates',)\n"
                "def create_machine_applier(*args):\n"
                "    raise AssertionError('legacy factory must not run')\n")
            with patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', root):
                runner = ApplierPluginRunner(data={BRANCH: {}})
                self.assertEqual(runner.resolve(BRANCH + '/CA'), 'certificates')
                self.assertIsNone(runner.resolve('Software/Old/Certificates/CA'))
                self.assertTrue(runner.check('certificates'))
