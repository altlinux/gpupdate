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

"""Installed plugin discovery and detailed catalogs never execute code."""

from pathlib import Path
import tempfile
import unittest

from gpoa_lib.handler_catalog import HandlerCatalog
from gpoa_lib.plugin_registration import PluginRegistration


PLUGIN = '''
raise AssertionError('discovery must not import')
class UnfamiliarPlugin(FrontendPlugin):
    __registry_path = 'Software/Probe'
def create_machine_applier(data, username=None, fs_file_cache=None):
    return UnfamiliarPlugin(data, username, fs_file_cache)
'''


class HandlerCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.module = self.directory / 'unfamiliar_applier.py'
        self.module.write_text(PLUGIN)

    def test_static_builtin_routes_include_auxiliary_branches(self):
        catalog = HandlerCatalog(builtins=True)
        for key, name in (
                ('software\\basealt\\policies\\control\\test', 'control'),
                ('Software/BaseALT/Policies/PolkitLocks/Flag', 'polkit'),
                ('Software/BaseALT/Policies/KDELocks/Flag', 'kde'),
                ('Software/Policies/Microsoft/W32time/'
                 'TimeProviders/NtpClient/Enabled', 'ntp')):
            self.assertEqual(catalog.resolve('/' + key), name)
        self.assertIsNone(catalog.resolve('Software/BaseALT/Policies/KDEExtra'))

    def test_unfamiliar_legacy_plugin_is_discovered_without_a_name_table(self):
        catalog = HandlerCatalog.discover(self.directory)
        self.assertEqual(catalog.resolve('Software/Probe/x'), 'unfamiliar')
        self.assertEqual(catalog.get('unfamiliar').selection_mode, 'branch')
        self.assertFalse((self.directory / '__pycache__').exists())

    def test_missing_directory_still_describes_packaged_handlers(self):
        catalog = HandlerCatalog.discover(self.directory / 'absent')
        self.assertEqual(catalog.resolve('Software/BaseALT/Policies/Control/x'),
                         'control')
        self.assertEqual(catalog.errors, ())

    def test_dynamic_and_broken_modules_have_explicit_diagnostics(self):
        (self.directory / 'dynamic.py').write_text(PLUGIN.replace(
            "'Software/Probe'", 'lookup_branch()'))
        (self.directory / 'broken.py').write_text('not valid Python !')
        catalog = HandlerCatalog.discover(self.directory)
        self.assertEqual(catalog.resolve('Software/Probe/x'), 'unfamiliar')
        self.assertEqual({error['module'] for error in catalog.errors},
                         {'dynamic', 'broken'})

    def test_untrusted_sources_are_excluded_not_executed(self):
        self.module.chmod(0o666)
        catalog = HandlerCatalog.discover(self.directory)
        self.assertIsNone(catalog.resolve('Software/Probe/x'))
        self.assertEqual(len(catalog.errors), 1)
        self.module.chmod(0o644)
        link = self.directory / 'linked.py'
        link.symlink_to(self.module)
        catalog = HandlerCatalog.discover(self.directory)
        self.assertEqual(len(catalog.errors), 1)

    def test_descriptions_bind_branches_to_entities_and_are_detached(self):
        catalog = HandlerCatalog.discover(self.directory)
        info = next(item for item in catalog.describe()
                    if item['name'] == 'unfamiliar')
        self.assertEqual(info['kind'], 'plugin')
        self.assertEqual(info['entities'], {'machine': ['UnfamiliarPlugin']})
        self.assertEqual(info['factories'],
                         {'machine': 'create_machine_applier'})
        info['branches'].clear()
        self.assertEqual(catalog.get('unfamiliar').branches, ('Software/Probe',))

    def test_name_and_route_conflicts_never_pick_the_first_handler(self):
        custom = PluginRegistration('custom', 'probe',
                                    ('Software/BaseALT/Policies/Control',))
        catalog = HandlerCatalog([custom], builtins=True)
        with self.assertRaises(ValueError):
            catalog.resolve('Software/BaseALT/Policies/Control/test')
        with self.assertRaises(ValueError):
            HandlerCatalog([custom, custom])
        with self.assertRaises(ValueError):
            HandlerCatalog([PluginRegistration('control', 'probe',
                                                ('Software/Probe',))],
                           builtins=True)
