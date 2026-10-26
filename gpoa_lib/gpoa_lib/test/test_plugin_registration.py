import dataclasses
import unittest

from gpoa_lib import ApplierPluginRunner, PluginRegistration
from gpoa_lib.storage.policy_source import normalize_path, within_branch


class PluginRegistrationTests(unittest.TestCase):
    def test_status_capability_is_optional_and_names_a_trusted_factory(self):
        legacy = PluginRegistration('example', 'example_plugin', ('Software/Example',),
                                    ('machine',), True, 'context')
        self.assertIsNone(legacy.status_factory)
        self.assertTrue(legacy.file_cache)
        registration = PluginRegistration('example', 'example_plugin', ('Software/Example',),
                                          status_factory='create_status_checker')
        self.assertEqual(registration.status_factory, 'create_status_checker')
        for value in ('', '../checker', 'module.checker', '/tmp/checker', True, 1, lambda: None):
            with self.subTest(value=type(value).__name__), self.assertRaises(ValueError):
                PluginRegistration('example', 'example_plugin', ('Software/Example',), status_factory=value)

    def test_registration_is_detached_immutable_configuration(self):
        branches = [r'\Software\Example\Settings']
        contexts = ['machine', 'user']
        registration = PluginRegistration('example', 'example_plugin', branches, contexts)
        branches.clear()
        contexts.clear()
        self.assertEqual(registration.branches, ('Software/Example/Settings',))
        self.assertEqual(registration.contexts, ('machine', 'user'))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            registration.module = 'other'

    def test_module_paths_and_invalid_capabilities_are_rejected(self):
        for module in ('../evil', '/tmp/evil', 'package.plugin', '', None):
            with self.subTest(module=module), self.assertRaises(ValueError):
                PluginRegistration('example', module, ('Software/Example',))
        for kwargs in ({'branches': ()}, {'contexts': ('root',)}, {'file_cache': 1}):
            args = {'branches': ('Software/Example',), **kwargs}
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                PluginRegistration('example', 'example_plugin', **args)

    def test_paths_are_component_bounded_and_case_insensitive(self):
        self.assertEqual(normalize_path(r'\Software\Example//key'), 'Software/Example/key')
        self.assertTrue(within_branch('software/EXAMPLE/key', 'Software/Example'))
        self.assertFalse(within_branch('Software/ExampleExtra/key', 'Software/Example'))
        for path in ('', '../Software/key', 'Software/./key', 'Software/a\nkey'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                normalize_path(path)

    def test_default_runner_has_no_implicit_plugin_catalog(self):
        runner = ApplierPluginRunner(data={'Software/Example': {'field': 1}})
        self.assertEqual(runner.list_plugins(), [])
        self.assertIsNone(runner.resolve('Software/Example/field'))
        self.assertFalse(runner.check('example'))
        self.assertFalse(runner.create('example'))
        self.assertFalse(runner.run('example'))
