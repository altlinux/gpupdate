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

"""Capture, apply and restore User GSettings outside administrator Gio caches."""

from pathlib import Path
import os
import shutil
from tempfile import TemporaryDirectory
import unittest

from gpoa_lib.test import test_storage_writer_native as native


@unittest.skipUnless(all(shutil.which(name) for name in ('bwrap', 'dconf', 'dbus-run-session')),
                     'bubblewrap, dconf and a private session bus are required')
class UserGSettingsContextTests(unittest.TestCase):
    @unittest.skipIf(os.geteuid() == 0, 'use the cross-UID privileged fixtures when running as root')
    def test_apply_and_restore_use_the_same_user_backend_and_schema_as_capture(self):
        program = r'''
import json, os, pwd, subprocess, sys
from pathlib import Path
from unittest.mock import Mock, patch
sys.path.insert(0, sys.argv[1])
from gi.repository import Gio, GLib
from gpoa_lib import Dconf_registry, StorageWriter
from gpoa_lib.frontend.original_state import OriginalCapture, read_gsetting, GSETTINGS
from gpoa_lib.frontend.gsettings_applier import gsettings_applier_user
from gpoa_lib.storage.managed_scope import with_assignment_manifest
from gpoa_lib.storage.original_state import OriginalStateStore
from gpoa_lib.storage.registry_profile import RegistryPolicyView
home = Path('/tmp/user-home'); home.mkdir(exist_ok=True)
account = pwd.getpwuid(os.getuid())
fields = list(account); fields[5] = str(home)
target = pwd.struct_passwd(fields)
schema = ('<schemalist><schema id="org.example.Context" path="/{0}/">'
    '<key name="flag" type="b"><default>false</default></key></schema>'
    '<schema id="org.mate.screensaver" path="/{0}-screensaver/">'
    '<key name="idle-activation-enabled" type="b"><default>false</default></key></schema></schemalist>')
system = Path('/usr/share/glib-2.0/schemas')
(system / 'fixture.gschema.xml').write_text(schema.format('user'))
(system / 'wallpaper.gschema.xml').write_text(
    '<schemalist><schema id="org.mate.background" path="/background/">'
    '<key name="picture-filename" type="s"><default>""</default></key></schema></schemalist>')
admin = Path('/tmp/admin-schemas'); admin.mkdir()
(admin / 'fixture.gschema.xml').write_text(schema.format('admin'))
for directory in (system, admin):
    subprocess.run(['/usr/bin/glib-compile-schemas', '--strict', str(directory)], check=True)
subprocess.run(['/usr/bin/gsettings', 'set', 'org.mate.screensaver', 'idle-activation-enabled', 'false'], check=True)
os.environ.update(GSETTINGS_SCHEMA_DIR=str(admin), GSETTINGS_BACKEND='memory', DCONF_PROFILE='system')
definition = Gio.SettingsSchemaSource.get_default().lookup('org.example.Context', False)
assert definition.get_path() == '/admin/'
admin_setting = Gio.Settings.new_full(definition, None, None)
assert admin_setting.get_user_value('flag') is None
uid = os.getuid()
assert uid > 0
flags = {'GSettingsApplierUser': 1, 'WindowsPoliciesMapping': 1}
settings = 'Software/BaseALT/Policies/GPUpdate'
windows = 'Software/Policies/Microsoft/Windows/Control Panel/Desktop'
StorageWriter('policy').write(with_assignment_manifest({})).compile()
store = OriginalStateStore(uid)
def view(assigned, aliases=None, include_screen_active=True):
    data = with_assignment_manifest({settings: flags, **({GSETTINGS: assigned,
        windows: {**({'ScreenSaveActive': 1} if include_screen_active else {}),
                  **(aliases or {})}} if assigned else {})})
    StorageWriter('policy', uid=uid).clear().write(data).compile()
    return RegistryPolicyView(Dconf_registry, uid=uid, contextual=True, managed=data)
with patch('pwd.getpwuid', return_value=target):
    wallpaper = '//files.example.test/pictures/wallpaper.png'
    cache = Mock()
    prepared = view({'org.mate.background.picture-filename': wallpaper})
    gsettings_applier_user(prepared, cache, account.pw_name).admin_context_apply()
    cache.store.assert_called_once_with(wallpaper)
    selected = view({'org.example.Context.flag': 1})
    capture = OriginalCapture(selected, store, uid=uid)
    assert capture.capture() == {}, capture.failures
    with patch.dict(os.environ, DBUS_SESSION_BUS_ADDRESS='unix:path=/tmp/no-session-bus'):
        failed = gsettings_applier_user(selected, None, account.pw_name).user_context_apply()
    assert failed.status == 'failed' or failed.failed_count, 'an unavailable native writer was reported as applied'
    assert read_gsetting('org.example.Context', 'flag', uid) is None
    assert store.records(), 'failed publication lost the saved originals'
    result = gsettings_applier_user(selected, None, account.pw_name).user_context_apply()
    assert not result.failed_count, result.to_dict()
    actual = read_gsetting('org.example.Context', 'flag', uid)
    assert actual is not None and actual.equal(GLib.Variant('b', True)), actual
    assert read_gsetting('org.mate.screensaver', 'idle-activation-enabled', uid).equal(GLib.Variant('b', True))
    assert admin_setting.get_user_value('flag') is None, 'inherited administrator backend was changed'
    selected = view({})
    capture = OriginalCapture(selected, store, uid=uid)
    assert capture.capture() == {}, capture.failures
    applier = gsettings_applier_user(selected, None, account.pw_name)
    applier.original_resets = capture.user_resets()
    result = applier.user_context_apply()
    assert not result.failed_count, result.to_dict()
    capture.finish([result])
    assert read_gsetting('org.example.Context', 'flag', uid) is None
    assert read_gsetting('org.mate.screensaver', 'idle-activation-enabled', uid).equal(GLib.Variant('b', False))
    assert store.records() == {}
    selected = view({'org.example.Late.flag': 1}, {'ScreenSaveTimeOut': 30}, include_screen_active=False)
    capture = OriginalCapture(selected, store, uid=uid)
    assert capture.capture() == {}, capture.failures
    assert 'gsettings:org.example.late:flag' not in capture.records
    assert 'gsettings:org.mate.session:idle-delay' not in capture.records
    (system / 'late.gschema.xml').write_text(
        '<schemalist><schema id="org.example.Late" path="/late/">'
        '<key name="flag" type="b"><default>false</default></key></schema>'
        '<schema id="org.mate.session" path="/session/">'
        '<key name="idle-delay" type="i"><default>0</default></key></schema></schemalist>')
    subprocess.run(['/usr/bin/glib-compile-schemas', '--strict', str(system)], check=True)
    result = gsettings_applier_user(selected, None, account.pw_name).user_context_apply()
    assert read_gsetting('org.example.Late', 'flag', uid) is None, 'new schema bypassed original capture'
    assert read_gsetting('org.mate.session', 'idle-delay', uid) is None, 'new alias bypassed original capture'
    assert any(item.result == 'skipped' for item in result.items), result.to_dict()
    capture = OriginalCapture(selected, store, uid=uid)
    assert capture.capture() == {}, capture.failures
    result = gsettings_applier_user(selected, None, account.pw_name).user_context_apply()
    assert not result.error and not result.failed_count, result.to_dict()
    assert read_gsetting('org.example.Late', 'flag', uid).equal(GLib.Variant('b', True))
    assert read_gsetting('org.mate.session', 'idle-delay', uid).equal(GLib.Variant('i', 30))
    selected = view({})
    capture = OriginalCapture(selected, store, uid=uid)
    assert capture.capture() == {}, capture.failures
    applier = gsettings_applier_user(selected, None, account.pw_name)
    applier.original_resets = capture.user_resets()
    originals = store.records()
    database_dir = home / '.config/dconf'
    database_dir.chmod(0)
    try:
        failed = applier.user_context_apply()
        confirmed = capture.finish([failed])
        assert not confirmed, 'failed reads certified absence and forgot private originals'
        assert failed.error or failed.failed_count, failed.to_dict()
        assert store.records() == originals
    finally:
        database_dir.chmod(0o700)
    assert read_gsetting('org.example.Late', 'flag', uid).equal(GLib.Variant('b', True))
    result = applier.user_context_apply()
    capture.finish([result])
    assert read_gsetting('org.example.Late', 'flag', uid) is None
    assert read_gsetting('org.mate.session', 'idle-delay', uid) is None
    assert store.records() == {}, result.to_dict()
'''
        with TemporaryDirectory() as schemas:
            native.StorageWriterNativeTests.run_program(self, '''
import os, subprocess, sys, gpoa_lib
from pathlib import Path
Path('/run/dbus/users').mkdir(parents=True)
runtime = Path('/run/user') / str(os.getuid()); runtime.mkdir(parents=True, mode=0o700)
os.environ['XDG_RUNTIME_DIR'] = str(runtime)
home = Path('/tmp/user-home'); home.mkdir()
os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home / '.config'),
                  XDG_CACHE_HOME=str(home / '.cache'), XDG_DATA_HOME=str(home / '.local/share'))
for name in ('GSETTINGS_BACKEND', 'GSETTINGS_SCHEMA_DIR', 'DCONF_PROFILE'):
    os.environ.pop(name, None)
subprocess.run(['dbus-run-session', sys.executable, '-I', '-B', '-c', ''' + repr(program) + ''',
    str(Path(gpoa_lib.__file__).resolve().parents[1])], check=True, timeout=20)
''', private_state=True, binds=('--bind', schemas, '/usr/share/glib-2.0/schemas'))
