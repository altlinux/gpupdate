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
CLI_IN_NAMESPACE = """
import os, runpy, sys
from pathlib import Path
from unittest.mock import patch
stat = Path.stat
def fixture_stat(path, **options):
    info = stat(path, **options)
    # These inherited directories are read-only in the fixture. The outer
    # user's namespace does not map their real owner to its root.
    if (str(path) in ('/', '/etc', '/etc/dconf') and info.st_uid == 65534
            and os.statvfs(path).f_flag & os.ST_RDONLY):
        fields = list(info)
        fields[4] = 0
        return os.stat_result(fields)
    return info
sys.argv.pop(0)
with patch.object(Path, 'stat', fixture_stat):
    runpy.run_path(sys.argv[0], run_name='__main__')
"""
def run_cli(*arguments):
    wrapper = ['-c', CLI_IN_NAMESPACE] if os.geteuid() == 0 and Path('/').stat().st_uid == 65534 else []
    return subprocess.run([sys.executable, '-B', *wrapper, str(cli), *arguments],
        env=env, capture_output=True, text=True, timeout=15)
'''

FIXTURE = '''
import json
from gpoa_lib.storage.managed_scope import with_assignment_manifest
settings = 'Software/BaseALT/Policies/GPUpdate'
branch = 'Software/Example/Settings'
disabled = ('LapsApplier ControlApplier PolkitApplier SystemdApplier FirefoxApplier '
    'ThunderbirdApplier ChromiumApplier YandexBrowserApplier ShortcutsApplier '
    'GSettingsApplier CIFSApplier CUPSApplier FirewallApplier FoldersApplier '
    'NTPApplier EnvvarsApplier NetworksharesApplier ScriptsApplier FilesApplier '
    'InifilesApplier KdeApplier PackagesApplier').split()
flags = dict.fromkeys(disabled, 0)
flags.update(Plugins=1, PluginsList="['Probe']")
StorageWriter('policy').write(with_assignment_manifest({settings: flags, branch: {'Setting': 'policy'}})).compile()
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
import os, subprocess, sys
from pathlib import Path
real = '/tmp/gpoa-real-dconf'
counter = Path('/tmp/compile-count')
if sys.argv[1] == 'compile' and Path(sys.argv[2]).parent.name.startswith('.gpupdate-compile-'):
    if counter.exists():
        if os.environ.get('GPOA_TEST_FAIL_FINAL') == '1':
            sys.exit(7)
        source = Path('/etc/dconf/db/local.d/local.ini')
        source.write_text(source.read_text().replace("local", "changed"))
        subprocess.run([real, 'compile', '/etc/dconf/db/local', '/etc/dconf/db/local.d'], check=True)
    counter.write_text('compiled')
