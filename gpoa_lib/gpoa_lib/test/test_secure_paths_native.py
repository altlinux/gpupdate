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

"""Root-only acceptance tests: real DAC, synthetic NSS, isolated filesystem.

No installed gpupdate files, service configuration or domain policy are changed.
The host's libraries and source are read-only; /etc, /home and /tmp are private.
"""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


PROGRAM = r'''
import io
import json
import os
from pathlib import Path
import pwd
import grp
import shutil
import subprocess
import sys
from gpoa_lib.frontend.file_applier import file_applier
from gpoa_lib.frontend.ini_applier import ini_applier
from gpoa_lib.frontend.secure_paths_preflight import prepare_secure_paths
from gpoa_lib.frontend.appliers.file_cp import Files_cp
from gpoa_lib.frontend.appliers.ini_file import Ini_file
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.dynamic_attributes import DynamicAttributes
from gpoa_lib.storage.storage_adapter import StorageAdapter
from gpoa_lib.storage.fs_file_cache import fs_file_cache
from gpoa_lib.util.secure_paths_config import SecurePathPolicy, load_secure_path_policy

# Bubblewrap's automatically created mount parents inherit the SSH umask.
# These are private tmpfs directories, not the host's /opt or /home.
os.chmod('/opt', 0o755)
os.chmod('/home', 0o755)
os.umask(0o022)
base = Path('/etc/gpoa-secure-native')
config = Path('/etc/gpupdate/secure-paths.conf')
source = Path('/tmp/source')
source.write_bytes(b'acceptance-test-secret')
home = Path('/home/alice')
home.mkdir(parents=True)
os.chown(home, 34001, 34002)
os.chmod(home, 0o700)
Dconf_registry._gpt_read_flag = True
Dconf_registry.global_registry_dict = {Dconf_registry._GpoPriority: {}}

def item(**values):
    defaults = dict(action='U', disabled=False, uid='fixture', apply_once=False,
        bypass_errors=False, policy_guid='fixture', remove_policy=False,
        readOnly=False, archive=False, hidden=False, suppress=False, executable=False)
    defaults.update(values)
    return DynamicAttributes(**defaults)

class Preferences(StorageAdapter):
    def __init__(self, files=(), ini=()):
        super().__init__(data={})
        self.files, self.ini = list(files), list(ini)
    def get_files(self, username=None):
        return self.files
    def get_ini(self, username=None):
        return self.ini

entries = []
for section, values in (
    ('directory:/etc/gpoa-secure-native/private',
     dict(profile='group-readable', owner='root', group='zabbix')),
    ('file:/etc/gpoa-secure-native/zabbix-token',
     dict(profile='private', owner='zabbix', group='zabbix')),
    ('directory:~/.myapp/private', dict(profile='private')),
):
    for key, value in values.items():
        entries.append(item(path='//' + str(config).lstrip('/'), section=section, property=key,
                            value=value, uid=section + ':' + key))
files = [item(fromPath=str(source), targetPath=str(base / 'private/token')),
         item(fromPath=str(source), targetPath=str(base / 'zabbix-token'))]
storage = Preferences(files, entries)
empty = SecurePathPolicy()
file_handler = file_applier(storage, None, secure_path_policy=empty)
ini_handler = ini_applier(storage, secure_path_policy=empty)
handlers = {'files': file_handler, 'ini': ini_handler}
policy = prepare_secure_paths(handlers, is_machine=True)
assert file_handler.apply().status == 'applied'
assert ini_handler.apply().status == 'applied'
info = (base / 'private/token').stat()
assert (info.st_uid, info.st_gid, info.st_mode & 0o7777) == (0, 24002, 0o640), info
assert (base / 'private').stat().st_mode & 0o7777 == 0o750
info = (base / 'zabbix-token').stat()
assert (info.st_uid, info.st_gid, info.st_mode & 0o7777) == (24001, 24002, 0o600), info
assert (config.stat().st_uid, config.stat().st_gid, config.stat().st_mode & 0o7777) == (0, 0, 0o644)
print('PASS first-pass Computer INI // aliases protect Files before the ordinary INI phase')

reader = r"""
from pathlib import Path
path = Path('/etc/gpoa-secure-native/private/token')
assert path.read_bytes() == b'acceptance-test-secret'
try:
    path.open('wb')
except PermissionError:
    pass
else:
    raise AssertionError('service can overwrite root-owned group-readable secret')
"""
subprocess.run([sys.executable, '-B', '-c', reader], user=24001, group=24002,
               extra_groups=[24002], check=True)
print('PASS actual service UID can read but cannot overwrite root:service 0640')

check = type('ExecutionCheck', (), dict(get_list_markers=lambda self: [], get_list_paths=lambda self: []))()
domain_target = home / '.myapp/private/nested/token'
Files_cp(item(fromPath=str(source), targetPath=str(domain_target)), None, check,
         'alice@example.test', secure_path_policy=policy)
info = domain_target.stat()
assert (info.st_uid, info.st_gid, info.st_mode & 0o7777) == (34001, 34002, 0o600), info
try:
    grp.getgrgid(34002)
except KeyError:
    pass
else:
    raise AssertionError('fixture must have no reverse-resolvable domain primary group')
parent = (home / '.myapp').stat()
assert (parent.st_uid, parent.st_gid) == (34001, 34002), 'new home parents must belong to target user'
print('PASS numeric domain UID/GID and ownership of newly created home parents')

user_program = r"""
from pathlib import Path
import gpoa_lib
assert gpoa_lib.__file__.startswith('/opt/gpupdate-source/'), gpoa_lib.__file__
from gpoa_lib.frontend.appliers.ini_file import Ini_file
from gpoa_lib.frontend.appliers.folder import Folder
from gpoa_lib.storage.dynamic_attributes import DynamicAttributes
home = Path('/home/alice/.myapp/private')
folder = DynamicAttributes(path=str(home / 'user-directory'), action='C',
    delete_files=False, delete_folder=False, delete_sub_folders=False, hidden_folder=False)
Folder(folder, 'alice@example.test').act()
entry = DynamicAttributes(path=str(home / 'user-directory/config.ini'), action='U',
    section='service', property='token', value='user-secret')
assert Ini_file(entry, 'alice@example.test').modified
target = home / 'user-directory/config.ini'
info = target.stat()
assert (info.st_uid, info.st_gid, info.st_mode & 0o7777) == (34001, 34002, 0o600), info
assert target.parent.stat().st_mode & 0o7777 == 0o700
"""
env = dict(os.environ, PYTHONPATH='/opt/gpupdate-source/gpoa_lib:/opt/gpupdate-source:/opt/gpupdate-source/gpoa',
           PYTHONDONTWRITEBYTECODE='1')
subprocess.run([sys.executable, '-B', '-c', user_program], user=34001, group=34002,
               extra_groups=[34002], env=env, check=True)
print('PASS unprivileged domain-identity INI/Folders with a nameless primary group')

victim = base / 'unrelated'
victim.write_bytes(b'untouched')
target = base / 'zabbix-token'
for link_kind in ('symlink', 'hardlink'):
    target.unlink()
    target.symlink_to(victim) if link_kind == 'symlink' else os.link(victim, target)
    try:
        Files_cp(item(fromPath=str(source), targetPath=str(target)), None, check,
                 secure_path_policy=policy)
    except (OSError, ValueError):
        pass
    else:
        raise AssertionError('unsafe leaf accepted: ' + link_kind)
    assert victim.read_bytes() == b'untouched'
    assert victim.stat().st_uid == 0
print('PASS symlink and shared-inode Update rejection before content or ownership changes')
target.unlink()
Files_cp(item(fromPath=str(source), targetPath=str(target)), None, check, secure_path_policy=policy)

class Download(io.BytesIO):
    def read(self, size=-1):
        staging = list(base.glob('.gpupdate-*'))
        assert staging and all(path.stat().st_mode & 0o7777 == 0o600 for path in staging)
        return super().read(size)
cache = fs_file_cache.__new__(fs_file_cache)
cache.samba_context = type('Samba', (), {'open': lambda self, uri, flags: Download(b'streamed-secret')})()
Files_cp(item(fromPath='//server/share/token', targetPath=str(target)), cache, check,
         secure_path_policy=policy)
assert target.read_bytes() == b'streamed-secret'
assert target.stat().st_mode & 0o7777 == 0o600
assert not list(base.glob('.gpupdate-*'))
print('PASS SMB adapter writes only to a private 0600 descriptor before publication')

acl_tool = shutil.which('setfacl')
if acl_tool:
    original = target.read_bytes()
    subprocess.run([acl_tool, '-m', 'u:34001:r--', str(target)], check=True)
    try:
        Files_cp(item(fromPath=str(source), targetPath=str(target)), None, check,
                 secure_path_policy=policy)
    except ValueError:
        pass
    else:
        raise AssertionError('named access ACL silently accepted')
    assert target.read_bytes() == original
    subprocess.run([acl_tool, '-b', str(target)], check=True)
    parent = base / 'private'
    original = (parent / 'token').read_bytes()
    subprocess.run([acl_tool, '-d', '-m', 'u:34001:r-x', str(parent)], check=True)
    try:
        Files_cp(item(fromPath=str(source), targetPath=str(parent / 'token')), None, check,
                 secure_path_policy=policy)
    except ValueError:
        pass
    else:
        raise AssertionError('default directory ACL silently accepted')
    assert (parent / 'token').read_bytes() == original
    subprocess.run([acl_tool, '-k', str(parent)], check=True)
    print('PASS real named/default POSIX ACLs rejected before content changes')
else:
    print('SKIP native ACL creation: setfacl is unavailable')

history = 'Previous/Software/BaseALT/Policies/Preferences/Machine'
for family, factory in (('Files', lambda: file_applier(Preferences(), None,
                        secure_path_policy=policy)),
                        ('Inifiles', lambda: ini_applier(Preferences(), secure_path_policy=policy))):
    for link_kind in ('symlink', 'hardlink'):
        target.unlink()
        target.symlink_to(victim) if link_kind == 'symlink' else os.link(victim, target)
        Dconf_registry.global_registry_dict[history] = {family: [dict(
            uid='withdrawn', action='U', remove_policy=True, bypass_errors=True,
            targetPath=str(target), path=str(target), section='service', property='token')]}
        handler = factory()
        try:
            handler.apply()
        except (OSError, ValueError):
            pass
        else:
            raise AssertionError('bypassErrors hid protected withdrawal: ' + family + '/' + link_kind)
        assert victim.read_bytes() == b'untouched'
        target.unlink()
        target.write_bytes(b'[service]\ntoken=managed\nkeep=yes\n')
        assert handler.apply().failed_count == 0
        if family == 'Files':
            assert not target.exists()
            target.write_bytes(b'recreated for next fixture')
        else:
            assert b'token' not in target.read_bytes() and b'keep' in target.read_bytes()
Dconf_registry.global_registry_dict.pop(history)
print('PASS real protected Files/INI withdrawal rejects links despite bypassErrors and retries')

old = config.read_bytes()
bad = Preferences(ini=[item(path='//' + str(config).lstrip('/'), section='file:/etc/gpoa-secure-native/new',
    property='profile', value='invalid-profile', apply_once=True, uid='invalid')])
bad_handler = ini_applier(bad, secure_path_policy=policy)
try:
    prepare_secure_paths({'ini': bad_handler}, is_machine=True)
except ValueError:
    pass
else:
    raise AssertionError('invalid candidate accepted')
assert config.read_bytes() == old
assert not getattr(bad.ini[0], 'applied', None)
try:
    prepare_secure_paths({'ini': bad_handler}, is_machine=False, username='alice@example.test')
except ValueError:
    pass
else:
    raise AssertionError('User root phase changed administrative configuration')
print('PASS invalid-candidate rollback, applyOnce receipts and User-context authority')

done = subprocess.run([sys.executable, '-B', '/opt/gpupdate-source/gpoa/gpoa', '--check-secure-paths'],
                      capture_output=True, text=True, env=env)
assert done.returncode == 0, done.stdout + done.stderr
print(done.stdout.strip())
config.chmod(0o664)
done = subprocess.run([sys.executable, '-B', '/opt/gpupdate-source/gpoa/gpoa', '--check-secure-paths'],
                      capture_output=True, text=True, env=env)
assert done.returncode == 1 and 'Traceback' not in done.stderr, done.stdout + done.stderr
print('PASS read-only CLI validation accepts trusted sources and rejects writable sources')
print('SECURE_PATHS_NATIVE_ACCEPTANCE_OK')
'''


