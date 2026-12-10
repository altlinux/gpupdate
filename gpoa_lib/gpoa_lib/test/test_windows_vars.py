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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

from contextlib import contextmanager
import io
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, mock_open, patch

from gpoa_lib.frontend.appliers.envvar import Envvar
from gpoa_lib.util import sid
from gpoa_lib.util.util import get_machine_name, get_user_info
from gpoa_lib.util.windows_vars import (
    WindowsVarExpander, expand_windows_var, get_kerberos_identity,
    get_kerberos_domain_info,
)


class WindowsDomainInfoTests(unittest.TestCase):
    def test_domain_lookup_honors_the_callers_remaining_discovery_budget(self):
        with patch('gpoa_lib.util.windows_vars.Credentials') as credentials, \
                patch('gpoa_lib.util.windows_vars.LoadParm') as loadparm, \
                patch('gpoa_lib.util.windows_vars.lookup_dc') as lookup:
            credentials.return_value.get_realm.return_value = 'USER.EXAMPLE.TEST'
            lookup.return_value = {'server': 'dc.user.example.test',
                                   'domain': 'user.example.test'}
            self.assertEqual(get_kerberos_domain_info(timeout=2.5)['pdc_dns_name'],
                             'dc.user.example.test')
            lookup.assert_called_once_with(loadparm.return_value, server=None, timeout=2.5)

    def test_explicit_controller_uses_bounded_lookup_in_the_current_credential_realm(self):
        with patch('gpoa_lib.util.windows_vars.Credentials') as credentials, \
                patch('gpoa_lib.util.windows_vars.LoadParm') as loadparm, \
                patch('gpoa_lib.util.windows_vars.Net') as net, \
                patch('gpoa_lib.util.windows_vars.lookup_dc', create=True) as lookup:
            credentials.return_value.get_realm.return_value = 'USER.EXAMPLE.TEST'
            credentials.return_value.get_principal.return_value = 'user@USER.EXAMPLE.TEST'
            lookup.return_value = {'server': 'dc.user.example.test',
                                   'domain': 'user.example.test'}
            info = get_kerberos_domain_info(controller='dc.user.example.test')
            self.assertEqual(info['pdc_dns_name'], 'dc.user.example.test')
            self.assertEqual(info['principal'], 'user@USER.EXAMPLE.TEST')
            loadparm.return_value.set.assert_called_once_with('realm', 'USER.EXAMPLE.TEST')
            lookup.assert_called_once_with(loadparm.return_value,
                                           server='dc.user.example.test', timeout=7.0)
            net.assert_not_called()


class WindowsComputerNameTests(unittest.TestCase):
    def setUp(self):
        WindowsVarExpander._build_map.cache_clear()
        self.addCleanup(WindowsVarExpander._build_map.cache_clear)
        for target, kwargs in (
                ('gpoa_lib.util.util.smbopts', {}),
                ('gpoa_lib.util.windows_vars.get_kerberos_identity',
                 {'return_value': {'dns_domain': 'example.test'}}),
                ('gpoa_lib.util.windows_vars.xdg_get_desktop', {'return_value': '/fixture/Desktop'}),
                ('gpoa_lib.util.windows_vars.get_homedir', {'return_value': '/fixture/home'}),
                ('gpoa_lib.util.windows_vars.get_sid', {'return_value': 'fixture-sid'})):
            replacement = patch(target, **kwargs)
            value = replacement.start()
            self.addCleanup(replacement.stop)
            if target.endswith('.smbopts'):
                self.samba_options = value.return_value

    def test_computer_macro_uses_host_name_without_changing_account_identity(self):
        self.samba_options.get_machine_name.return_value = 'CLIENT42$'
        for username in (None, 'fixture-user'):
            with self.subTest(username=username):
                self.assertEqual(expand_windows_var('%COMPUTERNAME%', username), 'CLIENT42')
                source = r'\\%DOMAINNAME%\sysvol\%DOMAINNAME%\computers\%CoMpUtErNaMe%\payload.txt'
                self.assertEqual(expand_windows_var(source, username),
                                 r'\\example.test\sysvol\example.test\computers\CLIENT42\payload.txt')
        self.assertEqual(get_machine_name(), 'CLIENT42$')

    def test_only_the_terminal_account_suffix_is_removed(self):
        for account_name, expected in (('CLIENT42', 'CLIENT42'), ('CL$IENT42$', 'CL$IENT42')):
            with self.subTest(account_name=account_name):
                WindowsVarExpander._build_map.cache_clear()
                self.samba_options.get_machine_name.return_value = account_name
                self.assertEqual(expand_windows_var('%COMPUTERNAME%'), expected)
                self.assertEqual(get_machine_name(), account_name)


