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

"""Keep the configuration manuals' profiles and INI examples usable offline."""

from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from gpoa_lib.util.config import GPConfig
from gpoa_lib.util.secure_paths_config import PROFILES, SecurePathPolicy
from gpt.files import read_files


ROOT = Path(__file__).resolve().parents[2]
INI_OPTIONS = {
    'gpoa': {'backend', 'local-policy', 'registry-view'},
    'samba': {'dc', 'dc-list', 'dc-fallback'},
}


def ini_examples(path):
    """Extract literal INI examples, not shell commands or profile tables."""
    blocks = re.findall(r'^\.nf\n(.*?)^\.fi$', path.read_text(), re.M | re.S)
    return [block.replace(r'\-', '-').replace(r'\e', '\\')
            for block in blocks if block.startswith('[')]


class ConfigurationManpageTests(unittest.TestCase):
    def test_cron_guide_xml_uses_explicit_files_execution_intent(self):
        guide = (ROOT / 'doc/secure-paths.md').read_text()
        examples = re.findall(r'^```xml\n(.*?)^```$', guide, re.M | re.S)
        expected = [('/etc/cron.monthly/company-maintenance', 'R', '1'),
                    ('/etc/cron.d/company-job', 'R', '0'),
                    ('/etc/cron.monthly/company-maintenance', 'U', '0')]
        self.assertEqual(len(examples), len(expected))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'Files.xml'
            for xml, (target, action, execution) in zip(examples, expected):
                with self.subTest(target=target, execution=execution):
                    path.write_text(xml)
                    entry, = read_files(path)
                    self.assertEqual(entry.targetPath, target)
                    self.assertEqual(entry.action, action)
                    self.assertEqual(entry.executable, execution)

    def test_both_profile_tables_match_every_runtime_profile(self):
        for name in ('gpoa.1', 'secure-paths.conf.5'):
            with self.subTest(manpage=name):
                rows = re.findall(r'^([a-z][a-z-]+)\s+(0[0-7]{3})\s+(0[0-7]{3})$',
                                  (ROOT / 'doc' / name).read_text(), re.M)
                self.assertEqual(len(rows), len(PROFILES))
                self.assertEqual({name: (int(file_mode, 8), int(dir_mode, 8))
                                  for name, file_mode, dir_mode in rows}, dict(PROFILES))

    def test_secure_path_examples_parse_without_resolving_accounts(self):
        expected = {'gpoa.1': 1, 'secure-paths.conf.5': 2}
        for name, count in expected.items():
            examples = [block for block in ini_examples(ROOT / 'doc' / name)
                        if block.startswith(('[file:', '[directory:'))]
            self.assertEqual(len(examples), count, name)
            for number, text in enumerate(examples):
                with self.subTest(manpage=name, example=number), \
                        patch('pwd.getpwnam', side_effect=AssertionError('NSS lookup')), \
                        patch('grp.getgrnam', side_effect=AssertionError('NSS lookup')):
                    policy = SecurePathPolicy.from_text(text)
                    self.assertEqual(len(policy.rules), 2)
                    self.assertTrue(all(rule.profile in PROFILES for rule in policy.rules))

    def test_gpupdate_ini_examples_use_supported_settings_and_values(self):
        expected = {'gpoa.1': 3, 'gpupdate.ini.5': 4}
        documented = set()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'gpupdate.ini'
            for name, count in expected.items():
                examples = [block for block in ini_examples(ROOT / 'doc' / name)
                            if block.startswith(('[gpoa]', '[samba]'))]
                self.assertEqual(len(examples), count, name)
                for number, text in enumerate(examples):
                    with self.subTest(manpage=name, example=number), \
                            patch('gpoa_lib.util.config.get_default_policy_name',
                                  return_value='workstation'):
                        path.write_text(text)
                        config = GPConfig(str(path))
                        for section in config.full_config.sections():
                            self.assertIn(section, INI_OPTIONS)
                            options = set(config.full_config[section])
                            self.assertLessEqual(options, INI_OPTIONS[section])
                            documented.update((section, key) for key in options)
                        self.assertIn(config.get_backend(), ('local', 'samba', 'freeipa'))
                        self.assertTrue(config.get_local_policy_template())
                        self.assertIn(config.get_registry_view(), ('profile', 'policy', 'legacy'))
                        controllers = config.get_dc_list()
                        fallback = config.get_dc_fallback()
                        self.assertIn(fallback, ('auto', 'none'))
                        if fallback == 'none':
                            self.assertTrue(controllers or config.get_dc())
        self.assertEqual(documented, {(section, key) for section, keys in INI_OPTIONS.items()
                                      for key in keys})

    def test_gpoa_overview_lists_all_ini_options_and_reference_pages(self):
        overview = (ROOT / 'doc/gpoa.1').read_text()
        reference = (ROOT / 'doc/gpupdate.ini.5').read_text()
        for section, keys in INI_OPTIONS.items():
            self.assertIn('.SH "[' + section + '] SETTINGS"', reference)
            for key in keys:
                with self.subTest(section=section, key=key):
                    self.assertIn('.B [' + section + '] ' + key + '\n', overview)
                    self.assertIn('.B ' + key + '\n', reference)
        for name in ('secure-paths.conf', 'gpupdate.ini'):
            self.assertIn('.BR ' + name + ' (5)', overview)
            page = (ROOT / 'doc' / (name + '.5')).read_text()
            self.assertIn('.TH ' + name.upper() + ' 5 ', page)
            self.assertIn('.BR gpoa (1)', page)

    def test_shipped_examples_link_to_manuals_without_changing_active_settings(self):
        secure = (ROOT / 'dist/secure-paths.conf').read_text()
        self.assertIn('man 5 secure-paths.conf', secure)
        self.assertEqual(SecurePathPolicy.from_text(secure).rules, ())
        path = ROOT / 'dist/gpupdate.ini'
        self.assertIn('man 5 gpupdate.ini', path.read_text())
        config = GPConfig(str(path))
        self.assertEqual(config.get_backend(), 'local')
        self.assertEqual(config.get_local_policy_template(), 'default')
        self.assertEqual(config.get_registry_view(), 'profile')
        self.assertEqual(config.get_dc_list(), ())
        self.assertEqual(config.get_dc_fallback(), 'auto')
