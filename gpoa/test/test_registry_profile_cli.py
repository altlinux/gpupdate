"""Public registry-view configuration and safe CLI acceptance fixtures."""

import os
from pathlib import Path
import shutil
import tempfile
import textwrap
import unittest

from gpoa_lib.util.config import GPConfig
from gpoa_lib.test import test_storage_writer_native as native


class RegistryViewConfigTests(unittest.TestCase):
    def test_registry_view_defaults_to_profile_and_rejects_invalid_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'gpupdate.ini'
            self.assertEqual(GPConfig(str(path)).get_registry_view(), 'profile')
            path.write_text('[gpoa]\nregistry-view = profile\n')
            self.assertEqual(GPConfig(str(path)).get_registry_view(), 'profile')
            path.write_text('[gpoa]\nregistry-view = policy\n')
            self.assertEqual(GPConfig(str(path)).get_registry_view(), 'policy')
            path.write_text('[gpoa]\nregistry-view = typo\n')
            with self.assertRaises(ValueError):
                GPConfig(str(path)).get_registry_view()


BOOTSTRAP = '''
import gpoa_lib
import os
import subprocess
import sys
source_root = Path(gpoa_lib.__file__).resolve().parents[2]
cli = source_root / 'gpoa/gpoa'
env = dict(os.environ, PYTHONPATH=':'.join(str(source_root / part)
    for part in ('gpoa_lib', '', 'gpoa')), PYTHONDONTWRITEBYTECODE='1')
def run_cli(*arguments):
    return subprocess.run([sys.executable, '-B', str(cli), *arguments],
        env=env, capture_output=True, text=True, timeout=15)
'''

FIXTURE = '''
import json
settings = 'Software/BaseALT/Policies/GPUpdate'
branch = 'Software/Example/Settings'
disabled = ('LapsApplier ControlApplier PolkitApplier SystemdApplier FirefoxApplier '
    'ThunderbirdApplier ChromiumApplier YandexBrowserApplier ShortcutsApplier '
    'GSettingsApplier CIFSApplier CUPSApplier FirewallApplier FoldersApplier '
    'NTPApplier EnvvarsApplier NetworksharesApplier ScriptsApplier FilesApplier '
    'InifilesApplier KdeApplier PackagesApplier').split()
flags = dict.fromkeys(disabled, 0)
flags.update(Plugins=1, PluginsList="['Probe']")
StorageWriter('policy').write({settings: flags, branch: {'Setting': 'policy'}}).compile()
StorageWriter('local').write({branch: {'Fallback': 'local'}}).compile()
profile = Path('/etc/dconf/profile/system')
profile.write_text('system-db:policy\\nsystem-db:local\\n')
config = Path('/etc/gpupdate/gpupdate.ini')
config.write_text('[gpoa]\\nregistry-view = legacy\\n')
marker = Path('/tmp/profile-observed.json')
Path('/usr/lib/gpoa/plugins/dm_applier.py').write_text(
    'import json\\nfrom pathlib import Path\\n'
    'from gpoa_lib import FrontendPlugin, ApplierResult\\n'
    'class Probe(FrontendPlugin):\\n'
    '    def run(self):\\n'
    '        Path("/tmp/profile-observed.json").write_text(json.dumps(self.dict_dconf_db))\\n'
    '        return ApplierResult.applied("Probe")\\n'
    'def create_machine_applier(data, username=None, fs_file_cache=None):\\n'
    '    return Probe(data, username, fs_file_cache)\\n')
'''

LOCAL_POLICY = '''
from xml.etree import ElementTree as ET
directory = Path('/tmp/private-local-policy/Machine')
directory.mkdir(parents=True)
entries = [(settings, name, 4 if type(value) is int else 1, value)
    for name, value in flags.items()]
entries.append((branch, 'Setting', 1, 'updated'))
root = ET.Element('PolFile', num_entries=str(len(entries)), signature='PReg', version='1')
for section, name, kind, value in entries:
    entry = ET.SubElement(root, 'Entry', type=str(kind))
    ET.SubElement(entry, 'Key').text = section.replace('/', chr(92))
    ET.SubElement(entry, 'ValueName').text = name
    ET.SubElement(entry, 'Value').text = str(value)
ET.ElementTree(root).write(directory / 'Registry.pol.xml', encoding='utf-8')
config.write_text('[gpoa]\\nregistry-view = legacy\\n'
    'local-policy = /tmp/private-local-policy\\n')
'''

