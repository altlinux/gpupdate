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

"""UID stack generation extends the existing template and keeps repetitions."""

import shutil
import textwrap
import unittest

from gpoa_lib.test import test_storage_writer_native as native


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class OriginalProfilesTests(unittest.TestCase):
    def run_program(self, program):
        native.StorageWriterNativeTests.run_program(self, '''
import os
from pathlib import Path
import stat
from unittest.mock import patch
from gpoa_lib.storage.dconf_registry import Dconf_registry
''' + textwrap.dedent(program), runtime_profiles=True)

    def test_sticky_directory_allows_regular_profiles_only(self):
        self.run_program('''
            from gpoa_lib.storage.registry_profile import publish_user_profile
            target = Path('/run/dconf/user/1001')
            target.parent.mkdir(parents=True)
            target.parent.chmod(0o1777)
            publish_user_profile(1001, 'system-db:policy1001\\n')
            assert target.read_text() == 'system-db:policy1001\\n'
            target.unlink()
            os.mkfifo(target)
            try:
                publish_user_profile(1001, 'replacement')
            except PermissionError:
                pass
            else:
                raise AssertionError('non-regular profile was accepted')
            assert stat.S_ISFIFO(target.lstat().st_mode)
            target.parent.chmod(0o0777)
            try:
                publish_user_profile(1002, 'replacement')
            except PermissionError:
                pass
            else:
                raise AssertionError('unprotected profile directory was accepted')
        ''')

    def test_fallback_contains_default_uid_on_both_sides_of_default(self):
        self.run_program('''
            with patch.object(Dconf_registry, '_Dconf_registry__template_file', '/tmp/missing-template'):
                Dconf_registry.apply_template(1001)
            content = Path('/run/dconf/user/1001').read_text()
            expected = ('user-db:user\\nsystem-db:distr\\nsystem-db:policy\\n'
                'system-db:policy1001\\nsystem-db:local\\nsystem-db:default1001\\n'
                'system-db:default\\nsystem-db:default1001\\nsystem-db:local\\n'
                'system-db:policy1001\\nsystem-db:policy\\nsystem-db:distr\\n')
            assert content == expected, content
            assert 'dirty_gpoa' not in content
        ''')

    def test_external_template_keeps_company_layers_order_and_duplicates(self):
        self.run_program('''
            template = Path('/tmp/template')
            template.write_text('user-db:user\\nsystem-db:company\\nsystem-db:default\\n'
                'system-db:company\\nsystem-db:policy{{uid}}\\n')
            with patch.object(Dconf_registry, '_Dconf_registry__template_file', str(template)):
                Dconf_registry.apply_template(1001)
            actual = Path('/run/dconf/user/1001').read_text()
            assert actual == ('user-db:user\\nsystem-db:company\\nsystem-db:default1001\\n'
                'system-db:default\\nsystem-db:default1001\\nsystem-db:company\\nsystem-db:policy1001\\n')
        ''')

    def test_custom_runtime_profile_is_not_silently_replaced(self):
        self.run_program('''
            profile = Path('/run/dconf/user/1001')
            profile.parent.mkdir(parents=True)
            original = 'system-db:company\\nsystem-db:policy1001\\n'
            profile.write_text(original)
            with patch.object(Dconf_registry, '_Dconf_registry__template_file', '/tmp/missing-template'):
                try:
                    Dconf_registry.apply_template(1001, preserve_existing=True)
                except ValueError:
                    pass
                else:
                    raise AssertionError('custom profile was replaced')
            assert profile.read_text() == original
        ''')

    def test_dirty_layer_is_rejected_even_if_requested_by_external_template(self):
        self.run_program('''
            template = Path('/tmp/template')
            template.write_text('system-db:dirty_gpoa{{uid}}\\nsystem-db:default\\n')
            with patch.object(Dconf_registry, '_Dconf_registry__template_file', str(template)):
                try:
                    Dconf_registry.apply_template(1001)
                except ValueError:
                    pass
                else:
                    raise AssertionError('dirty entered a profile')
            assert not Path('/run/dconf/user/1001').exists()
        ''')
