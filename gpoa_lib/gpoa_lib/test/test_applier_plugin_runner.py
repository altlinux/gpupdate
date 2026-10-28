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

from contextlib import contextmanager
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gpoa_lib import ApplierPluginRunner, PluginRegistration, Result
from gpoa_lib.applier_result import ApplierResult, ItemStatus


BRANCH = 'Software/Example/Settings'
KEY = BRANCH + '/Setting'
REGISTRATIONS = (PluginRegistration('example', 'example_applier', (BRANCH,)),)
PLUGIN = '''
from gpoa_lib import FrontendPlugin, ApplierResult
calls = []
class Probe(FrontendPlugin):
    def run(self):
        calls.append(('apply', self.username))
        return ApplierResult.applied('example')
    def set_context(self, machine, username):
        self.context = (machine, username)
def create_machine_applier(data, username=None, fs_file_cache=None, registry_path=None):
    calls.append(('create', registry_path))
    return Probe(data, username, fs_file_cache, registry_path)
def create_user_applier(data, username=None, fs_file_cache=None, registry_path=None):
    return Probe(data, username, fs_file_cache, registry_path)
'''


class ApplierPluginRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.directory_patch = patch(
            'gpoa_lib.applier_plugin_runner.PLUGIN_DIR', self.directory)
        self.directory_patch.start()
        self.addCleanup(self.directory_patch.stop)
        self.data = {BRANCH: {'Setting': 'secure',
                              'OtherSetting': 'protected'},
                     'Software/Unrelated': {'secret': 'not for this plugin'}}
        self.write_plugin()

    def write_plugin(self, text=PLUGIN, name='example_applier'):
        path = self.directory / (name + '.py')
        path.write_text(text)
        path.chmod(0o644)
        return path

    def runner(self, **kwargs):
        kwargs.setdefault('data', self.data)
        kwargs.setdefault('registrations', REGISTRATIONS)
        return ApplierPluginRunner(**kwargs)

    @contextmanager
    def caller(self, real_uid, effective_uid):
        # Model process credentials and a trusted root-owned installation,
        # independently of the account running these tests.
        original_stat = Path.stat

        def installed_stat(path, *args, **kwargs):
            info = original_stat(path, *args, **kwargs)
            if path == self.directory or path.parent == self.directory:
                info = os.stat_result((*info[:4], 0, *info[5:]))
            return info

        with patch('gpoa_lib.applier_plugin_runner.os.getuid', return_value=real_uid), \
                patch('gpoa_lib.applier_plugin_runner.os.geteuid', return_value=effective_uid), \
                patch.object(Path, 'stat', autospec=True, side_effect=installed_stat), \
                patch.object(Path, 'lstat', autospec=True,
                             side_effect=lambda path: installed_stat(path, follow_symlinks=False)):
            yield

    def test_public_api_and_exact_measure_resolve_without_importing_plugins(self):
        self.write_plugin('raise RuntimeError("not imported during resolve")')
        runner = self.runner()
        for path in ('/' + KEY, KEY.replace('/', '\\'), KEY.lower(), BRANCH):
            with self.subTest(path=path):
                self.assertEqual(runner.resolve(path), 'example')
        self.assertIsNone(runner.resolve(BRANCH + '-extra/key'))
        self.assertIsNone(runner.resolve('Software/Unrelated/key'))
        self.assertIn('example', runner.list_plugins())
        self.assertFalse(runner.check('example'))

    def test_check_does_not_construct_or_read_database(self):
        self.write_plugin(PLUGIN.replace(
            "calls.append(('create', registry_path))", "raise AssertionError('constructor')"))
        runner = self.runner(db_name='missing', data=None)
        with patch.object(runner, '_read_data', side_effect=AssertionError('read')):
            result = runner.check('example', keys=['/' + KEY])
        self.assertTrue(result, result.error)
        self.assertEqual(result.data['context'], 'machine')

    def test_selected_keys_are_detached_and_unrelated_keys_are_hidden(self):
        original = copy.deepcopy(self.data)
        result = self.runner().create('example', keys=['/' + KEY])
        self.assertTrue(result, result.error)
        obj = result.data
        self.assertEqual(obj.dict_dconf_db, {BRANCH: {'Setting': 'secure'}})
        self.assertEqual(obj._registry_path, BRANCH)
        self.assertEqual(obj.context, (True, None))
        obj.dict_dconf_db[BRANCH]['Setting'] = 'changed'
        self.assertEqual(self.data, original)

    def test_default_selection_is_only_registered_branch_and_preserves_types(self):
        self.data[BRANCH]['structured'] = {'a': [True, 0, None, 'тест']}
        obj = self.runner().create('example').data
        self.assertEqual(set(obj.dict_dconf_db), {BRANCH})
        self.assertEqual(obj.dict_dconf_db[BRANCH]['structured'], {'a': [True, 0, None, 'тест']})

    def test_empty_missing_or_foreign_selection_never_calls_factory(self):
        runner = self.runner()
        for keys in ([], [KEY + '-absent'], ['Software/Unrelated/secret'], KEY):
            with self.subTest(keys=keys):
                result = runner.run('example', keys=keys)
                self.assertFalse(result)
                self.assertEqual(result.data.status, 'failed')
        self.assertEqual(runner._modules.get('example').calls, [])

    def test_custom_full_registry_path_not_appended_with_plugin_name(self):
        custom = 'Software/Example/Settings'
        result = self.runner(data={custom: {'flag': False}}).create(
            'example', registry_path=custom, keys=[custom + '/flag'])
        self.assertTrue(result, result.error)
        self.assertEqual(result.data._registry_path, custom)
        self.assertEqual(result.data.dict_dconf_db, {custom: {'flag': False}})

    def test_legacy_three_argument_factory_and_custom_path_rejection(self):
        self.write_plugin(PLUGIN.replace(
            ', registry_path=None):\n    calls.append', '):\n    registry_path = None\n    calls.append', 1))
        runner = self.runner()
        self.assertTrue(runner.run('example', keys=[KEY]))
        result = runner.run('example', registry_path='Software/Custom')
        self.assertFalse(result)
        self.assertIn('registry_path', result.error)

    def test_factory_exception_is_not_retried_as_legacy_signature(self):
        self.write_plugin(PLUGIN.replace(
            "return Probe(data, username, fs_file_cache, registry_path)",
            "raise TypeError('inside factory')", 1))
        runner = self.runner()
        result = runner.run('example', keys=[KEY])
        self.assertFalse(result)
        self.assertIn('inside factory', result.error)
        self.assertEqual(len(runner._modules['example'].calls), 1)

    def test_unknown_missing_broken_unsafe_and_none_plugins_fail(self):
        self.assertFalse(self.runner().run('unknown'))
        path = self.directory / 'example_applier.py'
        path.unlink()
        self.assertFalse(self.runner().run('example'))
        self.write_plugin('this is not python !!!')
        self.assertFalse(self.runner().run('example'))
        self.write_plugin('value = 1')
        self.assertFalse(self.runner().run('example'))
        self.write_plugin('def create_machine_applier(data, username, fs_file_cache): return None')
        self.assertFalse(self.runner().run('example'))
        self.write_plugin().chmod(0o666)
        self.assertFalse(self.runner().check('example'))
        path.unlink()
        path.symlink_to(self.write_plugin(name='other'))
        self.assertFalse(self.runner().check('example'))

    def test_user_context_requires_positive_resolvable_uid_and_declared_support(self):
        runner = self.runner(uid=1234)
        with patch('pwd.getpwuid', side_effect=AssertionError('must reject example first')):
            self.assertFalse(runner.run('example'))
        for uid in (0, -1, True, '1234'):
            with self.subTest(uid=uid):
                self.assertFalse(self.runner(uid=uid).run('example'))
        registration = PluginRegistration('example', 'example_applier', (BRANCH,), ('machine', 'user'))
        runner = self.runner(uid=1234, registrations=[registration])
        with patch('pwd.getpwuid', side_effect=KeyError(1234)):
            self.assertFalse(runner.run('example'))
        with patch('pwd.getpwuid', return_value=SimpleNamespace(pw_name='fixture')), \
                self.caller(0, 0):
            obj = runner.create('example', keys=[KEY]).data
            with patch.object(obj, 'apply_user', return_value=ApplierResult.applied('example')) as user, \
                    patch.object(runner, 'create', return_value=Result.ok_result(obj)):
                self.assertTrue(runner.run('example'))
            user.assert_called_once_with('fixture')

    def test_no_user_to_machine_factory_fallback(self):
        registration = PluginRegistration('example', 'example_applier', (BRANCH,), ('user',))
        self.write_plugin(PLUGIN.replace('def create_user_applier', 'def unsupported_user_factory'))
        with patch('pwd.getpwuid', return_value=SimpleNamespace(pw_name='fixture')), \
                self.caller(0, 0):
            self.assertFalse(self.runner(uid=1234, registrations=[registration]).run('example'))

    @patch('gpoa_lib.util.system.with_privileges')
    def test_user_application_preserves_the_underlying_exception_reason(self, privileges):
        privileges.side_effect = lambda _username, func: json.loads(json.dumps(func()))
        registration = PluginRegistration('example', 'example_applier', (BRANCH,), ('user',))
        for failure, expected in (("RuntimeError('deliberate-fixture-cause')", 'deliberate-fixture-cause'),
                                  ("PermissionError(13, 'Permission denied')", 'Permission denied'),
                                  ('RuntimeError()', 'RuntimeError')):
            with self.subTest(failure=failure):
                self.write_plugin(PLUGIN.replace("return ApplierResult.applied('example')", 'raise ' + failure))
                with patch('pwd.getpwuid', return_value=SimpleNamespace(pw_name='fixture')), self.caller(0, 0):
                    result = self.runner(uid=1234, registrations=[registration]).run('example')
                self.assertFalse(result)
                self.assertEqual(result.data.status, 'failed')
                self.assertIn(expected, result.error)
                self.assertIn(expected, result.data.error)

    def test_mixed_user_execution_uids_are_rejected_before_plugin_import(self):
        registration = PluginRegistration('example', 'example_applier', (BRANCH,), ('user',))
        self.write_plugin('raise AssertionError("entrypoint imported")')
        for real_uid, effective_uid in ((1234, 0), (0, 1234), (1234, 5678)):
            with self.subTest(real_uid=real_uid, effective_uid=effective_uid), \
                    self.caller(real_uid, effective_uid), \
                    patch('pwd.getpwuid', return_value=SimpleNamespace(pw_name='fixture')):
                runner = self.runner(uid=1234, registrations=[registration])
                for operation in (runner.check, runner.create, runner.run):
                    with self.subTest(operation=operation.__name__):
                        result = operation('example')
                        self.assertFalse(result)
                        self.assertIn('matching real and effective UIDs', result.error)

    def test_machine_context_retains_current_privileges_with_mixed_uids(self):
        with self.caller(1234, 0):
            result = self.runner().run('example')
        self.assertTrue(result, result.error)

    def test_strict_results_preserve_payload(self):
        runner = self.runner()
        obj = runner.create('example', keys=[KEY]).data
        for status in ('applied', 'partial', 'skipped', 'failed', 'not_implemented', 'invalid'):
            expected = ApplierResult('example', status, error=None)
            with self.subTest(status=status), patch.object(
                    runner, 'create', return_value=Result.ok_result(obj)), \
                    patch.object(obj, 'run', return_value=expected):
                result = runner.run('example')
                self.assertEqual(bool(result), status == 'applied')
                self.assertIs(result.data, expected)
        for item_result in ('failed', 'skipped', 'unknown'):
            expected = ApplierResult.applied('example', [ItemStatus(KEY, 'set', item_result)])
            with patch.object(runner, 'create', return_value=Result.ok_result(obj)), \
                    patch.object(obj, 'run', return_value=expected):
                self.assertFalse(runner.run('example'))

    def test_legacy_or_exception_results_are_not_confirmed_application(self):
        runner = self.runner()
        obj = runner.create('example', keys=[KEY]).data
        for value in (None, False, True, 'applied'):
            with self.subTest(value=value), patch.object(
                    runner, 'create', return_value=Result.ok_result(obj)), \
                    patch.object(obj, 'run', return_value=value):
                self.assertFalse(runner.run('example'))
        with patch.object(obj, 'run', side_effect=OSError('fixture failure')), \
                patch.object(runner, 'create', return_value=Result.ok_result(obj)):
            self.assertFalse(runner.run('example'))

    def test_explicit_catalog_is_extensible_and_rejects_ambiguous_routes(self):
        self.write_plugin(name='custom_entrypoint')
        registrations = [PluginRegistration('custom', 'custom_entrypoint', ('Software/Custom',))]
        runner = ApplierPluginRunner(data={'Software/Custom': {'x': 1}}, registrations=registrations)
        self.assertEqual(runner.resolve('/Software/Custom/x'), 'custom')
        self.assertEqual(runner.list_plugins(), ['custom'])
        self.assertTrue(runner.run('custom'))
        self.assertFalse(runner.check('example'))
        self.assertFalse(self.runner().check('custom'))
        self.assertEqual(ApplierPluginRunner().list_plugins(), [])
        with self.assertRaises(ValueError):
            PluginRegistration('bad', '../outside', (BRANCH,))
        with self.assertRaises(ValueError):
            ApplierPluginRunner(registrations=[
                PluginRegistration('first', 'example_applier', (BRANCH,)),
                PluginRegistration('second', 'other', (BRANCH,)),
            ]).resolve(KEY)

    def test_read_failure_no_source_and_bad_shape_never_apply(self):
        for runner in (self.runner(data=None), self.runner(data={BRANCH: 'not a mapping'}),
                       self.runner(db_name='../not-a-db', data=None)):
            with self.subTest(runner=runner):
                self.assertFalse(runner.run('example'))
        runner = self.runner(db_name='local', data=None)
        with patch.object(runner, '_read_data', side_effect=OSError('database unavailable')):
            result = runner.run('example')
        self.assertFalse(result)
        self.assertIn('database unavailable', result.error)

    def test_native_database_roundtrip_types_exact_keys_and_no_source_fallback(self):
        from gi.repository import GLib
        ini = self.directory / 'db.d'
        ini.mkdir()
        (ini / 'policy').write_text(
            '[' + BRANCH + "]\nSetting='secure'\n"
            "enabled=true\ncount=0\nitems=['first', 'второй']\n"
            "object={'key': 'value'}\n[Software/Unrelated]\nsecret='hidden'\n"
            "[/]\ntop='hidden'\n")
        subprocess.run(['dconf', 'compile', str(self.directory / 'local'), str(ini)],
                       check=True, capture_output=True)
        with patch('gpoa_lib.applier_plugin_runner.DCONF_DB_DIR', self.directory):
            obj = self.runner(db_name='local', data=None).create('example').data
            self.assertEqual(obj.dict_dconf_db, {BRANCH: {
                'Setting': 'secure', 'enabled': True,
                'count': 0, 'items': ['first', 'второй'], 'object': {'key': 'value'}}})
            selected = self.runner(db_name='local', data=None).create('example', keys=['/' + KEY])
            self.assertEqual(selected.data.dict_dconf_db, {BRANCH: {
                'Setting': 'secure'}})
            self.assertFalse(self.runner(db_name='missing', data=None).run('example'))
            with patch.object(GLib, 'file_get_contents', return_value=(False, b'')):
                self.assertFalse(self.runner(db_name='local', data=None).run('example'))
            (self.directory / 'local').write_bytes(b'not gvdb')
            self.assertFalse(self.runner(db_name='local', data=None).run('example'))

    def test_native_database_preserves_logical_numeric_and_escaped_names(self):
        from gpoa_lib.util.ini_writer import write_ini_sections

        branch = 'Software/Example'
        data = {
            branch + '/Rules': {'1': 'first', 'gpupdate-numseg-1': 'literal',
                               'gpupdate-escseg-name': 'escaped'},
            branch + '/Rules/2': {'value': 0},
            branch + '/gpupdate-numseg-branch': {'flag': 'value'},
        }
        ini = self.directory / 'db.d'
        ini.mkdir()
        with (ini / 'policy').open('w') as stream:
            write_ini_sections(stream, data)
        subprocess.run(['dconf', 'compile', str(self.directory / 'local'), str(ini)],
                       check=True, capture_output=True)

        with patch('gpoa_lib.applier_plugin_runner.DCONF_DB_DIR', self.directory):
            runner = self.runner(db_name='local', data=None)
            created = runner.create('example', registry_path=branch)
            self.assertTrue(created, created.error)
            self.assertEqual(created.data.dict_dconf_db, data)

            keys = [branch + '/Rules/1', branch + '/Rules/gpupdate-numseg-1',
                    branch + '/Rules/gpupdate-escseg-name', branch + '/Rules/2/value']
            selected = runner.create('example', registry_path=branch, keys=keys)
            control = self.runner(data=data).create(
                'example', registry_path=branch, keys=keys)
            self.assertTrue(selected, selected.error)
            self.assertTrue(control, control.error)
            self.assertEqual(selected.data.dict_dconf_db, control.data.dict_dconf_db)

            numeric_branch = runner.create('example', registry_path=branch + '/Rules/2')
            self.assertTrue(numeric_branch, numeric_branch.error)
            self.assertEqual(numeric_branch.data.dict_dconf_db,
                             {branch + '/Rules/2': {'value': 0}})

    def test_literal_database_target_and_user_policy_database_are_explicit(self):
        from gi.repository import GLib
        registration = PluginRegistration('example', 'example_applier', (BRANCH,), ('user',))
        with patch('gpoa_lib.applier_plugin_runner.DCONF_DB_DIR', self.directory), \
                patch('pwd.getpwuid', return_value=SimpleNamespace(pw_name='fixture')), \
                self.caller(0, 0), \
                patch.object(GLib, 'file_get_contents', side_effect=OSError('fixture')) as reader:
            for db, expected in [('local', 'local'), ('policy', 'policy1234')]:
                self.assertFalse(ApplierPluginRunner(
                    db_name=db, uid=1234, registrations=[registration]).run('example'))
                self.assertEqual(reader.call_args.args, (str(self.directory / expected),))

    def test_only_selected_module_common_factory_and_positional_registry_path(self):
        self.write_plugin('raise AssertionError("unrelated module imported")', 'unrelated')
        self.write_plugin(PLUGIN.replace('create_machine_applier', 'create_plugin').replace(
            'fs_file_cache=None, registry_path=None):',
            'fs_file_cache=None, registry_path=None, /):'))
        self.assertTrue(self.runner().run('example', keys=[KEY]))

    def test_cache_is_opt_in_and_not_created_during_check(self):
        registration = PluginRegistration('example', 'example_applier', (BRANCH,), file_cache=True)
        runner = self.runner(registrations=[registration])
        cache = object()
        with patch.object(runner, '_get_file_cache', return_value=cache) as get_cache:
            self.assertTrue(runner.check('example'))
            get_cache.assert_not_called()
            obj = runner.create('example', keys=[KEY]).data
        self.assertIs(obj.file_cache, cache)
        get_cache.assert_called_once_with(None)

    def test_scope_is_not_changed_and_current_user_execution_does_not_switch_privileges(self):
        registration = PluginRegistration('example', 'example_applier', (BRANCH,), ('user',))
        runner = self.runner(uid=1234, registrations=[registration])
        with patch('pwd.getpwuid', return_value=SimpleNamespace(pw_name='fixture')), \
                self.caller(1234, 1234):
            obj = runner.create('example', keys=[KEY]).data
            with patch.object(runner, 'create', return_value=Result.ok_result(obj)), \
                    patch.object(obj, 'apply_user', side_effect=AssertionError('switch')):
                self.assertTrue(runner.run('example'))
        with patch('pwd.getpwuid', return_value=SimpleNamespace(pw_name='fixture')), \
                self.caller(5678, 5678):
            self.assertFalse(runner.check('example'))

    def test_duplicate_or_malformed_policy_keys_are_rejected_before_factory(self):
        self.assertFalse(self.runner().run('example', keys=[KEY, KEY.lower()]))
        for leaf in ('', '../outside', 'nested/key', 'bad\x00key'):
            with self.subTest(leaf=leaf):
                self.assertFalse(self.runner(data={BRANCH: {leaf: 1}}).run('example'))
        duplicate = {BRANCH: {'field': 1}, BRANCH.lower(): {'FIELD': 2}}
        self.assertFalse(self.runner(data=duplicate).run('example'))

    def test_unicode_case_insensitive_branch_matching_does_not_truncate_suffix(self):
        registration = PluginRegistration('custom', 'example_applier', ('Software/STRASSE',))
        result = ApplierPluginRunner(data={'Software/straße/Sub': {'field': 1}},
                                     registrations=[registration]).create('custom')
        self.assertTrue(result, result.error)
        self.assertEqual(result.data.dict_dconf_db, {'Software/STRASSE/Sub': {'field': 1}})

    def test_multiple_branches_preserve_factory_default_and_select_exact_values(self):
        registration = PluginRegistration('custom', 'example_applier',
                                          ('Software/First', 'Software/Second'))
        self.write_plugin(PLUGIN.replace('registry_path=None):',
                                         "registry_path='Software/First'):"))
        result = ApplierPluginRunner(data={'Software/First': {'one': 1},
                                          'Software/Second/Sub': {'two': 2}},
                                     registrations=[registration]).create('custom')
        self.assertTrue(result, result.error)
        self.assertEqual(result.data._registry_path, 'Software/First')
        self.assertEqual(set(result.data.dict_dconf_db),
                         {'Software/First', 'Software/Second/Sub'})

    def test_user_base_class_serialization_and_worker_failure_are_respected(self):
        registration = PluginRegistration('example', 'example_applier', (BRANCH,), ('user',))
        runner = self.runner(uid=1234, registrations=[registration])
        expected = ApplierResult.applied('example', [ItemStatus(KEY, 'set', 'success')])
        expected.metadata['fixture'] = ['value', False, 0]
        with patch('pwd.getpwuid', return_value=SimpleNamespace(pw_name='fixture')), \
                self.caller(0, 0):
            obj = runner.create('example', keys=[KEY]).data
            with patch.object(runner, 'create', return_value=Result.ok_result(obj)), \
                    patch.object(obj, 'run', return_value=expected), \
                    patch('gpoa_lib.util.system.with_privileges',
                          side_effect=lambda username, callback: callback()) as worker:
                result = runner.run('example')
            self.assertTrue(result, result.error)
            self.assertIsNot(result.data, expected)
            self.assertEqual(result.data.to_dict(), expected.to_dict())
            self.assertEqual(worker.call_args.args[0], 'fixture')
            with patch.object(runner, 'create', return_value=Result.ok_result(obj)), \
                    patch('gpoa_lib.util.system.with_privileges', return_value=False):
                self.assertFalse(runner.run('example'))

    def test_plugin_system_exit_is_failure_but_keyboard_interrupt_propagates(self):
        self.write_plugin('raise SystemExit(9)')
        self.assertFalse(self.runner().check('example'))
        self.write_plugin(PLUGIN.replace(
            "return Probe(data, username, fs_file_cache, registry_path)",
            "raise SystemExit(7)", 1))
        self.assertFalse(self.runner().run('example'))
        runner = self.runner()
        with patch.object(runner, '_read_data', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                runner.create('example')

    def test_original_plugin_base_subclasses_remain_supported(self):
        self.write_plugin(PLUGIN.replace(
            'from gpoa_lib import FrontendPlugin, ApplierResult',
            'from gpoa_lib import ApplierResult\n'
            'from gpoa_lib.plugin.plugin import plugin as FrontendPlugin'))
        self.assertTrue(self.runner().run('example', keys=[KEY]))

    def test_created_objects_keep_module_identity_after_runner_is_discarded(self):
        import gc
        import sys

        obj = self.runner().create('example', keys=[KEY]).data
        gc.collect()
        self.assertIs(sys.modules[obj.__class__.__module__].Probe, obj.__class__)
        self.assertEqual(obj.apply().status, 'applied')

    def test_concurrent_runners_do_not_observe_partially_imported_module(self):
        from concurrent.futures import ThreadPoolExecutor

        self.write_plugin('import time\ntime.sleep(0.05)\n' + PLUGIN)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.runner().run('example', keys=[KEY]), range(4)))
        self.assertTrue(all(results), [result.error for result in results])

    def test_context_aware_factory_receives_explicit_intent_before_construction(self):
        source = '''
from gpoa_lib import FrontendPlugin, ApplierResult, StorageAdapter
from gpoa_lib.frontend.applier_frontend import check_enabled
class Probe(FrontendPlugin):
    def __init__(self, data, username, cache, registry_path, *, execution_context=None):
        super().__init__(data, username, cache, registry_path,
                         execution_context=execution_context)
        self.enabled = check_enabled(StorageAdapter.from_dict(data), 'Fixture', True,
                                     execution_context=self.execution_context)
    def run(self):
        return ApplierResult.applied('example') if self.enabled else ApplierResult.skipped('example')
def create_machine_applier(data, username=None, fs_file_cache=None, registry_path=None,
                           *, execution_context=None):
    return Probe(data, username, fs_file_cache, registry_path,
                 execution_context=execution_context)
'''
        self.write_plugin(source)
        registration = PluginRegistration('example', 'example_applier', (BRANCH,),
                                          activation_contract='context')
        runner = self.runner(registrations=[registration])
        self.assertTrue(runner.check('example'))
        obj = runner.create('example', keys=[KEY]).data
        self.assertIs(obj.execution_context, runner.execution_context)
        self.assertTrue(obj.enabled)
        self.assertTrue(runner.run('example', keys=[KEY]))
        # The same factory still defaults to the policy gate under ordinary GPO use.
        factory = runner._modules['example'].create_machine_applier
        self.assertEqual(factory({BRANCH: {'x': 1}}, None, None, BRANCH).apply().status, 'skipped')

    def test_declared_context_contract_cannot_be_silently_ignored(self):
        registration = PluginRegistration('example', 'example_applier', (BRANCH,),
                                          activation_contract='context')
        runner = self.runner(registrations=[registration])
        self.assertFalse(runner.check('example'))  # Existing four-argument factory lacks context.
        self.write_plugin(PLUGIN.replace(
            'fs_file_cache=None, registry_path=None):',
            'fs_file_cache=None, registry_path=None, *, execution_context=None):'))
        runner = self.runner(registrations=[registration])
        self.assertTrue(runner.check('example'))  # Signature alone is only preflight.
        self.assertFalse(runner.run('example', keys=[KEY]))  # Factory did not forward it.

    def test_independent_plugins_keep_legacy_factories_and_explicit_runner_context(self):
        from gpoa_lib import ExecutionContext

        runner = self.runner()
        self.assertEqual(runner.execution_context, ExecutionContext('explicit'))
        self.assertEqual(runner.check('example').data['activation_contract'], 'independent')
        self.assertTrue(runner.run('example', keys=[KEY]))
        with self.assertRaises(ValueError):
            PluginRegistration('example', 'example_applier', (BRANCH,), activation_contract='force')

    def test_independent_legacy_kwargs_do_not_receive_a_new_activation_argument(self):
        self.write_plugin(PLUGIN + '''
def create_machine_applier(data, username=None, fs_file_cache=None, **kwargs):
    assert set(kwargs) == {'registry_path'}, kwargs
    return Probe(data, username, fs_file_cache, **kwargs)
''')
        result = self.runner().run('example', keys=[KEY])
        self.assertTrue(result, result.error)

    def test_context_contract_can_explicitly_opt_in_via_kwargs(self):
        self.write_plugin(PLUGIN + '''
def create_machine_applier(data, username=None, fs_file_cache=None, **kwargs):
    assert kwargs['execution_context'].is_explicit
    return Probe(data, username, fs_file_cache, **kwargs)
''')
        registration = PluginRegistration('example', 'example_applier', (BRANCH,),
                                          activation_contract='context')
        result = self.runner(registrations=[registration]).run('example', keys=[KEY])
        self.assertTrue(result, result.error)


if __name__ == '__main__':
    unittest.main()