COMPILER = '''
compiler_directory = Path('/tmp/private-compiler')
compiler_directory.mkdir()
compiler = compiler_directory / 'dconf'
compiler.write_text('#!' + sys.executable + '\\n'
    'import os, subprocess, sys\\nfrom pathlib import Path\\n'
    'counter = Path("/tmp/compile-count")\\n'
    'if sys.argv[1] == "compile" and sys.argv[2] == "/etc/dconf/db/policy":\\n'
    '    if counter.exists():\\n'
    '        if os.environ.get("GPOA_TEST_FAIL_FINAL") == "1":\\n'
    '            sys.exit(7)\\n'
    '        source = Path("/etc/dconf/db/local.d/local.ini")\\n'
    '        source.write_text(source.read_text().replace("local", "changed"))\\n'
    '        subprocess.run(["/usr/bin/dconf", "compile", "/etc/dconf/db/local", '
    '"/etc/dconf/db/local.d"], check=True)\\n'
    '    counter.write_text("compiled")\\n'
    'os.execv("/usr/bin/dconf", ["dconf", *sys.argv[1:]])\\n')
compiler.chmod(0o700)
env['PATH'] = str(compiler_directory) + os.pathsep + env.get('PATH', '')
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required for native CLI tests')
class RegistryProfileCliTests(unittest.TestCase):
    def run_program(self, program, *, runtime_profiles=False):
        native.StorageWriterNativeTests.run_program(self,
            'from pathlib import Path\n' + BOOTSTRAP + textwrap.dedent(program),
            runtime_profiles=runtime_profiles)

    def test_help_exposes_all_registry_view_modes(self):
        self.run_program('''
            done = run_cli('--help')
            assert done.returncode == 0, done.stderr
            assert '--registry-view' in done.stdout, done.stdout
            assert '{legacy,profile,policy}' in done.stdout, done.stdout
        ''')

    def test_profile_saves_preserve_user_profiles_without_generating_fallbacks(self):
        self.run_program(FIXTURE + '''
sys.path[:0] = [str(source_root), str(source_root / 'gpoa')]
from backend import save_dconf, save_dconf_without_previous
from gpoa_lib.storage.dconf_registry import Dconf_registry
Dconf_registry.global_registry_dict = {branch: {'Setting': 'updated'}}
user_profile = Path('/run/dconf/user/1007')
user_profile.parent.mkdir(parents=True)
content = b'system-db:local\\nsystem-db:policy1007\\nsystem-db:local\\n'
for save in (save_dconf, save_dconf_without_previous):
    user_profile.write_bytes(content)
    save('fixture-user', False, uid=1007, strict=True, update_profile=False)
    assert user_profile.read_bytes() == content
    user_profile.unlink()
    save('fixture-user', False, uid=1007, strict=True, update_profile=False)
    assert not user_profile.exists(), 'a missing profile was silently generated'
save_dconf('fixture-user', False, uid=1007)
assert user_profile.exists(), 'legacy profile generation changed'
''', runtime_profiles=True)

    @unittest.skipUnless(os.geteuid() == 0, 'Machine CLI execution requires root')
    def test_cached_cli_profile_mode_and_legacy_override_do_not_rewrite_policy(self):
        self.run_program(FIXTURE + '''
before = Path('/etc/dconf/db/policy').read_bytes()
done = run_cli('--noupdate', '--registry-view=profile')
assert done.returncode == 0, done.stderr
received = json.loads(marker.read_text())
assert received[branch] == {'Setting': 'policy', 'Fallback': 'local'}, received
assert Path('/etc/dconf/db/policy').read_bytes() == before
marker.unlink()
done = run_cli('--noupdate', '--registry-view=legacy')
assert done.returncode == 0, done.stderr
assert json.loads(marker.read_text())[branch] == {'Setting': 'policy'}
''')

    @unittest.skipUnless(os.geteuid() == 0, 'Machine CLI execution requires root')
    def test_normal_update_reads_the_profile_after_compiling_the_new_policy(self):
        self.run_program(FIXTURE + LOCAL_POLICY + '''
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode == 0, done.stdout + done.stderr
received = json.loads(marker.read_text())
assert received[branch] == {'Setting': 'updated', 'Fallback': 'local'}, received
managed = StorageAdapter.from_dconf_path('/etc/dconf/db/policy').get_dict()
assert managed[branch] == {'Setting': 'updated'}, managed
''')

    @unittest.skipUnless(os.geteuid() == 0, 'Machine CLI execution requires root')
    def test_failed_compilation_never_applies_stale_profile_inputs(self):
        self.run_program(FIXTURE + LOCAL_POLICY + '''
