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

"""Early results gate Packages without importing late, disabled or wrong-context plugins."""

from pathlib import Path
import os
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.plugin.plugin_manager import plugin_manager


EARLY = '''
from gpoa_lib import FrontendPlugin, ApplierResult
registry_branches = ('Software/Example/Early',)
execution_phase = 'before_packages'
class Early(FrontendPlugin):
    def run(self):
        return ApplierResult.applied(self.plugin_name)
def create_machine_applier(data, username=None, fs_file_cache=None):
    return Early(data, username, fs_file_cache)
'''


MACHINE_ONLY = '''
from gpoa_lib import FrontendPlugin
from gpoa_lib.plugin_status import PluginStatusItem, aggregate_status
registry_branches = ('Software/Example/Source',)
contexts = ('machine',)
execution_phase = 'before_packages'
class MachineSource(FrontendPlugin):
    def run(self):
        raise AssertionError('Machine application must not run in User preflight')
def create_machine_applier(data, username=None, fs_file_cache=None):
    raise AssertionError('Machine apply factory must not be constructed')
    return MachineSource(data, username, fs_file_cache)
class Checker(FrontendPlugin):
    def run(self):
        raise AssertionError('Read-only checker cannot apply settings')
    def status(self):
        keys = ['Software/Example/Source/Ready']
        ready = self.dict_dconf_db.get('Software/Example/Source', {}).get('Ready') == 1
        return aggregate_status('MachineSource', keys,
            [PluginStatusItem(key, 'compliant') for key in keys],
            metadata={'packages_ready': ready})
def create_status_checker(data, *, username=None, registry_path=None, execution_context=None):
    return Checker(data, username, None, registry_path, execution_context=execution_context)
'''