@unittest.skipUnless(os.geteuid() == 0 and shutil.which('bwrap'),
                     'real UID/GID acceptance requires root and bubblewrap')
class SecurePathsNativeTests(unittest.TestCase):
    def test_isolated_first_pass_service_and_domain_permissions(self):
        source_root = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory(prefix='gpoa-secure-native-') as directory:
            etc = Path(directory) / 'etc'
            etc.mkdir(mode=0o755)
            (etc / 'gpupdate').mkdir(mode=0o755)
            (etc / 'gpoa-secure-native').mkdir(mode=0o755)
            (etc / 'passwd').write_text(
                'root:x:0:0:root:/root:/bin/sh\n'
                'zabbix:x:24001:24002:service:/nonexistent:/bin/false\n'
                'alice@example.test:x:34001:34002:domain:/home/alice:/bin/sh\n')
            (etc / 'group').write_text('root:x:0:\nzabbix:x:24002:\n')
            (etc / 'nsswitch.conf').write_text('passwd: files\ngroup: files\nhosts: files\n')
            if Path('/etc/ld.so.cache').exists():
                shutil.copyfile('/etc/ld.so.cache', etc / 'ld.so.cache')
            libraries = []
            for name in ('usr', 'bin', 'sbin', 'lib', 'lib64'):
                path = Path('/') / name
                if path.is_symlink():
                    libraries += ['--symlink', os.readlink(path), str(path)]
                elif path.exists():
                    libraries += ['--ro-bind', str(path), str(path)]
            command = ['bwrap', '--unshare-pid', '--unshare-net', '--unshare-ipc',
                '--die-with-parent', '--cap-add', 'CAP_CHOWN', '--cap-add', 'CAP_FOWNER',
                '--cap-add', 'CAP_SETUID', '--cap-add', 'CAP_SETGID', '--cap-add', 'CAP_DAC_OVERRIDE',
                '--tmpfs', '/', *libraries, '--bind', str(etc), '/etc',
                '--ro-bind', str(source_root), '/opt/gpupdate-source',
                '--ro-bind', '/proc', '/proc', '--dev', '/dev', '--dir', '/tmp',
                '--dir', '/run', '--dir', '/home', '--chdir', '/',
                sys.executable, '-B', '-c',
                "import sys\nsys.path[:0] = ['/opt/gpupdate-source/gpoa_lib', '/opt/gpupdate-source', '/opt/gpupdate-source/gpoa']\n" + PROGRAM]
            done = subprocess.run(command, capture_output=True, text=True, timeout=60,
                                  env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
            print(done.stdout, end='')
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn('SECURE_PATHS_NATIVE_ACCEPTANCE_OK', done.stdout)


if __name__ == '__main__':
    unittest.main()
