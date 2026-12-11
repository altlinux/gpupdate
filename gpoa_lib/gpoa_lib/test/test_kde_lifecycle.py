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

"""Accepted GPO snapshot -> private original -> real Machine KDE -> restore."""

import shutil
import textwrap
import unittest

from gpoa_lib.test import test_storage_writer_native as native


SETUP = '''
import os
from pathlib import Path
from gpoa_lib.storage.dconf_registry import Dconf_registry
from gpoa_lib.storage.managed_scope import with_assignment_manifest
from gpoa_lib.storage.registry_profile import RegistryPolicyView
from gpoa_lib.storage.original_state import OriginalStateStore
from gpoa_lib.frontend.original_state import OriginalCapture
from gpoa_lib.frontend.kde_applier import kde_applier

settings = 'Software/BaseALT/Policies/GPUpdate'
branch = 'Software/BaseALT/Policies/KDE'
locks = 'Software/BaseALT/Policies/KDELocks'
flags = dict.fromkeys(('ControlApplier', 'GSettingsApplier', 'GSettingsApplierUser',
    'FirefoxApplier', 'ThunderbirdApplier', 'ChromiumApplier', 'YandexBrowserApplier'), 0)
flags['KdeApplier'] = 1
target = Path('/etc/xdg/kdeglobals')
original = b'[KDE Action Restrictions]\\n\\n[General]\\nSingleClick=true\\nUnrelated=keep\\n'
target.write_bytes(original)
store = OriginalStateStore()
def selected(data, *, source='domain', complete=True, uid=None):
    data = with_assignment_manifest({settings: dict(flags), **data}, source=source, complete=complete)
    StorageWriter('policy', uid=uid).clear().write(data).compile()
    Path('/etc/dconf/profile/system').write_text('system-db:policy\\n')
    Dconf_registry._gpt_read_flag = True
    Dconf_registry.global_registry_dict = data
    return RegistryPolicyView(Dconf_registry, uid, contextual=True, managed=data)
def run(data, **options):
    view = selected(data, **options)
    capture = OriginalCapture(view, store, source=options.get('source', 'domain'),
                              complete=options.get('complete', True))
    failures = capture.capture()
    assert not failures, failures
    result = kde_applier(view).apply()
    assert not result.error, result
    capture.finish([result])
    return view, capture, result
'''


@unittest.skipUnless(shutil.which('bwrap') and shutil.which('dconf'),
                     'bubblewrap and dconf are required')
