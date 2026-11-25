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

"""Resource aliases must obey native layer priorities instead of append order."""

import os
import shutil
import textwrap
import unittest

from gpoa_lib.test import test_storage_writer_native as native


SETUP = '''
from pathlib import Path
from unittest.mock import Mock, patch
from gi.repository import GLib
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.registry_profile import RegistryProfileView
from gpoa_lib.storage.original_state import OriginalStateStore, OriginalRequest
from gpoa_lib.frontend.original_state import OriginalCapture, GSETTINGS, CONTROL
settings = 'Software/BaseALT/Policies/GPUpdate'
windows = 'Software/Policies/Microsoft/Windows/Control Panel/Desktop'
canonical = GSETTINGS + '/org.mate.screensaver.idle-activation-enabled'
OriginalStateStore().remember_previous({})
def profile(lines):
    Path('/etc/dconf/profile/system').write_text(''.join('system-db:' + name + '\\n' for name in lines))
    return RegistryProfileView(Dconf_registry, contextual=True)
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class AliasPriorityTests(unittest.TestCase):
    def run_program(self, program):
        native.StorageWriterNativeTests.run_program(self, SETUP + textwrap.dedent(program))

    def test_windows_policy_overrides_a_saved_direct_gsettings_fallback(self):
        self.run_program('''
            user_store = OriginalStateStore(1001)
            user_store.capture([OriginalRequest(canonical,
                'gsettings:org.mate.screensaver:idle-activation-enabled', lambda: GLib.Variant('b', False))])
            StorageWriter('policy').write({settings: {'GSettingsApplierUser': 1},
                                          windows: {'ScreenSaveActive': 1}}).compile()
            selected = profile(['policy', 'default1001', 'default', 'policy'])
            capture = OriginalCapture(selected, user_store, uid=1001)
            assert capture.user_alias_conflict(selected) is None, 'valid policy was blocked'
            from gpoa_lib.frontend.gsettings_applier import gsettings_applier_user
            applier = gsettings_applier_user(selected, Mock(), 'fixture-user')
            applier.gsettings = Mock()
            applier.run()
            assignments = [call.args[2] for call in applier.gsettings.append.call_args_list
                           if call.args[:2] == ('org.mate.screensaver', 'idle-activation-enabled')]
            assert len(assignments) == 1 and bool(assignments[0]), assignments
        ''')

    def test_control_aliases_in_different_layers_select_one_resource_assignment(self):
        self.run_program('''
            StorageWriter('default').write({CONTROL: {'dvd_rw-format': 0}}).compile()
            StorageWriter('policy').write({settings: {'ControlApplier': 1},
                                          CONTROL: {'dvd+rw-format': 1}}).compile()
            selected = profile(['policy', 'default', 'policy'])
            store = OriginalStateStore()
            capture = OriginalCapture(selected, store)
            with patch('gpoa_lib.frontend.original_state.read_control',
                       side_effect=AssertionError('existing original must not be read again')):
                assert capture.capture() == {}, 'valid layered aliases were blocked'
            from gpoa_lib.frontend.control_applier import control_applier
            assignments = control_applier(selected).control_settings
            assert len(assignments) == 1, [(entry.hive_key, entry.data) for entry in assignments]
            assert assignments[0].valuename == 'dvd+rw-format' and assignments[0].data == 1
        ''')

    def test_lower_alias_lock_overrides_an_upper_direct_value_without_rewriting_inputs(self):
        self.run_program('''
            StorageWriter('policy').write({settings: {'GSettingsApplierUser': 1},
                GSETTINGS: {'org.mate.screensaver.idle-activation-enabled': 1}}).compile()
            StorageWriter('local').write({windows: {'ScreenSaveActive': 0},
                'Locks/' + windows: {'ScreenSaveActive': 1}}).compile()
            before = {name: Path('/etc/dconf/db/' + name).read_bytes() for name in ('policy', 'local')}
            selected = profile(['policy', 'local', 'policy', 'default'])
            capture = OriginalCapture(selected, OriginalStateStore(1001), uid=1001)
            assert capture.user_alias_conflict(selected) is None
            assert selected.get_hkcu_entry(canonical) is None
            assert selected.check_enable_key(canonical) is True
            assert selected.get_hkcu_entry(windows + '/ScreenSaveActive').data == 0
            assert selected.get_policy_data()[GSETTINGS]['org.mate.screensaver.idle-activation-enabled'] == 1
            assert before == {name: Path('/etc/dconf/db/' + name).read_bytes() for name in before}
        ''')

    def test_cross_alias_lock_also_selects_the_correct_value_of_the_winning_key(self):
        self.run_program('''
            StorageWriter('policy').write({settings: {'GSettingsApplierUser': 1},
                windows: {'ScreenSaveActive': 1}}).compile()
            StorageWriter('local').write({windows: {'ScreenSaveActive': 0},
                'Locks/' + GSETTINGS: {'org.mate.screensaver.idle-activation-enabled': 1}}).compile()
            selected = profile(['policy', 'local', 'policy', 'default'])
            capture = OriginalCapture(selected, OriginalStateStore(1001), uid=1001)
            assert capture.user_alias_conflict(selected) is None
            assert selected.get_hkcu_entry(windows + '/ScreenSaveActive').data == 0
            assert selected.check_enable_key(windows + '/ScreenSaveActive') is True
            assert selected.get_policy_data()[windows]['ScreenSaveActive'] == 1
        ''')

    def test_direct_gsettings_assignment_keeps_legacy_precedence_within_one_layer(self):
        self.run_program('''
            StorageWriter('policy').write({settings: {'GSettingsApplierUser': 1},
                windows: {'ScreenSaveActive': 1},
                GSETTINGS: {'org.mate.screensaver.idle-activation-enabled': 0}}).compile()
            selected = profile(['policy', 'default', 'policy'])
            capture = OriginalCapture(selected, OriginalStateStore(1001), uid=1001)
            assert capture.user_alias_conflict(selected) is None
            assert selected.get_hkcu_entry(windows + '/ScreenSaveActive') is None
            assert selected.get_hkcu_entry(canonical).data == 0
        ''')

    def test_policy_view_keeps_uid_locks_repeated_layers_and_machine_dependencies_distinct(self):
        self.run_program('''
            from gpoa_lib.storage.registry_profile import RegistryPolicyView
            StorageWriter('policy').write({settings: {'GSettingsApplierUser': 1},
                GSETTINGS: {'org.mate.screensaver.idle-activation-enabled': 0}}).compile()
            for uid, value in ((1001, 1), (1002, 0)):
                StorageWriter('policy' + str(uid)).write({windows: {'ScreenSaveActive': value},
                    'Locks/' + windows: {'ScreenSaveActive': 1}}).compile()
                selected = RegistryPolicyView(Dconf_registry, uid, contextual=True)
                capture = OriginalCapture(selected, OriginalStateStore(uid), uid=uid)
                assert capture.user_alias_conflict(selected) is None
                assert selected.get_hkcu_entry(windows + '/ScreenSaveActive').data == value
                assert selected.get_hkcu_entry(canonical) is None
                assert selected.get_policy_data()[GSETTINGS]['org.mate.screensaver.idle-activation-enabled'] == 0
                assert selected.get_policy_data(uid)[windows]['ScreenSaveActive'] == value
        ''')

    def test_same_layer_control_contradictions_remain_errors_but_equal_aliases_coalesce(self):
        self.run_program('''
            for second in (1, 0):
                StorageWriter('policy').clear().write({settings: {'ControlApplier': 1},
                    CONTROL: {'dvd_rw-format': 0, 'dvd+rw-format': second}}).compile()
                selected = profile(['policy', 'default', 'policy'])
                capture = OriginalCapture(selected, OriginalStateStore())
                with patch('gpoa_lib.frontend.original_state.read_control',
                           return_value=GLib.Variant('s', 'disabled')) as reader:
                    failures = capture.capture()
                if second:
                    assert set(failures) == {'control'}
                    reader.assert_not_called()
                else:
                    assert failures == {}, failures
                    reader.assert_called_once()
                    assert len(selected.filter_hklm_entries(CONTROL)) == 1
        ''')

    def test_switching_control_aliases_does_not_recapture_or_dirty_the_clean_original(self):
        self.run_program('''
            from gpoa_lib.storage.original_state import read_database
            store = OriginalStateStore()
            StorageWriter('policy').write({settings: {'ControlApplier': 1},
                                          CONTROL: {'dvd+rw-format': 1}}).compile()
            with patch('gpoa_lib.frontend.original_state.read_control',
                       return_value=GLib.Variant('s', 'disabled')) as reader:
                assert OriginalCapture(profile(['policy', 'default', 'policy']), store).capture() == {}
                reader.assert_called_once()
            before = Path('/etc/dconf/db/default.d/gpupdate.ini').read_bytes()
            store.remember_previous({CONTROL + '/dvd+rw-format': GLib.Variant('i', 1)})
            StorageWriter('policy').clear().write({settings: {'ControlApplier': 1},
                                                 CONTROL: {'dvd_rw-format': 0}}).compile()
            with patch('gpoa_lib.frontend.original_state.read_control',
                       side_effect=AssertionError('resource was recaptured through an alias')):
                assert OriginalCapture(profile(['policy', 'default', 'policy']), store).capture() == {}
            assert Path('/etc/dconf/db/default.d/gpupdate.ini').read_bytes() == before
            assert CONTROL + '/dvd_rw-format' not in read_database('/etc/dconf/db/dirty_gpoa')
            StorageWriter('policy').clear().write({settings: {'ControlApplier': 1}}).compile()
            selected = profile(['policy', 'default', 'policy'])
            assert OriginalCapture(selected, store).prepare_aliases(selected) == {}
            entries = selected.filter_hklm_entries(CONTROL)
            assert len(entries) == 1 and entries[0].data == 'disabled'
        ''')

    def test_hidden_lower_layer_contradictions_do_not_block_a_valid_control_policy(self):
        self.run_program('''
            StorageWriter('default').write({CONTROL: {'dvd_rw-format': 0, 'dvd+rw-format': 1}}).compile()
            StorageWriter('policy').write({settings: {'ControlApplier': 1},
                                          CONTROL: {'dvd+rw-format': 2}}).compile()
            selected = profile(['policy', 'default', 'policy'])
            capture = OriginalCapture(selected, OriginalStateStore())
            with patch('gpoa_lib.frontend.original_state.read_control',
                       side_effect=AssertionError('existing originals were recaptured')):
                assert capture.capture() == {}, 'a hidden lower layer blocked policy'
            entries = selected.filter_hklm_entries(CONTROL)
            assert len(entries) == 1 and entries[0].data == 2
        ''')

    def test_directory_lock_entries_do_not_gain_authority_over_native_key_locks(self):
        self.run_program('''
            StorageWriter('default').write({CONTROL: {'dvd_rw-format': 0}}).compile()
            StorageWriter('policy').write({settings: {'ControlApplier': 1},
                                          CONTROL: {'dvd+rw-format': 1}}).compile()
            locks = Path('/etc/dconf/db/default.d/locks'); locks.mkdir(exist_ok=True)
            (locks / 'directory').write_text('/' + CONTROL + '/\\n')
            StorageWriter('default').compile()
            selected = profile(['policy', 'default', 'policy'])
            assert selected.get_storage()[CONTROL]['dvd+rw-format'] == 1
            assert OriginalCapture(selected, OriginalStateStore()).prepare_aliases(selected) == {}
            entries = selected.filter_hklm_entries(CONTROL)
            assert len(entries) == 1 and entries[0].data == 1, [(entry.hive_key, entry.data) for entry in entries]
        ''')

    def test_alias_resolution_uses_frozen_layer_bytes_not_later_policy_updates(self):
        self.run_program('''
            StorageWriter('policy').write({settings: {'GSettingsApplierUser': 1},
                                          windows: {'ScreenSaveActive': 1}}).compile()
            StorageWriter('default1001').write({GSETTINGS: {
                'org.mate.screensaver.idle-activation-enabled': 0}}).compile()
            selected = profile(['policy', 'default1001', 'policy'])
            StorageWriter('policy').write({windows: {'ScreenSaveActive': 0}}).compile()
            capture = OriginalCapture(selected, OriginalStateStore(1001), uid=1001)
            assert capture.user_alias_conflict(selected) is None
            assert selected.get_hkcu_entry(windows + '/ScreenSaveActive').data == 1
        ''')

    def test_concurrent_layer_changes_abort_snapshot_instead_of_guessing_alias_priority(self):
        self.run_program('''
            import gpoa_lib.storage.registry_profile as registry
            StorageWriter('policy').write({windows: {'ScreenSaveActive': 1}}).compile()
            Path('/etc/dconf/profile/system').write_text('system-db:policy\\n')
            original = registry._read_literals
            def changing(*args, **kwargs):
                values = original(*args, **kwargs)
                StorageWriter('policy').write({windows: {'ScreenSaveActive': 0}}).compile()
                return values
            with patch.object(registry, '_read_literals', side_effect=changing):
                try:
                    RegistryProfileView(Dconf_registry, contextual=True)
                except ValueError:
                    pass
                else:
                    raise AssertionError('a mixed registry snapshot was accepted')
        ''')

    def test_policy_layer_existence_matches_the_alias_provenance_snapshot(self):
        self.run_program('''
            from gpoa_lib.storage.registry_profile import RegistryPolicyView
            import gpoa_lib.storage.registry_aliases as aliases
            original = aliases.capture_layers
            def appearing(*args, **kwargs):
                if not Path('/etc/dconf/db/policy').exists():
                    StorageWriter('policy').write({settings: {'GSettingsApplierUser': 1},
                                                  windows: {'ScreenSaveActive': 1}}).compile()
                return original(*args, **kwargs)
            with patch.object(aliases, 'capture_layers', side_effect=appearing):
                selected = RegistryPolicyView(Dconf_registry, contextual=True)
            assert selected.get_key_value(windows + '/ScreenSaveActive') == 1
            capture = OriginalCapture(selected, OriginalStateStore(1001), uid=1001)
            assert capture.user_alias_conflict(selected) is None
            assert selected.get_hkcu_entry(windows + '/ScreenSaveActive').data == 1
        ''')

    def test_unrelated_desktop_changes_do_not_invalidate_user_registry_snapshot(self):
        self.run_program('''
            import os, pwd, subprocess
            from types import SimpleNamespace
            import gpoa_lib.storage.registry_profile as registry
            account = pwd.getpwuid(os.getuid()) if os.getuid() else pwd.getpwnam('nobody')
            home = Path('/tmp/active-user'); dbdir = home / '.config/dconf'; dbdir.mkdir(parents=True)
            inputs = Path('/tmp/desktop.d'); inputs.mkdir()
            def write_user(number, registry_value=0):
                (inputs / 'settings').write_text('[Software/Example/User]\\nvalue=' + str(registry_value) + '\\n'
                                                '[org/example/desktop]\\nposition=' + str(number) + '\\n')
                subprocess.run(['/usr/bin/dconf', 'compile', str(dbdir / 'user'), str(inputs)], check=True)
                if os.geteuid() == 0:
                    for path in (home, home / '.config', dbdir, dbdir / 'user'):
                        os.chown(path, account.pw_uid, account.pw_gid)
            write_user(0)
            StorageWriter('policy').write({'Software/Example/User': {'value': 0}}).compile()
            Path('/etc/dconf/profile/system').write_text('system-db:policy\\n')
            user_profile = Path('/run/dconf/user') / str(account.pw_uid)
            user_profile.parent.mkdir(parents=True)
            user_profile.write_text('user-db:user\\nsystem-db:policy\\n')
            target = SimpleNamespace(pw_uid=account.pw_uid, pw_gid=account.pw_gid,
                                     pw_name=account.pw_name, pw_dir=str(home))
            original = registry._read_literals
            def changing(*args, **kwargs):
                result = original(*args, **kwargs)
                write_user(1)
                return result
            with patch.object(registry.pwd, 'getpwuid', return_value=target), \\
                    patch.object(registry, '_read_literals', side_effect=changing):
                selected = RegistryProfileView(Dconf_registry, account.pw_uid, contextual=True)
            assert selected.get_key_value('Software/Example/User/value') == 0
            def changing_registry(*args, **kwargs):
                result = original(*args, **kwargs)
                write_user(2, registry_value=1)
                return result
            with patch.object(registry.pwd, 'getpwuid', return_value=target), \\
                    patch.object(registry, '_read_literals', side_effect=changing_registry):
                try:
                    RegistryProfileView(Dconf_registry, account.pw_uid, contextual=True)
                except ValueError:
                    pass
                else:
                    raise AssertionError('concurrent registry changes were ignored')
        ''')

    @unittest.skipIf(os.geteuid() == 0, 'this case exercises an unprivileged user database')
    def test_private_user_database_is_read_with_its_identity_and_never_rewritten(self):
        self.run_program('''
            import os, subprocess, time
            from gpoa_lib.storage.registry_aliases import capture_layers, resolve_aliases
            home = Path('/tmp/private-user'); inputs = home / 'input'; inputs.mkdir(parents=True)
            dbdir = home / '.config/dconf'; dbdir.mkdir(parents=True)
            (inputs / 'data').write_text('[' + windows + ']\\nScreenSaveActive=1\\n')
            subprocess.run(['/usr/bin/dconf', 'compile', str(dbdir / 'user'), str(inputs)], check=True)
            before = (dbdir / 'user').read_bytes()
            StorageWriter('policy').write({GSETTINGS: {
                'org.mate.screensaver.idle-activation-enabled': 0}}).compile()
            env = dict(os.environ, XDG_CONFIG_HOME=str(home / '.config'))
            snapshot = capture_layers(['user-db:user', 'system-db:policy'], os.getuid(),
                                      env, {}, time.monotonic() + 10)
            resource = 'gsettings:idle'
            groups = {resource: ((canonical, windows + '/ScreenSaveActive'), canonical)}
            choice = resolve_aliases(snapshot, groups)[resource]
            assert choice.path == windows + '/ScreenSaveActive' and choice.value.unpack() == 1
            assert (dbdir / 'user').read_bytes() == before
            (dbdir / 'user').unlink()
            (dbdir / 'user').symlink_to('/etc/dconf/db/policy')
            try:
                capture_layers(['user-db:user'], os.getuid(), env, {}, time.monotonic() + 10)
            except ValueError:
                pass
            else:
                raise AssertionError('a user database symlink was accepted')
        ''')

    @unittest.skipUnless(os.geteuid() == 0, 'cross-UID alias validation requires real root')
    def test_equal_per_key_user_values_cannot_override_privileged_cross_alias_priority(self):
        self.run_program('''
            import os, pwd, subprocess
            from types import SimpleNamespace
            account = pwd.getpwnam('nobody')
            home = Path('/tmp/target-home'); dbdir = home / '.config/dconf'; dbdir.mkdir(parents=True)
            inputs = Path('/tmp/user.d'); inputs.mkdir()
            (inputs / 'settings').write_text('[' + windows + ']\\nScreenSaveActive=1\\n')
            subprocess.run(['/usr/bin/dconf', 'compile', str(dbdir / 'user'), str(inputs)], check=True)
            for path in (home, home / '.config', dbdir, dbdir / 'user'):
                os.chown(path, account.pw_uid, account.pw_gid)
                path.chmod(0o644 if path.is_file() else 0o755)
            StorageWriter('policy').write({settings: {'GSettingsApplierUser': 1},
                                          windows: {'ScreenSaveActive': 1}}).compile()
            StorageWriter('local').write({GSETTINGS: {
                'org.mate.screensaver.idle-activation-enabled': 0}}).compile()
            Path('/etc/dconf/profile/system').write_text('system-db:policy\\nsystem-db:default\\n')
            user_profile = Path('/run/dconf/user') / str(account.pw_uid)
            user_profile.parent.mkdir(parents=True)
            user_profile.write_text('user-db:user\\nsystem-db:local\\nsystem-db:policy\\n')
            target = SimpleNamespace(pw_uid=account.pw_uid, pw_gid=account.pw_gid,
                                     pw_name=account.pw_name, pw_dir=str(home))
            with patch('gpoa_lib.storage.registry_profile.pwd.getpwuid', return_value=target):
                selected = RegistryProfileView(Dconf_registry, account.pw_uid, contextual=True)
            capture = OriginalCapture(selected, OriginalStateStore(account.pw_uid), uid=account.pw_uid)
            assert capture.user_alias_conflict(selected) is not None
            StorageWriter('local').write({'Locks/' + GSETTINGS: {
                'org.mate.screensaver.idle-activation-enabled': 1}}).compile()
            with patch('gpoa_lib.storage.registry_profile.pwd.getpwuid', return_value=target):
                selected = RegistryProfileView(Dconf_registry, account.pw_uid, contextual=True)
            assert capture.user_alias_conflict(selected) is None
            assert selected.get_hkcu_entry(canonical).data == 0
        ''')