before = Path('/etc/dconf/db/policy').read_bytes()
Path('/etc/dconf/db/policy.d/invalid').write_text('[invalid]\\nvalue=NOT_A_GVARIANT\\n')
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode != 0, done.stdout + done.stderr
assert not marker.exists(), 'a plugin ran after failed compilation'
assert Path('/etc/dconf/db/policy').read_bytes() == before
''')

    @unittest.skipUnless(os.geteuid() == 0, 'Machine CLI execution requires root')
    def test_final_save_does_not_recapture_the_profile_for_plugins(self):
        self.run_program(FIXTURE + LOCAL_POLICY + COMPILER + '''
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode == 0, done.stdout + done.stderr
assert json.loads(marker.read_text())[branch] == {'Setting': 'updated', 'Fallback': 'local'}
actual = StorageAdapter.from_dconf_path('/etc/dconf/db/local').get_dict()
assert actual[branch] == {'Fallback': 'changed'}, actual
''')

    @unittest.skipUnless(os.geteuid() == 0, 'Machine CLI execution requires root')
    def test_failed_final_compilation_stops_plugin_execution(self):
        self.run_program(FIXTURE + LOCAL_POLICY + COMPILER + '''
env['GPOA_TEST_FAIL_FINAL'] = '1'
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode != 0, done.stdout + done.stderr
assert not marker.exists(), 'a plugin ran after failed final compilation'
''')

    @unittest.skipUnless(os.geteuid() == 0, 'Machine CLI execution requires root')
    def test_configuration_enables_profile_mode_and_cli_legacy_overrides_it(self):
        self.run_program(FIXTURE + '''
config.write_text('[gpoa]\\nregistry-view = profile\\n')
done = run_cli('--noupdate')
assert done.returncode == 0, done.stdout + done.stderr
assert json.loads(marker.read_text())[branch] == {'Setting': 'policy', 'Fallback': 'local'}
marker.unlink()
profile.unlink()
done = run_cli('--noupdate', '--registry-view=legacy')
assert done.returncode == 0, done.stdout + done.stderr
assert json.loads(marker.read_text())[branch] == {'Setting': 'policy'}
''')

    @unittest.skipUnless(os.geteuid() == 0, 'Machine CLI execution requires root')
    def test_invalid_mode_configuration_fails_before_plugins_run(self):
        self.run_program(FIXTURE + '''
config.write_text('[gpoa]\\nregistry-view = typo\\n')
done = run_cli('--noupdate')
assert done.returncode != 0, done.stdout + done.stderr
assert 'registry-view must be legacy, profile or policy' in done.stderr
assert not marker.exists(), 'a plugin ran with invalid mode configuration'
''')

    @unittest.skipUnless(os.geteuid() == 0, 'Machine CLI execution requires root')
    def test_missing_invalid_and_corrupt_profile_sources_do_not_fall_back(self):
        self.run_program(FIXTURE + '''
for content in (None, '', 'not-a-profile\\n'):
    if content is None:
        profile.unlink()
    else:
        profile.write_text(content)
    done = run_cli('--noupdate', '--registry-view=profile')
    assert done.returncode != 0, done.stdout + done.stderr
    assert not marker.exists(), 'a plugin ran with an invalid profile'
profile.write_text('system-db:policy\\nsystem-db:local\\n')
Path('/etc/dconf/db/local').write_bytes(b'not a GVDB database')
done = run_cli('--noupdate', '--registry-view=profile')
assert done.returncode != 0, done.stdout + done.stderr
assert not marker.exists(), 'a plugin ran with a corrupt system layer'
''')