class PluginPhaseTests(unittest.TestCase):
    def user_manager(self, root, *, flags=None, disabled=False):
        user = {'Software/BaseALT/Policies/GPUpdate': flags or {'Plugins': 1}}

        def user_data(uid=None):
            if uid != 1001:
                raise AssertionError('User early phase must not read Machine policy')
            return user

        view = SimpleNamespace(uid=1001, get_policy_data=Mock(side_effect=user_data))
        return plugin_manager(False, 'fixture-user', registry_view=view,
                              phase='before_packages', plugin_dirs=[root], plugins_disabled=disabled)

    def manager(self, root, flags=None, disabled=False):
        storage = Mock()
        storage.get_dictionary_from_dconf_file_db.return_value = {
            'Software/BaseALT/Policies/GPUpdate': flags or {'Plugins': 1}}
        # These fixtures exercise external discovery, not the packaged CA writer.
        with patch('gpoa_lib.plugin.plugin_manager.registry_factory', return_value=storage), \
                patch.object(plugin_manager, '_load_packaged_certificates'):
            return plugin_manager(True, None, phase='before_packages', plugin_dirs=(root,),
                                  plugins_disabled=disabled)

    def test_early_phase_does_not_import_late_files_even_broken_or_oversized(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'early.py').write_text(EARLY)
            (root / 'late.py').write_text("raise AssertionError('late imported')\n")
            (root / 'broken.py').write_text('# execution_phase comment\ninvalid syntax !')
            (root / 'oversized.py').write_bytes(b'#' * (1024 * 1024 + 1))
            os.mkfifo(root / 'fifo.py')
            manager = self.manager(root)
            manager.run()
            self.assertTrue(manager.packages_ready)
            self.assertEqual([r.name for r in manager.results], ['Early'])

    def test_disabled_plugins_do_not_block_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'bad.py').write_text('syntax !')
            for flags, disabled in (({'Plugins': 0}, False), ({'Plugins': 1}, True)):
                manager = self.manager(root, flags, disabled)
                manager.run()
                self.assertTrue(manager.packages_ready)

    def test_empty_early_phase_allows_packages_only_after_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manager = self.manager(root)
            self.assertFalse(manager.packages_ready)
            manager.run()
            self.assertTrue(manager.packages_ready)
            self.assertEqual(manager.results, [])

    def test_retired_required_plugin_setting_is_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for value in (['missing_plugin'], ['missing_plugin'] * 257, 'invalid', None):
                with self.subTest(value=value):
                    flags = {'Plugins': 1, 'RequiredPluginsBeforePackages': value}
                    manager = self.manager(root, flags)
                    manager.run()
                    self.assertTrue(manager.packages_ready)
                    self.assertEqual(manager.results, [])

    def test_early_errors_and_unstructured_results_block_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for statement in (
                    "raise RuntimeError('operation failed')",
                    "return ApplierResult.failed(self.plugin_name, 'operation failed')",
                    'return True', 'return None'):
                with self.subTest(statement=statement):
                    (root / 'early.py').write_text(EARLY.replace(
                        'return ApplierResult.applied(self.plugin_name)', statement))
                    manager = self.manager(root)
                    manager.run()
                    self.assertFalse(manager.packages_ready)
                    self.assertEqual([result.status for result in manager.results], ['failed'])

    def test_indirect_factories_run_and_gate_packages_without_an_allowlist(self):
        source = EARLY.replace('def create_machine_applier',
                               'factory = Early\ndef create_machine_applier').replace(
                                   'return Early(data, username, fs_file_cache)',
                                   'return factory(data, username, fs_file_cache)')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for context in ('machine', 'user'):
                for outcome in ('applied', 'failed'):
                    with self.subTest(context=context, outcome=outcome):
                        (root / 'indirect.py').write_text(source.replace(
                            'create_machine_applier', 'create_' + context + '_applier').replace(
                            'ApplierResult.applied(self.plugin_name)',
                            f'ApplierResult(self.plugin_name, {outcome!r})'))
                        manager = self.manager(root) if context == 'machine' else self.user_manager(root)
                        with patch('gpoa_lib.plugin.plugin_manager.os.getuid', return_value=1001), \
                                patch('gpoa_lib.plugin.plugin_manager.get_uid_by_username', return_value=1001):
                            manager.run()
                        self.assertEqual([result.name for result in manager.results], ['Early'])
                        self.assertEqual([result.status for result in manager.results], [outcome])
                        self.assertIs(manager.packages_ready, outcome == 'applied')

    def test_reexported_early_factory_is_executed_without_static_class_names(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            support = root / 'early_reexport_fixture.py'
            support.write_text(EARLY.replace("execution_phase = 'before_packages'", ''))
            (root / 'entry.py').write_text(
                "registry_branches = ('Software/Example/Early',)\n"
                "execution_phase = 'before_packages'\n"
                'from early_reexport_fixture import create_machine_applier\n')
            self.addCleanup(sys.modules.pop, 'early_reexport_fixture', None)
            with patch.object(sys, 'path', [str(root), *sys.path]):
                manager = self.manager(root)
                manager.run()
            self.assertEqual([result.name for result in manager.results], ['Early'])
            self.assertTrue(manager.packages_ready)

    def test_opaque_factory_allowlist_is_fail_closed_without_importing_the_module(self):
        source = EARLY.replace('return Early(data, username, fs_file_cache)',
                               'return factory(data, username, fs_file_cache)')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / 'imported'
            (root / 'indirect.py').write_text(
                f'from pathlib import Path\nPath({str(marker)!r}).touch()\n' + source)
            for allowlist, ready, statuses in (([], True, []), (['Early'], False, ['failed']),
                                               (['Other'], False, ['failed'])):
                with self.subTest(allowlist=allowlist):
                    manager = self.manager(root, {'Plugins': 1, 'PluginsList': allowlist})
                    manager.run()
                    self.assertFalse(marker.exists())
                    self.assertIs(manager.packages_ready, ready)
                    self.assertEqual([result.status for result in manager.results], statuses)

    def test_known_disabled_early_class_is_not_imported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'disabled.py').write_text("raise AssertionError('disabled imported')\n" + EARLY)
            for allowlist in ([], ['Other']):
                with self.subTest(allowlist=allowlist):
                    manager = self.manager(root, {'Plugins': 1, 'PluginsList': allowlist})
                    manager.run()
                    self.assertTrue(manager.packages_ready)
                    self.assertEqual(manager.results, [])

    def test_partially_opaque_factory_cannot_import_with_a_class_allowlist(self):
        source = EARLY.replace('def create_machine_applier',
            'class Disabled(Early):\n    pass\nfactory = Disabled\ndef create_machine_applier').replace(
            '    return Early(data, username, fs_file_cache)',
            "    if data.get('use_early'):\n        return Early(data, username, fs_file_cache)\n"
            '    return factory(data, username, fs_file_cache)')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / 'imported'
            (root / 'mixed.py').write_text(
                f'from pathlib import Path\nPath({str(marker)!r}).touch()\n' + source)
            for allowlist in (['Early'], ['Disabled']):
                with self.subTest(allowlist=allowlist):
                    marker.unlink(missing_ok=True)
                    manager = self.manager(root, {'Plugins': 1, 'PluginsList': allowlist})
                    manager.run()
                    self.assertFalse(marker.exists())
                    self.assertFalse(manager.packages_ready)
                    self.assertEqual([result.status for result in manager.results], ['failed'])

    def test_noop_user_factory_does_not_import_a_machine_application(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'machine.py').write_text("raise AssertionError('Machine imported in User pass')\n" +
                EARLY + "\ncontexts = ('machine', 'user')\n"
                'def create_user_applier(data, username=None, fs_file_cache=None):\n    return None\n')
            manager = self.user_manager(root)
            manager.run()
            self.assertTrue(manager.packages_ready)
            self.assertEqual(manager.results, [])

    def test_opaque_exception_fallback_cannot_bypass_the_class_allowlist(self):
        source = EARLY.replace('def create_machine_applier',
            'class Disabled(Early):\n    pass\nfactory = Disabled\ndef create_machine_applier').replace(
            '    return Early(data, username, fs_file_cache)',
            "    try:\n        if data.get('use_early'):\n"
            '            return Early(data, username, fs_file_cache)\n'
            '        raise ValueError()\n    except ValueError:\n'
            '        return factory(data, username, fs_file_cache)')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / 'imported'
            (root / 'fallback.py').write_text(
                f'from pathlib import Path\nPath({str(marker)!r}).touch()\n' + source)
            manager = self.manager(root, {'Plugins': 1, 'PluginsList': ['Early']})
            manager.run()
            self.assertFalse(marker.exists())
            self.assertFalse(manager.packages_ready)
            self.assertEqual([result.status for result in manager.results], ['failed'])

    def test_empty_allowlist_disables_uninspectable_early_modules(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'disabled.py').write_text(EARLY.replace(
                "registry_branches = ('Software/Example/Early',)",
                'registry_branches = dynamic_branches()'))
            manager = self.manager(root, {'Plugins': 1, 'PluginsList': []})
            manager.run()
            self.assertTrue(manager.packages_ready)
            self.assertEqual(manager.results, [])

    def test_early_phase_runs_once_per_manager(self):
        from gpoa_lib import ApplierResult

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'early.py').write_text(EARLY)
            manager = self.manager(root)
            with patch.object(manager, '_run_plugin', return_value=ApplierResult.applied('Early')) as run:
                manager.run()
                manager.run()
            run.assert_called_once()
            self.assertTrue(manager.packages_ready)
            self.assertEqual(len(manager.results), 1)

    def test_explicit_readiness_metadata_controls_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for metadata, ready in (
                    ({'configuration_ready': True}, True),
                    ({'configuration_ready': False}, False),
                    ({'configuration_ready': 1}, False),
                    ({'configuration_ready': True, 'packages_ready': False}, False),
                    ({'configuration_ready': False, 'packages_ready': True}, True)):
                with self.subTest(metadata=metadata):
                    (root / 'early.py').write_text(EARLY.replace(
                        'return ApplierResult.applied(self.plugin_name)',
                        f"return ApplierResult(self.plugin_name, 'applied', metadata={metadata!r})"))
                    manager = self.manager(root)
                    manager.run()
                    self.assertIs(manager.packages_ready, ready)

    def test_only_optional_row_rejections_allow_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry = root / 'early.py'
            for outcome, flag, ready in (
                    ('partial', True, True), ('partial', False, False),
                    ('partial', 1, False), ('failed', True, False)):
                with self.subTest(outcome=outcome, flag=flag):
                    entry.write_text(EARLY.replace(
                        'return ApplierResult.applied(self.plugin_name)',
                        'from gpoa_lib.applier_result import ItemStatus\n'
                        f'        return ApplierResult(self.plugin_name, {outcome!r}, '
                        "items=[ItemStatus('row 1', 'add', 'skipped')], "
                        f"metadata={{'optional_policy_skips': {flag!r}, 'configuration_ready': False}})"))
                    manager = self.manager(root)
                    manager.run()
                    self.assertIs(manager.packages_ready, ready)

    def test_enabled_early_factory_returning_none_blocks_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'early.py').write_text(EARLY.replace(
                'return Early(data, username, fs_file_cache)',
                "if not data.get('Software/Example/Early'):\n        return None\n"
                '    return Early(data, username, fs_file_cache)'))
            manager = self.manager(root)
            manager.run()
            self.assertFalse(manager.packages_ready)
            self.assertEqual([r.status for r in manager.results], ['failed'])

    def test_only_completed_error_free_withdrawal_allows_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for error, absent, ready in ((None, True, True),
                    ('failed operation', True, False), (None, 1, False), (None, False, False)):
                with self.subTest(error=error, absent=absent):
                    (root / 'early.py').write_text(EARLY.replace(
                        'return ApplierResult.applied(self.plugin_name)',
                        f"return ApplierResult(self.plugin_name, 'applied', error={error!r}, "
                        f"metadata={{'configuration_absent': {absent!r}, 'configuration_ready': False}})"))
                    manager = self.manager(root)
                    manager.run()
                    self.assertIs(manager.packages_ready, ready)

    def test_skipped_early_results_cannot_hide_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for result, ready in (
                    ("ApplierResult.skipped(self.plugin_name, 'No policy configured')", True),
                    ("ApplierResult(self.plugin_name, 'skipped')", True),
                    ("ApplierResult(self.plugin_name, 'skipped', error='configuration failed')", False),
                    ("ApplierResult(self.plugin_name, 'skipped', "
                     "items=[ItemStatus('row', 'add', 'failed')])", False),
                    ("ApplierResult(self.plugin_name, 'skipped', "
                     "metadata={'packages_ready': False})", False)):
                with self.subTest(result=result):
                    (root / 'early.py').write_text(EARLY.replace(
                        'return ApplierResult.applied(self.plugin_name)',
                        'from gpoa_lib.applier_result import ItemStatus\n'
                        f'        return {result}'))
                    manager = self.manager(root)
                    manager.run()
                    self.assertIs(manager.packages_ready, ready)

    def test_context_factory_precedes_generic_factory(self):
        from types import SimpleNamespace
        manager = plugin_manager.__new__(plugin_manager)
        manager.is_machine = False
        manager.dict_dconf_db, manager.username, manager.file_cache = {}, 'user', None
        manager.list_plugins = []
        def generic(*args):
            raise AssertionError('generic selected')
        def create_user_applier(*args):
            return object()
        module = SimpleNamespace(create_plugin=generic, create_user_applier=create_user_applier)
        result = manager._instantiate_plugin(module, 'probe', Path('/tmp/probe.py'))
        self.assertIsNotNone(result)

    def test_user_phase_does_not_import_or_observe_machine_only_plugins(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'machine_source.py').write_text(
                "raise AssertionError('Machine-only module imported in User pass')\n" + MACHINE_ONLY)
            for flags in ({'Plugins': 1}, {'Plugins': 0},
                          {'Plugins': 1, 'PluginsList': []},
                          {'Plugins': 1, 'RequiredPluginsBeforePackages': ['machine_source']}):
                with self.subTest(flags=flags), \
                        patch('gpoa_lib.status_execution.execute_status',
                              side_effect=AssertionError('User phase invoked Machine status')):
                    manager = self.user_manager(root, flags=flags)
                    manager.run()
                    self.assertTrue(manager.packages_ready)
                    self.assertEqual(manager.plugins, [])
                    self.assertEqual(manager.results, [])
                    manager._registry_view.get_policy_data.assert_called_once_with(1001)

    def test_user_early_results_still_gate_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for outcome, ready in (('applied', True), ('failed', False)):
                with self.subTest(outcome=outcome):
                    (root / 'early_user.py').write_text(EARLY.replace(
                        'create_machine_applier', 'create_user_applier').replace(
                            'ApplierResult.applied(self.plugin_name)',
                            f'ApplierResult(self.plugin_name, {outcome!r})'))
                    manager = self.user_manager(root)
                    with patch('gpoa_lib.plugin.plugin_manager.os.getuid', return_value=1001), \
                            patch('gpoa_lib.plugin.plugin_manager.get_uid_by_username', return_value=1001):
                        manager.run()
                    self.assertIs(manager.packages_ready, ready)
                    self.assertEqual([result.status for result in manager.results], [outcome])
