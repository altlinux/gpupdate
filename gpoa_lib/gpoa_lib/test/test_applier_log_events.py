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

"""One start event per applier, without hiding useful DEBUG diagnostics."""

from contextlib import contextmanager, ExitStack
import importlib
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.applier_result import ApplierResult, ItemStatus
from gpoa_lib.util.logging import log


CASES = (
    ('control', 'I17', 'D67', 'E40'),
    ('polkit', 'I18', 'D73', 'D75'),
    ('systemd', 'I19', 'D78', 'D79'),
    ('gsettings', 'I20', 'D80', 'D81'),
    ('gsettings_user', 'I21', 'D87', 'D88'),
    ('envvar', 'I22', 'D134', 'D135'),
    ('package', 'I23', 'D138', 'D139'),
    ('cifs', 'I24', 'D179', 'D180'),
    ('firefox', 'I25', 'D93', 'D94'),
    ('chromium', 'I26', 'D95', 'D96'),
    ('thunderbird', 'I27', 'D213', 'D214'),
    ('yandex_browser', 'I28', 'D183', 'D184'),
    ('firewall', 'I29', 'D117', 'D120'),
    ('ntp', 'I30', 'D121', 'D133'),
    ('folder', 'I31', 'D107', 'D108'),
    ('file', 'I32', 'D167', 'D168'),
    ('scripts', 'I33', 'D156', 'D157'),
    ('ini', 'I34', 'D171', 'D172'),
    ('networkshare', 'I35', 'D187', 'D181'),
    ('laps', 'I36', 'D218', 'D219'),
)


def marker(code):
    return 'core[{}{:07d}]'.format(code[0], int(code[1:]))


class ApplierLogEventsTests(unittest.TestCase):
    @contextmanager
    def applier(self, name, enabled=True):
        module_name = 'gsettings' if name == 'gsettings_user' else name
        module = importlib.import_module(
            'gpoa_lib.frontend.' + module_name + '_applier')
        class_name = ('gsettings_applier_user' if name == 'gsettings_user'
                      else module_name + '_applier')
        cls = getattr(module, class_name)
        applier = cls.__new__(cls)
        setattr(applier, '_' + class_name + '__module_enabled', enabled)
        applier._enabled = enabled
        applier.storage = SimpleNamespace(_contextual=False)
        item = ItemStatus('fixture', 'set', 'success')
        work = Mock(return_value=[item])
        with ExitStack() as stack:
            if name in ('firefox', 'thunderbird', 'chromium', 'yandex_browser'):
                stack.enter_context(patch.object(applier, 'machine_apply', work))
                stack.enter_context(patch.object(
                    module, 'confirmed_browser_items', return_value=[]))
                if name in ('chromium', 'yandex_browser'):
                    stack.enter_context(patch.object(applier, 'create_dict'))
                    if name == 'chromium':
                        applier.chromium_keys = []
                    else:
                        applier.yandex_keys = []
            elif name == 'polkit':
                applier.policies = [SimpleNamespace(
                    template_name='fixture', generate=work)]
            elif name == 'cifs':
                applier.applier_cifs = SimpleNamespace(_admin_context_apply=work)
            elif name == 'envvar':
                applier.envvars = []
                applier.state_manager = Mock()
                envvar = stack.enter_context(patch.object(module, 'Envvar'))
                work = envvar.clear_envvar_file
            elif name == 'folder':
                applier.folders = []
                applier.state_manager = Mock()
                work = applier.state_manager.cleanup_removed
            elif name == 'laps':
                work.return_value = True
                applier.target_user = 'fixture'
                stack.enter_context(patch.object(
                    applier, 'update_laps_password', work))
            else:
                if name == 'package':
                    work.return_value = ApplierResult.applied('package')
                if name == 'firewall':
                    applier.firewall_enabled = '1'
                    stack.enter_context(patch.object(module, 'os', SimpleNamespace(
                        path=SimpleNamespace(exists=Mock(return_value=True)))))
                if name == 'scripts':
                    stack.enter_context(patch.object(applier, 'cleaning_cache'))
                stack.enter_context(patch.object(applier, 'run', work))
            yield applier, work

    def assert_single_start(self, captured, info, duplicate):
        messages = [record.getMessage() for record in captured.records]
        self.assertEqual(sum(marker(info) in text for text in messages), 1)
        self.assertFalse(any(marker(duplicate) in text for text in messages),
                         messages)

    def test_enabled_appliers_log_one_info_start_at_debug_level(self):
        for name, info, duplicate, _ in CASES:
            with self.subTest(applier=name), self.applier(name) as (applier, work):
                method = (applier.user_context_apply if name == 'gsettings_user'
                          else applier.apply)
                with self.assertLogs(level='DEBUG') as captured:
                    result = method()
                work.assert_called_once()
                self.assert_single_start(captured, info, duplicate)
                self.assertEqual(result.name, {'folder': 'folders', 'file': 'files'}.get(name, name))
                self.assertEqual(result.status,
                                 'not_implemented' if name == 'networkshare' else 'applied')
                if name == 'firewall':
                    self.assertTrue(any(marker('D118') in record.getMessage()
                                        for record in captured.records))

    def test_disabled_appliers_keep_their_skip_diagnostics(self):
        for name, info, duplicate, disabled in CASES:
            with self.subTest(applier=name), self.applier(name, False) as (applier, work):
                method = (applier.user_context_apply if name == 'gsettings_user'
                          else applier.apply)
                with self.assertLogs(level='DEBUG') as captured:
                    result = method()
                work.assert_not_called()
                self.assertEqual(result.status, 'skipped')
                messages = [record.getMessage() for record in captured.records]
                self.assertTrue(any(marker(disabled) in text for text in messages))
                self.assertFalse(any(marker(info) in text or marker(duplicate) in text
                                     for text in messages))

    def test_contextual_user_gsettings_keeps_the_worker_result(self):
        with self.applier('gsettings_user') as (applier, run):
            applier.storage._contextual = True
            expected = ApplierResult.failed('gsettings_user', 'fixture failure')
            with patch('gpoa_lib.frontend.user_gsettings.apply_in_user_process',
                       return_value=expected) as worker:
                with self.assertLogs(level='DEBUG') as captured:
                    result = applier.user_context_apply()
            self.assertIs(result, expected)
            worker.assert_called_once_with(applier)
            run.assert_not_called()
            self.assert_single_start(captured, 'I21', 'D87')

    def test_detail_debug_events_for_different_objects_are_not_suppressed(self):
        def run():
            log('D68', {'control': 'first'})
            log('D68', {'control': 'second'})
            return []

        with self.applier('control') as (applier, work):
            work.side_effect = run
            with self.assertLogs(level='DEBUG') as captured:
                applier.apply()
        details = [record for record in captured.records
                   if marker('D68') in record.getMessage()]
        self.assertEqual(len(details), 2)
        self.assertEqual([record.msg.kwargs['control'] for record in details],
                         ['first', 'second'])
        self.assert_single_start(captured, 'I17', 'D67')
