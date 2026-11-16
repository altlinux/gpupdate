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
from pathlib import Path
from unittest.mock import patch
from gpoa_lib.storage.dconf_registry import Dconf_registry
''' + textwrap.dedent(program))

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