class WindowsDesktopDemandTests(unittest.TestCase):
    def setUp(self):
        WindowsVarExpander.clear_cache()
        self.addCleanup(WindowsVarExpander.clear_cache)
        for target, value in (
                ('get_homedir', '/fixture/home'),
                ('get_machine_name', 'CLIENT42$'),
                ('get_kerberos_identity', {'dns_domain': 'example.test'}),
                ('xdg_get_desktop', '/fixture/My Desktop')):
            replacement = patch('gpoa_lib.util.windows_vars.' + target, return_value=value)
            mocked = replacement.start()
            self.addCleanup(replacement.stop)
            if target == 'xdg_get_desktop':
                self.desktop = mocked

    def test_ordinary_macros_do_not_resolve_or_initialize_desktop(self):
        for username in (None, 'fixture-user'):
            for text in ('%HOME%', '%USERPROFILE%', '%APPDATA%', '%USERNAME%',
                         '%TEMP%', '%COMPUTERNAME%', '%DOMAINNAME%', '%UNKNOWN%',
                         '%DesktopDir_SUFFIX%', '%DesktopDir', 'literal text'):
                with self.subTest(username=username, text=text):
                    WindowsVarExpander.clear_cache()
                    self.desktop.reset_mock()
                    expand_windows_var(text, username)
                    self.desktop.assert_not_called()

    def test_desktop_is_resolved_on_demand_without_polluting_the_path_cache(self):
        self.assertEqual(expand_windows_var('%HOME%', 'fixture-user'), '/fixture/home/')
        self.desktop.assert_not_called()
        self.assertEqual(expand_windows_var('%dEsKtOpDiR%notes.txt', 'fixture-user'),
                         '/fixture/My Desktop/notes.txt')
        self.desktop.assert_called_once_with('fixture-user', '/fixture/home/')
        self.desktop.reset_mock()
        self.assertEqual(expand_windows_var('%APPDATA%', 'fixture-user'), '/fixture/home/.config/')
        self.desktop.assert_not_called()

    def test_repeated_desktop_tokens_are_resolved_once_and_keep_existing_slash(self):
        self.desktop.return_value = '/fixture/Рабочий стол/'
        self.assertEqual(expand_windows_var('%DesktopDir%one|%DESKTOPDIR%two', 'fixture-user'),
                         '/fixture/Рабочий стол/one|/fixture/Рабочий стол/two')
        self.desktop.assert_called_once()

    def test_desktop_resolution_does_not_borrow_another_users_path(self):
        self.desktop.side_effect = lambda username, home: '/fixture/' + username + '/Desktop'
        for username in ('first-user', 'second-user', 'first-user'):
            self.assertEqual(expand_windows_var('%DesktopDir%', username),
                             '/fixture/' + username + '/Desktop/')

    def test_machine_home_does_not_resolve_desktop(self):
        self.assertEqual(expand_windows_var('%HOME%'), '/etc/skel/')
        self.desktop.assert_not_called()


