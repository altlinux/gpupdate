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

"""Administrative secure-path rules, exercised through their public policy API."""

import unittest
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from gpoa_lib.util.secure_paths_config import SecurePathPolicy, load_secure_path_policy
from gpoa_lib.util.secure_paths import get_secure_settings, get_secure_ownership


class SecurePathsConfigurationTests(unittest.TestCase):
    def test_service_file_accepts_the_ini_appliers_quoted_format(self):
        policy = SecurePathPolicy.from_text('''
["file:/etc/myservice/credentials"]
profile = "private"
owner = root
group = root
''')
        self.assertEqual(policy.resolve('/etc/myservice/credentials'),
                         (0o600, (0, 0)))
        self.assertIsNone(policy.resolve('/etc/myservice/credentials.old'))

    def test_profiles_protect_directory_descendants_without_matching_siblings(self):
        profiles = (
            ('private', 0o600, 0o700),
            ('group-readable', 0o640, 0o750),
            ('private-readonly', 0o400, 0o700),
            ('group-readonly', 0o440, 0o750),
            ('private-traverse', 0o600, 0o710),
            ('group-readable-traverse', 0o640, 0o710),
            ('private-readonly-traverse', 0o400, 0o710),
            ('group-readonly-traverse', 0o440, 0o710),
            ('private-public-dir', 0o600, 0o755),
            ('group-readable-public-dir', 0o640, 0o755),
            ('private-readonly-public-dir', 0o400, 0o755),
            ('group-readonly-public-dir', 0o440, 0o755),
            ('public-readable', 0o644, 0o755),
            ('public-readonly', 0o444, 0o755),
        )
        for profile, file_mode, dir_mode in profiles:
            with self.subTest(profile=profile):
                policy = SecurePathPolicy.from_text(f'''
[directory:/etc/myservice/private]
profile = {profile}
owner = root
group = root
''')
                self.assertEqual(policy.resolve('/etc/myservice/private/deep/token'),
                                 (file_mode, (0, 0)))
                self.assertEqual(policy.resolve('/etc/myservice/private', directory=True),
                                 (dir_mode, (0, 0)))
                self.assertEqual(policy.resolve('/etc/myservice/private/deep', directory=True),
                                 (dir_mode, (0, 0)))
                self.assertIsNone(policy.resolve('/etc/myservice/private-backup/token'))

    def test_invalid_or_ambiguous_rules_are_rejected_before_application(self):
        invalid = (
            '[file:/etc/myapp/../token]\nprofile=private\nowner=root\ngroup=root',
            '[file:/etc-backup/token]\nprofile=private\nowner=root\ngroup=root',
            '[directory:/etc]\nprofile=private\nowner=root\ngroup=root',
            '[directory:~/]\nprofile=private',
            '[file:~other/token]\nprofile=private',
            '[file:/etc/myapp/*.key]\nprofile=private\nowner=root\ngroup=root',
            '[file:/etc/myapp/token]\nprofile=invalid\nowner=root\ngroup=root',
            '[file:/etc/myapp/token]\nprofile=private\nowner=root',
            '[file:/etc/myapp/token]\nprofile=private\nowner=root\ngroup=root\nmode=777',
            '[file:~/.myapp/token]\nprofile=private\nowner=root',
            '[file:~/.myapp/token]\nprofile=group-readable',
            '[directory:~/.myapp]\nprofile=private-traverse',
            '[file:/etc/gpupdate/secure-paths.conf]\nprofile=private\nowner=root\ngroup=root',
            '[file:/etc/gpupdate/.secure-paths.conf.lock]\nprofile=private\nowner=root\ngroup=root',
            '[directory:/etc/gpupdate]\nprofile=private\nowner=root\ngroup=root',
            '[directory:/etc/ssh]\nprofile=private\nowner=nobody\ngroup=root',
            '[file:/etc/sudoers]\nprofile=public-readable\nowner=root\ngroup=root',
            '[file:/etc/myapp/token]\nprofile=private\nowner=root\ngroup=root\n'
            '[file://etc//myapp/token]\nprofile=private\nowner=root\ngroup=root',
            '[file:/etc/myapp/token]\nprofile=private\nowner=root\ngroup=root\n'
            '[directory:/etc/myapp/token]\nprofile=private\nowner=root\ngroup=root',
            '[file:/etc/myapp/token]\nprofile=private, group-readable\nowner=root\ngroup=root',
            'profile=private',
        )
        for text in invalid:
            with self.subTest(text=text), self.assertRaises(ValueError):
                SecurePathPolicy.from_text(text)

    def test_domain_home_uses_nss_numeric_ids_without_reverse_group_lookup(self):
        policy = SecurePathPolicy.from_text('''
[file:~/.myapp/token]
profile = private
''')
        account = SimpleNamespace(pw_uid=123456, pw_gid=654321,
                                  pw_dir='/home/EXAMPLE/ivan')
        with patch('pwd.getpwnam', return_value=account), \
                patch('grp.getgrgid', side_effect=KeyError('no reverse mapping')):
            self.assertEqual(policy.resolve('/home/EXAMPLE/ivan/.myapp/token',
                                            'ivan@example.org'),
                             (0o600, (123456, 654321)))
        self.assertIsNone(policy.resolve('/root/.myapp/token'))

    def test_loader_rejects_writable_sources_links_and_shared_inodes(self):
        # Model root-owned installation metadata at the filesystem boundary;
        # all actual opens, symlink checks and link counts use private files.
        real_fstat = os.fstat

        def installation_stat(fd):
            info = real_fstat(fd)
            fields = list(info)
            fields[4] = 0
            if stat.S_ISDIR(info.st_mode):
                fields[0] &= ~0o022
            return os.stat_result(fields)

        with tempfile.TemporaryDirectory() as directory, \
                patch('os.fstat', side_effect=installation_stat):
            source = Path(directory) / 'secure-paths.conf'
            source.write_text('[file:/etc/myapp/token]\nprofile=private\nowner=root\ngroup=root\n')
            source.chmod(0o644)
            policy = load_secure_path_policy(source)
            self.assertEqual(policy.resolve('/etc/myapp/token'), (0o600, (0, 0)))
            source.chmod(0o664)
            with self.assertRaises((ValueError, OSError)):
                load_secure_path_policy(source)
            source.chmod(0o644)
            link = Path(directory) / 'link'
            link.symlink_to(source)
            with self.assertRaises((ValueError, OSError)):
                load_secure_path_policy(link)
            os.link(source, Path(directory) / 'shared')
            with self.assertRaises((ValueError, OSError)):
                load_secure_path_policy(source)

    def test_relative_rule_paths_are_not_made_absolute(self):
        with self.assertRaises(ValueError):
            SecurePathPolicy.from_text('[file:etc/myapp/token]\nprofile=private\nowner=root\ngroup=root')

    def test_absence_uses_builtins_even_when_the_unused_parent_is_not_trusted(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(load_secure_path_policy(Path(directory) / 'absent.conf').rules, ())

    def test_loader_does_not_treat_relative_or_traversing_sources_as_absent(self):
        for path in ('relative/absent.conf', '/etc/../nonexistent-secure-source.conf'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                load_secure_path_policy(path)

    def test_existing_lookup_api_combines_rules_without_modifying_builtins(self):
        policy = SecurePathPolicy.from_text('''
[file:/etc/myapp/token]
profile=private-readonly
owner=root
group=root
''')
        self.assertEqual(get_secure_settings('/etc/myapp/token', policy=policy),
                         (0o400, (0, 0)))
        self.assertEqual(get_secure_settings('/etc/sudoers', policy=policy),
                         (0o440, ('root', 'root')))
        self.assertIsNone(get_secure_settings('/etc/myapp/token'))

    def test_builtin_home_rules_also_keep_a_numeric_domain_primary_group(self):
        account = SimpleNamespace(pw_uid=123456, pw_gid=654321,
                                  pw_dir='/home/EXAMPLE/ivan')
        with patch('pwd.getpwnam', return_value=account), \
                patch('grp.getgrgid', side_effect=KeyError('no reverse mapping')):
            self.assertEqual(get_secure_ownership('~/.ssh/id_rsa', 'ivan@example.org'),
                             ('ivan@example.org', 654321))

    def test_missing_domain_account_does_not_invent_a_home_or_group(self):
        with patch('pwd.getpwnam', side_effect=KeyError('offline and uncached')):
            with self.assertRaises((KeyError, ValueError)):
                get_secure_ownership('~/.ssh/id_rsa', 'missing@example.org')

    def test_home_templates_cannot_expand_to_a_redundantly_spelled_filesystem_root(self):
        for home in ('/', '//', '///', 'relative/home', '/home/../root'):
            account = SimpleNamespace(pw_uid=12345, pw_gid=54321, pw_dir=home)
            policy = SecurePathPolicy.from_text('[file:~/.myapp/token]\nprofile=private')
            with self.subTest(home=home), patch('pwd.getpwnam', return_value=account):
                with self.assertRaises(ValueError):
                    policy.resolve('/.myapp/token', 'fixture@example.test')


if __name__ == '__main__':
    unittest.main()
