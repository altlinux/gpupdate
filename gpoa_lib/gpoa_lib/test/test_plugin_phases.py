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

"""Early prerequisites must not import late/disabled plugins or mix factories."""

from pathlib import Path
import os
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
    def user_manager(self, root, *, ready=1, machine_flags=None, user_flags=None, disabled=False):
        flags = {'Plugins': 1, 'RequiredPluginsBeforePackages': ['machine_source']}
        machine = {'Software/BaseALT/Policies/GPUpdate': dict(flags, **(machine_flags or {})),
                   'Software/Example/Source': {'Ready': ready}}
        user = {'Software/BaseALT/Policies/GPUpdate': dict(flags, **(user_flags or {})),
                'Software/Example/Source': {'Ready': 1 - ready}}
        view = SimpleNamespace(uid=1001, get_policy_data=lambda uid=None:
                               machine if uid is None else user)
        return plugin_manager(False, 'fixture-user', registry_view=view,
                              phase='before_packages', plugin_dirs=[root], plugins_disabled=disabled)

    def manager(self, root, flags=None, disabled=False):
        storage = Mock()
        storage.get_dictionary_from_dconf_file_db.return_value = {
            'Software/BaseALT/Policies/GPUpdate': flags or {'Plugins': 1}}
        with patch('gpoa_lib.plugin.plugin_manager.registry_factory', return_value=storage):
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

    def test_disabled_plugins_never_block_without_explicit_requirements(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'bad.py').write_text('syntax !')
            for flags, disabled in (({'Plugins': 0}, False), ({'Plugins': 1}, True)):
                manager = self.manager(root, flags, disabled)
                manager.run()
                self.assertTrue(manager.packages_ready)

    def test_missing_disabled_or_incomplete_required_plugin_blocks_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for source in (None, EARLY, EARLY.replace('ApplierResult.applied(self.plugin_name)', 'True')):
                if source is not None:
                    (root / 'early.py').write_text(source)
                for enabled in (0, 1):
                    manager = self.manager(root, {'Plugins': enabled,
                        'RequiredPluginsBeforePackages': ['early']})
                    manager.run()
                    expected = source == EARLY and enabled == 1
                    self.assertEqual(manager.packages_ready, expected)

    def test_only_optional_row_rejections_allow_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry = root / 'early.py'
            for outcome, flag, required, ready in (
                    ('partial', True, [], True), ('partial', True, ['early'], False),
                    ('partial', False, [], False), ('failed', True, [], False)):
                with self.subTest(outcome=outcome, flag=flag, required=required):
                    entry.write_text(EARLY.replace(
                        'return ApplierResult.applied(self.plugin_name)',
                        'from gpoa_lib.applier_result import ItemStatus\n'
                        f'        return ApplierResult(self.plugin_name, {outcome!r}, '
                        "items=[ItemStatus('row 1', 'add', 'skipped')], "
                        f"metadata={{'optional_policy_skips': {flag!r}, 'configuration_ready': False}})"))
                    manager = self.manager(root, {'Plugins': 1, 'RequiredPluginsBeforePackages': required})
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

    def test_completed_optional_withdrawal_never_satisfies_a_required_plugin(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for required, error, absent, ready in (([], None, True, True),
                    (['early'], None, True, False), ([], 'failed operation', True, False),
                    ([], None, 1, False), ([], None, False, False)):
                with self.subTest(required=required, error=error, absent=absent):
                    (root / 'early.py').write_text(EARLY.replace(
                        'return ApplierResult.applied(self.plugin_name)',
                        f"return ApplierResult(self.plugin_name, 'applied', error={error!r}, "
                        f"metadata={{'configuration_absent': {absent!r}, 'configuration_ready': False}})"))
                    manager = self.manager(root, {'Plugins': 1, 'RequiredPluginsBeforePackages': required})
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

    def test_required_machine_plugin_observes_only_the_machine_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'machine_source.py').write_text(MACHINE_ONLY)
            manager = self.user_manager(root)
            manager.run()
            self.assertTrue(manager.packages_ready, [result.to_dict() for result in manager.results])
            self.assertEqual(len(manager.results), 1)
            self.assertEqual(manager.results[0].metadata['readiness_context'], 'machine')
            self.assertTrue(manager.results[0].metadata['read_only'])
            manager.run()
            self.assertEqual(len(manager.results), 1, 'readiness must be checked once per pass')

    def test_configuration_prerequisite_is_not_an_index_readiness_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = MACHINE_ONLY.replace("{'packages_ready': ready}", "{'configuration_ready': ready}")
            (root / 'machine_source.py').write_text(source)
            manager = self.user_manager(root)
            manager.run()
            self.assertTrue(manager.packages_ready, [result.to_dict() for result in manager.results])
            self.assertTrue(manager.results[0].metadata['configuration_ready'])
            self.assertNotIn('packages_ready', manager.results[0].metadata)
            for metadata in ("{'configuration_ready': 1}", "{'configuration_ready': False}",
                             "{'configuration_ready': True, 'packages_ready': False}"):
                with self.subTest(metadata=metadata):
                    (root / 'machine_source.py').write_text(MACHINE_ONLY.replace(
                        "{'packages_ready': ready}", metadata))
                    manager = self.user_manager(root)
                    manager.run()
                    self.assertFalse(manager.packages_ready)

    def test_compliance_without_explicit_readiness_or_with_bad_status_is_insufficient(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for metadata in ('{}', "{'packages_ready': 1}", "{'packages_ready': False}"):
                with self.subTest(metadata=metadata):
                    (root / 'machine_source.py').write_text(MACHINE_ONLY.replace(
                        "{'packages_ready': ready}", metadata))
                    manager = self.user_manager(root)
                    manager.run()
                    self.assertFalse(manager.packages_ready)
            (root / 'machine_source.py').write_text(MACHINE_ONLY.replace(
                "'compliant'", "'non_compliant'"))
            manager = self.user_manager(root)
            manager.run()
            self.assertFalse(manager.packages_ready)
            (root / 'machine_source.py').write_text(MACHINE_ONLY)
            manager = self.user_manager(root, ready=0)
            manager.run()
            self.assertFalse(manager.packages_ready, 'a ready User value must not mask Machine state')

    def test_machine_status_forwards_only_the_explicit_diagnostic_on_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            entrypoint = Path(directory) / 'machine_source.py'
            entrypoint.write_text(MACHINE_ONLY.replace(
                "PluginStatusItem(key, 'compliant')",
                "PluginStatusItem(key, 'error', detail='private backend detail')").replace(
                "{'packages_ready': ready}",
                "{'configuration_ready': False, 'policy_diagnostic': 'CA row 1: invalid name'}"))
            manager = self.user_manager(Path(directory))
            manager.run()
            self.assertFalse(manager.packages_ready)
            self.assertEqual(manager.results[0].metadata['policy_diagnostic'], 'CA row 1: invalid name')
            self.assertNotIn('private backend detail', str(manager.results[0].to_dict()))

    def test_disabled_machine_or_user_plugin_never_imports_its_checker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'machine_source.py').write_text("raise AssertionError('disabled import')\n" + MACHINE_ONLY)
            for options in ({'machine_flags': {'Plugins': 0}},
                            {'machine_flags': {'PluginsList': []}},
                            {'user_flags': {'PluginsList': []}}, {'disabled': True}):
                with self.subTest(options=options):
                    manager = self.user_manager(root, **options)
                    manager.run()
                    self.assertFalse(manager.packages_ready)
                    self.assertTrue(all('readiness_status' not in result.metadata for result in manager.results))

    def test_unrequired_machine_plugin_is_not_imported_and_missing_status_blocks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entrypoint = root / 'machine_source.py'
            entrypoint.write_text("raise AssertionError('unrequired import')\n" + MACHINE_ONLY)
            manager = self.user_manager(root, user_flags={'RequiredPluginsBeforePackages': []})
            manager.run()
            self.assertTrue(manager.packages_ready)
            self.assertEqual(manager.results, [])
            entrypoint.write_text(MACHINE_ONLY.replace('def create_status_checker(', 'def unsupported_checker('))
            manager = self.user_manager(root)
            manager.run()
            self.assertFalse(manager.packages_ready)

    def test_machine_read_failure_does_not_fall_back_to_ready_user_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'machine_source.py').write_text(MACHINE_ONLY)
            manager = self.user_manager(root)
            manager._registry_view.get_policy_data = lambda: (_ for _ in ()).throw(PermissionError('private'))
            manager.run()
            self.assertFalse(manager.packages_ready)
            self.assertNotIn('private', str([result.to_dict() for result in manager.results]))