class WindowsUserSidDemandTests(unittest.TestCase):
    def setUp(self):
        WindowsVarExpander.clear_cache()
        self.addCleanup(WindowsVarExpander.clear_cache)
        get_user_info.cache_clear()
        self.addCleanup(get_user_info.cache_clear)
        identity = patch('gpoa_lib.util.util.pwd.getpwnam',
                         return_value=SimpleNamespace(pw_uid=1007))
        identity.start()
        self.addCleanup(identity.stop)
        passwd = patch('gpoa_lib.util.windows_vars.open',
                       mock_open(read_data='root:x:0:0:root:/root:/bin/bash\n'), create=True)
        passwd.start()
        self.addCleanup(passwd.stop)
        for target, value in (
                ('get_kerberos_identity', {'dns_domain': 'example.test'}),
                ('get_machine_name', 'CLIENT42$'),
                ('xdg_get_desktop', '/fixture/Desktop'),
                ('get_homedir', '/fixture/home'),
                ('get_sid', 'S-1-5-21-1-2-3-1007')):
            replacement = patch('gpoa_lib.util.windows_vars.' + target, return_value=value)
            mocked = replacement.start()
            self.addCleanup(replacement.stop)
            if target == 'get_sid':
                self.lookup = mocked

    def test_ordinary_macros_do_not_resolve_a_user_sid(self):
        for username in ('root', 'fixture-user'):
            for text in ('%HOME%', '%COMPUTERNAME%', '%USERNAME%', '%DOMAINNAME%',
                         '%TEMP%', '%UNKNOWN%', '%LDAPUSERSID_SUFFIX%',
                         '%LDAPUSERSID', 'literal text'):
                with self.subTest(username=username, text=text):
                    WindowsVarExpander._build_map.cache_clear()
                    self.lookup.reset_mock()
                    expand_windows_var(text, username)
                    self.lookup.assert_not_called()

    def test_local_macros_never_discover_domain_controllers(self):
        with patch('gpoa_lib.util.windows_vars.Net') as net, \
                patch('gpoa_lib.util.windows_vars.get_kerberos_domain_info') as domain:
            for text, expected in (
                    ('%HOME%', '/fixture/home/'),
                    ('%DesktopDir%', '/fixture/Desktop/'),
                    ('%APPDATA%', '/fixture/home/.config/'),
                    ('%USERNAME%', 'fixture-user'),
                    ('%COMPUTERNAME%', 'CLIENT42'),
                    ('%UNKNOWN%', '%UNKNOWN%')):
                with self.subTest(text=text):
                    WindowsVarExpander.clear_cache()
                    self.assertEqual(expand_windows_var(text, 'fixture-user'), expected)
            domain.assert_not_called()
            net.assert_not_called()

    def test_domain_macro_uses_credential_realm_without_discovering_a_dc(self):
        with patch('gpoa_lib.util.windows_vars.Credentials') as credentials, \
                patch('gpoa_lib.util.windows_vars.Net') as net, \
                patch('gpoa_lib.util.windows_vars.get_kerberos_identity',
                      wraps=get_kerberos_identity):
            credentials.return_value.get_realm.return_value = 'SUB.EXAMPLE.TEST'
            credentials.return_value.get_principal.return_value = 'fixture-user@SUB.EXAMPLE.TEST'
            self.assertEqual(expand_windows_var('%DOMAINNAME%', 'fixture-user'),
                             'sub.example.test')
            net.assert_not_called()

    def test_sid_is_resolved_only_when_explicitly_requested_after_an_ordinary_macro(self):
        self.assertEqual(expand_windows_var('%HOME%', 'fixture-user'), '/fixture/home/')
        self.lookup.assert_not_called()
        text = '%USERNAME%|%lDaPuSeRsId%|%LDAPUSERSID%'
        self.assertEqual(expand_windows_var(text, 'fixture-user'),
                         'fixture-user|S-1-5-21-1-2-3-1007|S-1-5-21-1-2-3-1007')
        self.lookup.assert_called_once_with('example.test', 'fixture-user', is_machine=False)
        self.assertEqual(expand_windows_var('%COMPUTERNAME%', 'fixture-user'), 'CLIENT42')
        self.assertEqual(self.lookup.call_count, 1)

    def test_sid_cache_is_per_user_and_cleared_with_the_macro_cache(self):
        for username in ('first-user', 'second-user'):
            expand_windows_var('%LDAPUSERSID%', username)
            expand_windows_var('%ldapusersid%', username)
        self.assertEqual(self.lookup.call_count, 2)
        WindowsVarExpander.clear_cache()
        expand_windows_var('%LDAPUSERSID%', 'first-user')
        self.assertEqual(self.lookup.call_count, 3)

    def test_machine_macros_without_a_user_do_not_resolve_a_user_sid(self):
        self.assertEqual(expand_windows_var('%LDAPUSERSID%|%COMPUTERNAME%'),
                         '%LDAPUSERSID%|CLIENT42')
        self.lookup.assert_not_called()

    def test_requested_sid_lookup_failure_still_reports_the_error(self):
        self.lookup.side_effect = sid.get_sid
        error = subprocess.CalledProcessError(1, ['wbinfo', '-n', 'fixture-user'])
        with patch.object(sid, 'wbinfo_getsid', side_effect=error), \
                patch.object(sid, 'log') as log:
            self.assertEqual(expand_windows_var('%LDAPUSERSID%', 'fixture-user'),
                             'local-fixture-user')
        self.lookup.assert_called_once_with('example.test', 'fixture-user', is_machine=False)
        log.assert_any_call('E16', ANY)

    def test_machine_environment_macros_do_not_emit_local_root_sid_errors(self):
        output = []

        @contextmanager
        def memory_file(path, mode):
            self.assertEqual(path, '/etc/gpupdate/environment')
            self.assertEqual(mode, 'w')
            stream = io.StringIO()
            try:
                yield stream
            finally:
                output.append(stream.getvalue())
                stream.close()

        # Exercise the real Machine Envvar -> macro -> SID call chain, keeping
        # the managed environment file entirely in memory.
        self.lookup.side_effect = sid.get_sid
        item = SimpleNamespace(action='U', name='GPOA_FIXTURE',
                               value='%COMPUTERNAME%:%HOME%')
        with patch('gpoa_lib.frontend.appliers.envvar.isfile', return_value=False), \
                patch('gpoa_lib.frontend.appliers.envvar.open_regular_file', side_effect=memory_file), \
                patch.object(sid, 'wbinfo_getsid', side_effect=RuntimeError('Could not lookup name root')), \
                patch.object(sid, 'log') as log:
            Envvar([item], 'root').act()
        self.assertEqual(output, ['GPOA_FIXTURE DEFAULT="CLIENT42:/fixture/home/"\n'])
        self.lookup.assert_not_called()
        log.assert_not_called()

    @contextmanager
    def local_identity(self, username, uid, passwd):
        get_user_info.cache_clear()
        self.lookup.side_effect = sid.get_sid
        try:
            with patch('gpoa_lib.util.util.pwd.getpwnam',
                       return_value=SimpleNamespace(pw_name=username, pw_uid=uid)), \
                    patch('gpoa_lib.util.windows_vars.open', mock_open(read_data=passwd), create=True), \
                    patch.object(sid, 'wbinfo_getsid', return_value='S-1-5-21-1-2-3-1007') as lookup, \
                    patch.object(sid, 'log') as log:
                yield lookup, log
        finally:
            get_user_info.cache_clear()

    def test_explicit_local_root_sid_uses_the_local_namespace(self):
        with self.local_identity('root', 0, 'root:x:0:0:root:/root:/bin/bash\n') as (lookup, log):
            self.assertEqual(expand_windows_var('%LDAPUSERSID%', 'root'),
                             sid.get_local_sid_prefix() + '-0')
        self.lookup.assert_called_once_with(None, 'root', is_machine=False)
        lookup.assert_not_called()
        log.assert_not_called()

    def test_high_uid_local_user_is_not_mistaken_for_a_domain_user(self):
        passwd = 'local-user:x:2000000:100:Local:/home/local-user:/bin/bash\n'
        with self.local_identity('local-user', 2000000, passwd) as (lookup, log):
            self.assertEqual(expand_windows_var('%LDAPUSERSID%', 'local-user'),
                             sid.get_local_sid_prefix() + '-2000000')
        lookup.assert_not_called()
        log.assert_not_called()

    def test_low_uid_domain_user_keeps_the_domain_lookup(self):
        with self.local_identity('domain-user', 500, 'root:x:0:0:root:/root:/bin/bash\n') as (lookup, _):
            self.assertEqual(expand_windows_var('%LDAPUSERSID%', 'domain-user'),
                             'S-1-5-21-1-2-3-1007')
        lookup.assert_called_once_with('example.test', 'domain-user')

    def test_local_name_with_a_different_resolved_uid_keeps_the_domain_lookup(self):
        with self.local_identity('root', 1007, 'root:x:0:0:root:/root:/bin/bash\n') as (lookup, _):
            self.assertEqual(expand_windows_var('%LDAPUSERSID%', 'root'),
                             'S-1-5-21-1-2-3-1007')
        lookup.assert_called_once_with('example.test', 'root')

    def test_unreadable_local_database_does_not_synthesize_a_local_sid(self):
        with self.local_identity('domain-user', 1007, '') as (lookup, _), \
                patch('gpoa_lib.util.windows_vars.open', side_effect=PermissionError('fixture denied'), create=True):
            self.assertEqual(expand_windows_var('%LDAPUSERSID%', 'domain-user'),
                             'S-1-5-21-1-2-3-1007')
        lookup.assert_called_once_with('example.test', 'domain-user')

    def test_machine_environment_explicit_local_sid_does_not_query_ad(self):
        output = []

        @contextmanager
        def memory_file(path, mode):
            self.assertEqual((path, mode), ('/etc/gpupdate/environment', 'w'))
            stream = io.StringIO()
            try:
                yield stream
            finally:
                output.append(stream.getvalue())
                stream.close()

        items = [SimpleNamespace(action='U', name='GPOA_COMPUTER', value='%COMPUTERNAME%'),
                 SimpleNamespace(action='U', name='GPOA_SID', value='%LDAPUSERSID%')]
        with self.local_identity('root', 0, 'root:x:0:0:root:/root:/bin/bash\n') as (lookup, log), \
                patch('gpoa_lib.frontend.appliers.envvar.isfile', return_value=False), \
                patch('gpoa_lib.frontend.appliers.envvar.open_regular_file', side_effect=memory_file):
            Envvar(items, 'root').act()
        self.assertEqual(output, ['GPOA_COMPUTER DEFAULT="CLIENT42"\n'
                                  'GPOA_SID DEFAULT="S-1-5-21-0-0-0-0"\n'])
        lookup.assert_not_called()
        log.assert_not_called()