class KdeLifecycleTests(unittest.TestCase):
    def run_program(self, program):
        native.StorageWriterNativeTests.run_program(self, SETUP + textwrap.dedent(program),
            binds=('--tmpfs', '/etc/xdg'), private_state=True)

    def test_removed_assignment_restores_original_and_preserves_other_settings(self):
        self.run_program('''
            run({branch + '/kdeglobals/General': {'SingleClick': 'false'}})
            assert b'SingleClick=false\\n' in target.read_bytes()
            view, capture, result = run({})
            assert target.read_bytes() == original, target.read_bytes()
            assert store.records() == {}
            assert any(item.action == 'restore' and item.result == 'success' for item in result.items)
        ''')

    def test_created_group_is_removed_only_after_its_last_managed_key(self):
        self.run_program('''
            path = branch + '/kdeglobals/PolicyGroup'
            run({path: {'First': 'one'}})
            run({path: {'First': 'one', 'Second': 'two'}})
            run({path: {'Second': 'two'}})
            data = target.read_bytes()
            assert b'[PolicyGroup]\\n' in data and b'Second=two\\n' in data
            assert b'First=' not in data
            run({})
            assert b'[PolicyGroup]' not in target.read_bytes(), target.read_bytes()
            assert target.read_bytes().startswith(original)
            assert store.records() == {}
        ''')

    def test_created_group_withdrawal_restores_a_file_without_a_trailing_separator(self):
        self.run_program('''
            original = b'[KDE Action Restrictions][$i]\\nghns=false\\n'
            target.write_bytes(original)
            path = branch + '/kdeglobals/KDE'
            run({path: {'SingleClick': 'false'}})
            run({})
            assert target.read_bytes() == original, target.read_bytes()
            assert store.records() == {}
        ''')

    def test_localized_assignment_is_captured_applied_changed_and_restored(self):
        self.run_program('''
            original = ('[General]\\nName=base\\nName[ru]=исходное\\n'
                        'Name[de]=unrelated\\n').encode('utf-8')
            target.write_bytes(original)
            path = branch + '/kdeglobals/General'
            run({path: {'Name[ru]': 'политика'}})
            assert 'Name[ru]=политика\\n'.encode() in target.read_bytes(), target.read_bytes()
            first = store.records()
            assert any('Name[ru]' in record['path'] for record in first.values()), first
            run({path: {'Name[ru]': 'изменено'}})
            assert 'Name[ru]=изменено\\n'.encode() in target.read_bytes(), target.read_bytes()
            assert store.records() == first
            run({})
            assert target.read_bytes() == original, target.read_bytes()
            assert store.records() == {}
        ''')

    def test_lock_only_assignment_preserves_value_and_restores_original_lock(self):
        self.run_program('''
            original = original.replace(b'SingleClick=true', b'SingleClick[$i]=true')
            target.write_bytes(original)
            lock_path = locks
            run({lock_path: {'kdeglobals.General.SingleClick': 0}})
            assert b'SingleClick=true\\n' in target.read_bytes(), target.read_bytes()
            assert b'[$i]' not in target.read_bytes()
            run({lock_path: {'kdeglobals.General.SingleClick': 1}})
            assert b'SingleClick[$i]=true\\n' in target.read_bytes()
            run({})
            assert target.read_bytes() == original
            assert store.records() == {}
        ''')

    def test_invalid_kde_target_blocks_only_kde_without_modifying_configuration(self):
        self.run_program('''
            view = selected({branch + '/_invalid/General': {'SingleClick': 'false'}})
            capture = OriginalCapture(view, store)
            failures = capture.capture()
            assert set(failures) == {'kde'}, failures
            assert target.read_bytes() == original
            assert store.records() == {}
        ''')

    def test_lock_only_restoration_keeps_a_later_unmanaged_value_change(self):
        self.run_program('''
            run({locks: {'kdeglobals.General.SingleClick': 1}})
            target.write_bytes(target.read_bytes().replace(b'=true', b'=changed-by-admin'))
            run({})
            assert b'SingleClick=changed-by-admin\\n' in target.read_bytes(), target.read_bytes()
            assert b'[$i]' not in target.read_bytes()
            assert store.records() == {}
        ''')

    def test_repeated_and_changed_assignments_keep_the_first_original(self):
        self.run_program('''
            path = branch + '/kdeglobals/General'
            run({path: {'SingleClick': 'false', 'New': 'first'}})
            first = target.stat()
            run({path: {'SingleClick': 'false', 'New': 'first'}})
            assert target.stat().st_ino == first.st_ino
            assert target.stat().st_mtime_ns == first.st_mtime_ns
            run({path: {'SingleClick': 'changed', 'New': 'second'}})
            assert b'SingleClick=changed\\n' in target.read_bytes()
            run({})
            assert target.read_bytes() == original, target.read_bytes()
            target.write_bytes(original.replace(b'Unrelated=keep', b'Unrelated=admin'))
            run({})
            assert b'Unrelated=admin' in target.read_bytes()
        ''')

    def test_partial_local_snapshot_does_not_restore_domain_kde(self):
        self.run_program('''
            run({branch + '/kdeglobals/General': {'SingleClick': 'false'}})
            run({}, source='local', complete=False)
            assert b'SingleClick=false\\n' in target.read_bytes()
            assert store.records()
            run({})
            assert target.read_bytes() == original
            assert store.records() == {}
        ''')

    def test_disabled_handler_keeps_restoration_pending_until_reenabled(self):
        self.run_program('''
            run({branch + '/kdeglobals/General': {'SingleClick': 'false'}})
            flags['KdeApplier'] = 0
            view = selected({})
            capture = OriginalCapture(view, store)
            assert set(capture.capture()) == {'kde'}
            assert b'SingleClick=false\\n' in target.read_bytes()
            assert store.records()
            flags['KdeApplier'] = 1
            view, capture, result = run({})
            assert view.handler_required('kde')
            assert target.read_bytes() == original
        ''')

    def test_case_change_restores_old_group_and_captures_the_new_group(self):
        self.run_program('''
            run({branch + '/kdeglobals/General': {'SingleClick': 'false'}})
            run({branch + '/kdeglobals/general': {'SingleClick': 'lowercase'}})
            assert b'[General]\\nSingleClick=true\\n' in target.read_bytes()
            assert b'[general]\\nSingleClick=lowercase\\n' in target.read_bytes()
            run({})
            assert b'[general]' not in target.read_bytes()
            assert target.read_bytes().startswith(original)
            assert store.records() == {}
        ''')

    def test_failed_file_restore_keeps_only_its_originals_for_retry(self):
        self.run_program('''
            from unittest.mock import patch
            other = target.parent / 'kwinrc'
            other_original = b'[Compositing]\\nEnabled=true\\n'
            other.write_bytes(other_original)
            run({branch + '/kdeglobals/General': {'SingleClick': 'false'},
                 branch + '/kwinrc/Compositing': {'Enabled': 'false'}})
            capture = OriginalCapture(selected({}), store)
            assert capture.capture() == {}
            replace = os.replace
            def failing_replace(source, destination, **options):
                if destination == 'kwinrc':
                    raise OSError('fixture publication failure')
                return replace(source, destination, **options)
            with patch('os.replace', side_effect=failing_replace):
                result = kde_applier(capture.storage).apply()
            assert result.status == 'partial' and result.failed_count > 0, result
            capture.finish([result])
            assert target.read_bytes() == original
            assert b'Enabled=false' in other.read_bytes()
            assert store.records()
            assert all('/kwinrc/' in record['path'] for record in store.records().values())
            target.write_bytes(original.replace(b'Unrelated=keep', b'Unrelated=later-edit'))
            run({})
            assert other.read_bytes() == other_original
            assert b'Unrelated=later-edit' in target.read_bytes()
            assert store.records() == {}
        ''')

    def test_malformed_file_blocks_kde_without_exposing_original_values(self):
        self.run_program('''
            invalid = b'[broken\\nprivate-original-value\\n'
            target.write_bytes(invalid)
            view = selected({branch + '/kdeglobals/General': {'SingleClick': 'false'}})
            capture = OriginalCapture(view, store)
            failures = capture.capture()
            assert set(failures) == {'kde'}, failures
            assert 'private-original-value' not in failures['kde']
            assert target.read_bytes() == invalid
            assert store.records() == {}
            target.write_bytes(original)
            run({branch + '/kdeglobals/General': {'SingleClick': 'false'}})
            run({})
            assert target.read_bytes() == original
        ''')

    def test_user_kde_keeps_its_scope_without_implicit_machine_originals(self):
        self.run_program('''
            flags['KdeApplierUser'] = 1
            view = selected({branch + '/kdeglobals/General': {'SingleClick': 'false'}}, uid=1007)
            user_store = OriginalStateStore(1007)
            capture = OriginalCapture(view, user_store, uid=1007)
            assert capture.capture() == {}
            assert view.handler_required('kde'), 'Machine lifecycle suppressed User KDE'
            assert not capture.current
            assert user_store.records() == {}
            assert target.read_bytes() == original
        ''')

    def test_profile_layer_without_gpo_assignment_does_not_own_kde(self):
        self.run_program('''
            from gpoa_lib.storage.registry_profile import RegistryProfileView
            managed = with_assignment_manifest({settings: dict(flags)})
            StorageWriter('policy').clear().write(managed).compile()
            StorageWriter('distr').clear().write({
                branch + '/kdeglobals/General': {'SingleClick': 'false'}}).compile()
            Path('/etc/dconf/profile/system').write_text('system-db:policy\\nsystem-db:distr\\n')
            view = RegistryProfileView(Dconf_registry, contextual=True, managed=managed)
            capture = OriginalCapture(view, store)
            assert capture.capture() == {}
            assert not view.handler_required('kde')
            assert not kde_applier(view).apply().error
            assert target.read_bytes() == original
            assert store.records() == {}
        ''')

    def test_profile_case_variant_does_not_become_a_second_kconfig_target(self):
        self.run_program('''
            from gpoa_lib.storage.registry_profile import RegistryProfileView
            data = with_assignment_manifest({settings: dict(flags),
                branch + '/kdeglobals/General': {'SingleClick': 'false'}})
            StorageWriter('policy').clear().write(data).compile()
            StorageWriter('distr').clear().write({
                branch + '/kdeglobals/general': {'SingleClick': 'unassigned'}}).compile()
            Path('/etc/dconf/profile/system').write_text('system-db:policy\\nsystem-db:distr\\n')
            view = RegistryProfileView(Dconf_registry, contextual=True, managed=data)
            capture = OriginalCapture(view, store)
            assert capture.capture() == {}
            result = kde_applier(view).apply()
            assert not result.error and not result.failed_count, result
            assert b'[general]' not in target.read_bytes(), target.read_bytes()
            assert b'SingleClick=false\\n' in target.read_bytes()
            run({})
            assert target.read_bytes() == original
        ''')

    def test_dotted_value_targets_have_distinct_originals(self):
        self.run_program('''
            data = {branch + '/kdeglobals/One.Two': {'Value': 'first'},
                    branch + '/kdeglobals/One': {'Two.Value': 'second'}}
            run(data)
            assert b'[One.Two]\\nValue=first\\n' in target.read_bytes()
            assert b'[One]\\nTwo.Value=second\\n' in target.read_bytes()
            assert len([resource for resource in store.records() if resource.startswith('kde:key:')]) == 2
            run({})
            assert b'[One.Two]' not in target.read_bytes()
            assert b'[One]' not in target.read_bytes()
            assert target.read_bytes().startswith(original)
            assert store.records() == {}
        ''')

    def test_repeated_owned_entries_can_be_restored_and_acknowledged(self):
        self.run_program('''
            from gpoa_lib.util.kconfig import KConfigDocument
            original += b'[General]\\nSingleClick=last-original\\n'
            target.write_bytes(original)
            run({branch + '/kdeglobals/General': {'SingleClick': 'false'}})
            assert target.read_bytes().count(b'SingleClick=') == 1
            view, capture, result = run({})
            assert not result.failed_count, result
            document = KConfigDocument(target.read_bytes())
            assert document.original(('General',), 'SingleClick') == [
                'SingleClick=true\\n', 'SingleClick=last-original\\n']
            assert b'Unrelated=keep\\n' in target.read_bytes()
            assert b'[KDE Action Restrictions]\\n' in target.read_bytes()
            assert store.records() == {}
        ''')

    def test_a_dotted_lock_with_two_existing_targets_is_rejected_without_writes(self):
        self.run_program('''
            original += b'[One.Two]\\nValue=first\\n[One]\\nTwo.Value=second\\n'
            target.write_bytes(original)
            for value_assignment in ({}, {branch + '/kdeglobals/One.Two': {'Value': 'policy'}}):
                view = selected({**value_assignment, locks: {'kdeglobals.One.Two.Value': 1}})
                capture = OriginalCapture(view, store)
                failures = capture.capture()
                assert set(failures) == {'kde'}, failures
                assert target.read_bytes() == original
                assert store.records() == {}
        ''')

    def test_failed_acknowledgement_repeats_restore_without_recapturing(self):
        self.run_program('''
            from unittest.mock import patch
            data = {branch + '/kdeglobals/General': {'SingleClick': 'false'},
                    locks: {'kdeglobals.General.SingleClick': 1}}
            run(data)
            records = store.records()
            capture = OriginalCapture(selected({}), store)
            assert capture.capture() == {}
            result = kde_applier(capture.storage).apply()
            assert not result.failed_count, result
            assert target.read_bytes() == original
            with patch.object(store, 'forget', side_effect=OSError('fixture acknowledgement failure')):
                try:
                    capture.finish([result])
                except OSError:
                    pass
                else:
                    raise AssertionError('Acknowledgement failure was hidden')
            assert store.records() == records
            before = target.stat()
            run({})
            assert target.read_bytes() == original
            assert (target.stat().st_ino, target.stat().st_mtime_ns) == (before.st_ino, before.st_mtime_ns)
            assert store.records() == {}
        ''')

    def test_value_and_lock_can_be_withdrawn_in_either_order(self):
        self.run_program('''
            value = {branch + '/kdeglobals/General': {'SingleClick': 'false'}}
            lock = {locks: {'kdeglobals.General.SingleClick': 1}}
            run({**value, **lock})
            run(lock)
            assert b'SingleClick[$i]=true\\n' in target.read_bytes(), target.read_bytes()
            run({})
            assert target.read_bytes() == original
            run({**value, **lock})
            run(value)
            assert b'SingleClick=false\\n' in target.read_bytes(), target.read_bytes()
            assert b'[$i]' not in target.read_bytes()
            run({})
            assert target.read_bytes() == original
            assert store.records() == {}
        ''')

    def test_lock_capture_does_not_confirm_a_separate_value_original(self):
        self.run_program('''
            capture = OriginalCapture(selected({locks: {'kdeglobals.General.SingleClick': 1}}), store)
            assert capture.capture() == {}
            key_path = branch + '/kdeglobals/General/SingleClick'
            lock_path = locks + '/kdeglobals.General.SingleClick'
            assert capture.completed_pending([key_path]) == set()
            assert capture.completed_pending([lock_path]) == {lock_path}
        ''')