os.execv(real, ['dconf', *sys.argv[1:]])
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required for native CLI tests')
class RegistryProfileCliTests(unittest.TestCase):
    def run_program(self, program, *, runtime_profiles=False, wrap_compiler=False, as_root=False):
        with tempfile.TemporaryDirectory() as temporary:
            binds = ()
            if wrap_compiler:
                compiler = Path(temporary) / 'dconf'
                compiler.write_text('#!/usr/bin/python3\n' + COMPILER)
                compiler.chmod(0o755)
                binds = ('--ro-bind', '/usr/bin/dconf', '/tmp/gpoa-real-dconf',
                         '--ro-bind', str(compiler), '/usr/bin/dconf')
            native.StorageWriterNativeTests.run_program(self,
                'from pathlib import Path\n' + BOOTSTRAP + textwrap.dedent(program),
                runtime_profiles=runtime_profiles, binds=binds, as_root=as_root, private_state=True)

    def run_machine_program(self, program, *, wrap_compiler=False):
        self.run_program(program, runtime_profiles=True, wrap_compiler=wrap_compiler, as_root=True)

    def test_uninstalled_machine_gsettings_do_not_fail_refresh_or_publish_empty_files(self):
        with tempfile.TemporaryDirectory() as schemas:
            native.StorageWriterNativeTests.run_program(self,
                'from pathlib import Path\n' + BOOTSTRAP + FIXTURE + LOCAL_POLICY + '''
from gpoa_lib.storage.original_state import read_database, OriginalStateStore, CAPTURE_PENDING, CAPTURE_PENDING_KEY
config.write_text('[gpoa]\\nlocal-policy = /tmp/private-local-policy\\n')
tree = ET.parse(directory / 'Registry.pol.xml')
for entry in tree.getroot():
    if entry.findtext('ValueName') == 'GSettingsApplier':
        entry.find('Value').text = '1'
name = 'org.example.Uninstalled.text'
for branch, value in [('gsettings', 'unused'), ('GSettingsLocks', 'invalid')]:
    entry = ET.SubElement(tree.getroot(), 'Entry', type='1')
    ET.SubElement(entry, 'Key').text = ('Software/BaseALT/Policies/' + branch).replace('/', chr(92))
    ET.SubElement(entry, 'ValueName').text = name
    ET.SubElement(entry, 'Value').text = value
tree.getroot().set('num_entries', str(len(tree.getroot())))
tree.write(directory / 'Registry.pol.xml', encoding='utf-8')
for _ in range(2):
    done = run_cli('--nodomain')
    assert done.returncode == 0, done.stdout + done.stderr
    assert marker.exists(), 'Independent plugin did not run'
    pending = read_database('/etc/dconf/db/policy')[CAPTURE_PENDING + '/' + CAPTURE_PENDING_KEY].unpack()
    assert ('Software/BaseALT/Policies/gsettings/' + name).casefold() in pending, pending
    assert not Path('/usr/share/glib-2.0/schemas/zzz_policy.gschema.override').exists()
    assert not Path('/etc/dconf/db/policy.d/locks/policy').exists()
''', binds=('--ro-bind', schemas, '/usr/share/glib-2.0/schemas'),
                as_root=True, runtime_profiles=True, private_state=True)

    def test_gsettings_captures_from_an_empty_binary_and_restores_after_removal(self):
        with tempfile.TemporaryDirectory() as schemas:
            native.StorageWriterNativeTests.run_program(self,
                'from pathlib import Path\n' + BOOTSTRAP + FIXTURE + LOCAL_POLICY + '''
from gi.repository import Gio
from gpoa_lib.storage.original_state import read_database, OriginalStateStore, CAPTURE_PENDING, CAPTURE_PENDING_KEY
schemas = Path('/usr/share/glib-2.0/schemas')
(schemas / 'fixture.gschema.xml').write_text(
    '<schemalist><schema id="org.example.Test" path="/fixture/">'
    '<key name="text" type="s"><default>"original"</default></key></schema></schemalist>')
subprocess.run(['/usr/bin/glib-compile-schemas', '--strict', str(schemas)], check=True)
original_sources = Path('/etc/dconf/db/default.d'); original_sources.mkdir()
subprocess.run(['/usr/bin/dconf', 'compile', '/etc/dconf/db/default', str(original_sources)], check=True)
assert read_database('/etc/dconf/db/default') == {}
assert not list(original_sources.iterdir())
config.write_text('[gpoa]\\nlocal-policy = /tmp/private-local-policy\\n')
tree = ET.parse(directory / 'Registry.pol.xml')
for entry in tree.getroot():
    if entry.findtext('ValueName') == 'GSettingsApplier':
        entry.find('Value').text = '1'
name = 'org.example.Test.text'
branch = 'Software/BaseALT/Policies/gsettings'
for section, value, kind in ((branch, 'managed', 1), ('Software/BaseALT/Policies/GSettingsLocks', 1, 4)):
    entry = ET.SubElement(tree.getroot(), 'Entry', type=str(kind))
    ET.SubElement(entry, 'Key').text = section.replace('/', chr(92))
    ET.SubElement(entry, 'ValueName').text = name
    ET.SubElement(entry, 'Value').text = str(value)
tree.getroot().set('num_entries', str(len(tree.getroot())))
tree.write(directory / 'Registry.pol.xml', encoding='utf-8')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
assert marker.exists(), 'Independent plugin did not run'
originals = read_database('/etc/dconf/db/default')
assert originals == {}, originals
record = OriginalStateStore().records()['gsettings:org.example.test:text']
assert OriginalStateStore.value(record).unpack() == (False, '', '', False)
policy = read_database('/etc/dconf/db/policy')
assert CAPTURE_PENDING + '/' + CAPTURE_PENDING_KEY not in policy
source = Gio.SettingsSchemaSource.new_from_directory(str(schemas), None, False)
assert source.lookup('org.example.Test', False).get_key('text').get_default_value().unpack() == 'managed'
assert '/fixture/text' in Path('/etc/dconf/db/policy.d/locks/policy').read_text().splitlines()
for entry in list(tree.getroot()):
    if entry.findtext('ValueName') == name:
        tree.getroot().remove(entry)
tree.getroot().set('num_entries', str(len(tree.getroot())))
tree.write(directory / 'Registry.pol.xml', encoding='utf-8')
done = run_cli('--nodomain')
assert done.returncode == 0, done.stdout + done.stderr
source = Gio.SettingsSchemaSource.new_from_directory(str(schemas), None, False)
assert source.lookup('org.example.Test', False).get_key('text').get_default_value().unpack() == 'original'
assert '/fixture/text' not in Path('/etc/dconf/db/policy.d/locks/policy').read_text().splitlines()
assert read_database('/etc/dconf/db/default') == {}
assert OriginalStateStore().records() == {}
''', binds=('--bind', schemas, '/usr/share/glib-2.0/schemas'),
                as_root=True, runtime_profiles=True, private_state=True)

    def test_help_exposes_all_registry_view_modes(self):
        self.run_program('''
            done = run_cli('--help')
            assert done.returncode == 0, done.stderr
            assert '--registry-view' in done.stdout, done.stdout
            assert '{legacy,profile,policy}' in done.stdout, done.stdout
        ''')

    def test_cached_native_values_do_not_look_like_a_replaced_publication(self):
        self.run_machine_program(FIXTURE + '''
Path('/etc/dconf/db/policy.d/native').write_text(
    '[Unrelated/Native]\\nFlag=true\\nNumbers=[1, 2]\\nEmpty=@as []\\n')
StorageWriter('policy').compile()
before = Path('/etc/dconf/db/policy').read_bytes()
for mode in ('profile', 'policy'):
    done = run_cli('--noupdate', '--registry-view=' + mode)
    assert done.returncode == 0, done.stdout + done.stderr
    assert marker.exists(), 'Independent plugin did not run'
    assert Path('/etc/dconf/db/policy').read_bytes() == before
''')

    def test_configured_local_nodomain_refresh_publishes_complete_windows_ca_transport(self):
        self.run_machine_program(FIXTURE + LOCAL_POLICY + '''
from gpoa_lib.storage.windows_ca_policy import WINDOWS_CA_TRANSPORT, WINDOWS_CA_VALUE
for backend, complete in (('local', True), ('samba', False)):
    config.write_text('[gpoa]\\nbackend = ' + backend + '\\nlocal-policy = /tmp/private-local-policy\\n')
    done = run_cli('--nodomain', '--registry-view=profile')
    assert done.returncode == 0, done.stdout + done.stderr
    data = StorageAdapter.from_dconf_db('policy').get_dict()
    if complete:
        assert data[WINDOWS_CA_TRANSPORT][WINDOWS_CA_VALUE] == ['1', 'unset'], data
    else:
        assert WINDOWS_CA_TRANSPORT not in data, data
''')

    def test_fresh_publication_receipt_rejects_replacement_before_profile_capture(self):
        self.run_program(FIXTURE + '''
sys.path[:0] = [str(source_root / 'gpoa'), str(source_root)]
from backend import save_dconf
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.registry_profile import RegistryProfileView
Dconf_registry._gpt_read_flag = True
Dconf_registry.global_registry_dict = {settings: flags, branch: {'Setting': 'accepted'}}
receipt = save_dconf('fixture', True, strict=True, update_profile=False)
assert receipt is not None
view = RegistryProfileView(Dconf_registry, contextual=True, managed=Dconf_registry.global_registry_dict,
                           policy_snapshot=receipt)
assert view.get_key_value(branch + '/Setting') == 'accepted'
StorageWriter('policy').clear().write(with_assignment_manifest(
    {settings: flags}, source='local', complete=False)).compile()
try:
    RegistryProfileView(Dconf_registry, contextual=True, managed=Dconf_registry.global_registry_dict,
                        policy_snapshot=receipt)
except ValueError:
    pass
else:
    raise AssertionError('Fresh receipt accepted a different publication')
''')

    def test_missing_user_cache_fails_without_traceback_or_publication(self):
        self.run_program(FIXTURE + '''
import pwd
account = pwd.getpwnam('nobody') if os.getuid() == 0 else pwd.getpwuid(os.getuid())
assert account.pw_uid > 0
assert not Path('/etc/dconf/db/policy' + str(account.pw_uid)).exists()
def snapshot():
    return {str(path): path.read_bytes() for root in ('/etc/dconf', '/run/dconf')
            for path in Path(root).rglob('*') if path.is_file()}
before = snapshot()
for mode in ('profile', 'policy', 'legacy'):
    done = run_cli(account.pw_name, '--noupdate', '--registry-view=' + mode)
    assert done.returncode == 1, done.stdout + done.stderr
    assert 'Traceback' not in done.stderr, done.stderr
    assert 'refresh policy' in done.stderr, done.stderr
    assert not marker.exists(), 'a plugin ran without a user policy cache'
    assert snapshot() == before, 'rejecting a missing cache published state or a profile'
''')

    def test_corrupt_user_cache_fails_without_traceback_or_publication(self):
        self.run_program(FIXTURE + '''
import pwd
account = pwd.getpwnam('nobody') if os.getuid() == 0 else pwd.getpwuid(os.getuid())
assert account.pw_uid > 0
cache = Path('/etc/dconf/db/policy' + str(account.pw_uid))
preferences = 'Software/BaseALT/Policies/Preferences/' + account.pw_name
for malformed in (False, True):
    if malformed:
        StorageWriter('policy', uid=account.pw_uid).write({preferences: {'Files': '['}}).compile()
    else:
        cache.write_bytes(b'not a GVDB policy database')
    before = {str(path): path.read_bytes() for root in ('/etc/dconf', '/run/dconf')
              for path in Path(root).rglob('*') if path.is_file()}
    for mode in ('profile', 'policy', 'legacy'):
        done = run_cli(account.pw_name, '--noupdate', '--registry-view=' + mode)
        assert done.returncode == 1, done.stdout + done.stderr
        assert 'Traceback' not in done.stderr, done.stderr
        assert 'refresh policy' in done.stderr, done.stderr
        assert not marker.exists(), 'a plugin ran with an invalid user policy cache'
        after = {str(path): path.read_bytes() for root in ('/etc/dconf', '/run/dconf')
                 for path in Path(root).rglob('*') if path.is_file()}
        assert after == before, 'rejecting an invalid cache published state or a profile'
''')

    def test_corrupt_machine_cache_blocks_user_before_publication(self):
        self.run_program(FIXTURE + '''
import pwd
account = pwd.getpwnam('nobody') if os.getuid() == 0 else pwd.getpwuid(os.getuid())
assert account.pw_uid > 0
StorageWriter('policy', uid=account.pw_uid).write({settings: flags}).compile()
Path('/etc/dconf/db/policy').write_bytes(b'not a GVDB machine policy database')
before = {str(path): path.read_bytes() for root in ('/etc/dconf', '/run/dconf')
          for path in Path(root).rglob('*') if path.is_file()}
done = run_cli(account.pw_name, '--noupdate', '--registry-view=policy')
assert done.returncode == 1, done.stdout + done.stderr
assert 'Traceback' not in done.stderr, done.stderr
assert 'refresh Machine policy' in done.stderr, done.stderr
assert not marker.exists(), 'a plugin ran with a corrupt Machine prerequisite'
after = {str(path): path.read_bytes() for root in ('/etc/dconf', '/run/dconf')
         for path in Path(root).rglob('*') if path.is_file()}
assert after == before, 'rejecting a corrupt Machine cache published state or a profile'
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

    def test_cached_cli_profile_mode_and_legacy_override_do_not_rewrite_policy(self):
        self.run_machine_program(FIXTURE + '''
before = Path('/etc/dconf/db/policy').read_bytes()
done = run_cli('--noupdate', '--registry-view=profile')
assert done.returncode == 0, done.stderr
received = json.loads(marker.read_text())
assert received[branch] == {'Setting': 'policy'}, received
assert Path('/etc/dconf/db/policy').read_bytes() == before
marker.unlink()
done = run_cli('--noupdate', '--registry-view=legacy')
assert done.returncode == 0, done.stderr
assert json.loads(marker.read_text())[branch] == {'Setting': 'policy'}
''')

    def test_normal_update_reads_the_profile_after_compiling_the_new_policy(self):
        self.run_machine_program(FIXTURE + LOCAL_POLICY + '''
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode == 0, done.stdout + done.stderr
received = json.loads(marker.read_text())
assert received[branch] == {'Setting': 'updated'}, received
managed = StorageAdapter.from_dconf_path('/etc/dconf/db/policy').get_dict()
assert managed[branch] == {'Setting': 'updated'}, managed
''')

    def test_failed_compilation_never_applies_stale_profile_inputs(self):
        self.run_machine_program(FIXTURE + LOCAL_POLICY + '''
before = Path('/etc/dconf/db/policy').read_bytes()
Path('/etc/dconf/db/policy.d/invalid').write_text('[invalid]\\nvalue=NOT_A_GVARIANT\\n')
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode != 0, done.stdout + done.stderr
assert not marker.exists(), 'a plugin ran after failed compilation'
assert Path('/etc/dconf/db/policy').read_bytes() == before
''')

    def test_final_save_does_not_recapture_the_profile_for_plugins(self):
        self.run_machine_program(FIXTURE + LOCAL_POLICY + '''
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode == 0, done.stdout + done.stderr
assert json.loads(marker.read_text())[branch] == {'Setting': 'updated'}
actual = StorageAdapter.from_dconf_path('/etc/dconf/db/local').get_dict()
assert actual[branch] == {'Fallback': 'changed'}, actual
''', wrap_compiler=True)

    def test_failed_final_compilation_stops_plugin_execution(self):
        self.run_machine_program(FIXTURE + LOCAL_POLICY + '''
env['GPOA_TEST_FAIL_FINAL'] = '1'
done = run_cli('--nodomain', '--registry-view=profile')
assert done.returncode != 0, done.stdout + done.stderr
assert not marker.exists(), 'a plugin ran after failed final compilation'
''', wrap_compiler=True)

    def test_configuration_enables_profile_mode_and_cli_legacy_overrides_it(self):
        self.run_machine_program(FIXTURE + '''
config.write_text('[gpoa]\\nregistry-view = profile\\n')
done = run_cli('--noupdate')
assert done.returncode == 0, done.stdout + done.stderr
assert json.loads(marker.read_text())[branch] == {'Setting': 'policy'}
marker.unlink()
profile.unlink()
done = run_cli('--noupdate', '--registry-view=legacy')
assert done.returncode == 0, done.stdout + done.stderr
assert json.loads(marker.read_text())[branch] == {'Setting': 'policy'}
''')

    def test_invalid_mode_configuration_fails_before_plugins_run(self):
        self.run_machine_program(FIXTURE + '''
config.write_text('[gpoa]\\nregistry-view = typo\\n')
done = run_cli('--noupdate')
assert done.returncode != 0, done.stdout + done.stderr
assert 'registry-view must be legacy, profile or policy' in done.stderr
assert not marker.exists(), 'a plugin ran with invalid mode configuration'
''')

    def test_missing_invalid_and_corrupt_profile_sources_do_not_fall_back(self):
        self.run_machine_program(FIXTURE + '''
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
