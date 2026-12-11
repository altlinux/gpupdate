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

import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from gpoa_lib.util.kconfig import KConfigDocument, KConfigFile


class KConfigDocumentTests(unittest.TestCase):
    def test_nested_localized_key_preserves_empty_groups_comments_and_other_locales(self):
        original = ('# vendor\r\n[KDE Action Restrictions]\r\n\r\n'
                    '[Parent][Child][$i]\r\nName=base\r\nName[ru]=старое\r\n'
                    'Name[de][$i]=alt\r\nOther[$e]=$HOME/data\r\n').encode('utf-8')
        document = KConfigDocument(original)
        document.set(('Parent', 'Child'), 'Name[ru]', 'новое')
        self.assertEqual(document.to_bytes(), original.replace('старое'.encode(), 'новое'.encode()))

    def test_escaped_value_and_name_cannot_inject_another_key_or_group(self):
        document = KConfigDocument(b'[Group]\nUntouched=keep\n')
        document.set(('Group',), 'A=B', ' leading\n[Other]\nKey=value\\tail ')
        self.assertEqual(document.to_bytes(),
            b'[Group]\nUntouched=keep\nA\\x3dB=\\sleading\\n[Other]\\nKey=value\\\\tail\\s\n')
        self.assertEqual(KConfigDocument(document.to_bytes()).original(('Group',), 'A=B'),
                         [r'A\x3dB=\sleading\n[Other]\nKey=value\\tail\s' + '\n'])

    def test_existing_escape_representation_is_kept_when_value_already_matches(self):
        original = b'[Group]\nName=\\x61\\svalue'
        document = KConfigDocument(original)
        document.set(('Group',), 'Name', 'a value')
        self.assertEqual(document.to_bytes(), original)

    def test_inserting_a_key_after_an_unterminated_line_keeps_both_entries(self):
        document = KConfigDocument(b'[Group]\nUntouched=keep')
        document.set(('Group',), 'New', 'policy')
        self.assertEqual(document.to_bytes(), b'[Group]\nUntouched=keep\nNew=policy\n')

    def test_unicode_separators_and_spaces_are_value_data_not_line_boundaries(self):
        value = '\u00a0text\u2028next\u00a0'
        original = ('[Group]\nUntouched=' + value + '\n').encode('utf-8')
        document = KConfigDocument(original)
        document.set(('Group',), 'New', value)
        result = original + ('New=' + value + '\n').encode('utf-8')
        self.assertEqual(document.to_bytes(), result)
        parsed = KConfigDocument(result)
        parsed.set(('Group',), 'New', value)
        self.assertEqual(parsed.to_bytes(), result)

    def test_semicolon_prefixed_names_are_entries_as_in_kconfig(self):
        document = KConfigDocument(b'[Group]\n;Name=original\n')
        saved = document.original(('Group',), ';Name')
        self.assertEqual(saved, [';Name=original\n'])
        document.set(('Group',), ';Name', 'policy')
        self.assertEqual(document.to_bytes(), b'[Group]\n;Name=policy\n')
        document.restore(('Group',), ';Name', saved)
        self.assertEqual(document.to_bytes(), b'[Group]\n;Name=original\n')

    def test_locked_key_in_another_group_is_not_changed(self):
        original = b'[One]\nValue[$i]=old\n[Two]\nValue[$i]=other\n'
        document = KConfigDocument(original)
        document.set(('One',), 'Value', 'new')
        self.assertEqual(document.to_bytes(), original.replace(b'old', b'new'))
        document.set_lock(('One',), 'Value', False)
        self.assertEqual(document.to_bytes(), b'[One]\nValue=new\n[Two]\nValue[$i]=other\n')

    def test_value_restore_does_not_restore_an_independently_changed_lock(self):
        document = KConfigDocument(b'[One]\nValue=old\n')
        saved = document.original(('One',), 'Value')
        document.set(('One',), 'Value', 'new')
        document.set_lock(('One',), 'Value', True)
        document.restore(('One',), 'Value', saved, preserve_lock=True)
        self.assertEqual(document.to_bytes(), b'[One]\nValue[$i]=old\n')

    def test_deleted_and_expand_options_are_restored_exactly(self):
        for line in (b'Value[$di]\n', b'Value[$ie]=$HOME/original\n'):
            with self.subTest(line=line):
                document = KConfigDocument(b'[One]\n' + line)
                saved = document.original(('One',), 'Value')
                document.set(('One',), 'Value', 'policy')
                document.restore(('One',), 'Value', saved)
                self.assertEqual(document.to_bytes(), b'[One]\n' + line)

    def test_repeated_owned_entries_do_not_override_the_new_assignment(self):
        document = KConfigDocument(b'[One]\nValue=first\n# retain\n[One]\nValue=last\nOther=keep\n')
        saved = document.original(('One',), 'Value')
        document.set(('One',), 'Value', 'policy')
        self.assertEqual(document.to_bytes().count(b'Value='), 1)
        self.assertIn(b'# retain\n', document.to_bytes())
        self.assertIn(b'Other=keep\n', document.to_bytes())
        document.restore(('One',), 'Value', saved)
        self.assertEqual(document.original(('One',), 'Value'), ['Value=first\n', 'Value=last\n'])

    def test_conflicting_lock_markers_in_repeated_entries_fail_without_changes(self):
        original = b'[One]\nValue[$i]=locked-original\n[One]\nValue=last-original\n'
        document = KConfigDocument(original)
        with self.assertRaises(ValueError):
            document.set(('One',), 'Value', 'policy')
        self.assertEqual(document.to_bytes(), original)

    def test_unmanaged_entry_or_empty_subgroup_prevents_group_removal(self):
        for extra in (b'Unrelated=keep\n', b'[Created][Child]\n', b'# admin note\n'):
            with self.subTest(extra=extra):
                document = KConfigDocument(b'[Created]\n' + extra)
                document.restore_group(('Created',), {'present': False, 'headers': []})
                self.assertIn(b'[Created]\n', document.to_bytes())
                self.assertIn(extra, document.to_bytes())

    def test_unsupported_input_or_original_is_rejected(self):
        for content in (b'[broken\n', b'[Group]\nInvalid\n', b'[Group]\nKey[$x]=value\n', b'\0'):
            with self.subTest(content=content), self.assertRaises(ValueError):
                KConfigDocument(content)
        document = KConfigDocument(b'[Group]\nKey=value\n')
        with self.assertRaises(ValueError):
            document.restore(('Group',), 'Key', ['Other=malicious\n'])
        self.assertEqual(document.to_bytes(), b'[Group]\nKey=value\n')


class KConfigFileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='gpoa-kconfig-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.target = self.root / 'kdeglobals'
        self.target.write_bytes(b'[Group]\nKey=original\n')
        self.target.chmod(0o640)

    def test_publication_is_idempotent_and_preserves_owner_and_mode(self):
        original = KConfigFile.read('kdeglobals', directory=self.root)
        before = self.target.stat()
        self.assertFalse(original.publish(original.content))
        self.assertEqual(self.target.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertTrue(original.publish(b'[Group]\nKey=policy\n'))
        after = self.target.stat()
        self.assertEqual((after.st_uid, after.st_gid, after.st_mode),
                         (before.st_uid, before.st_gid, before.st_mode))
        self.assertEqual(self.target.read_bytes(), b'[Group]\nKey=policy\n')
        self.assertFalse(list(self.root.glob('.gpupdate-kde-*')))

    def test_concurrent_content_or_metadata_change_is_not_overwritten(self):
        for change in ('content', 'mode'):
            with self.subTest(change=change):
                original = KConfigFile.read('kdeglobals', directory=self.root)
                if change == 'content':
                    self.target.write_bytes(b'concurrent edit\n')
                else:
                    self.target.chmod(0o600)
                expected = self.target.read_bytes(), self.target.stat().st_mode
                with self.assertRaises(RuntimeError):
                    original.publish(b'policy\n')
                self.assertEqual((self.target.read_bytes(), self.target.stat().st_mode), expected)
                self.assertFalse(list(self.root.glob('.gpupdate-kde-*')))

    def test_an_unchanged_publication_does_not_confirm_a_stale_snapshot(self):
        original = KConfigFile.read('kdeglobals', directory=self.root)
        self.target.write_bytes(b'[Group]\nKey=concurrent-edit\n')
        with self.assertRaises(RuntimeError):
            original.publish(original.content)
        self.assertEqual(self.target.read_bytes(), b'[Group]\nKey=concurrent-edit\n')

    def test_failed_replace_leaves_original_and_no_staging_files(self):
        original = KConfigFile.read('kdeglobals', directory=self.root)
        with patch('gpoa_lib.util.kconfig.os.replace', side_effect=OSError('fixture publication failure')):
            with self.assertRaises(OSError):
                original.publish(b'policy\n')
        self.assertEqual(self.target.read_bytes(), original.content)
        self.assertFalse(list(self.root.glob('.gpupdate-kde-*')))

    def test_publication_preserves_extended_attributes(self):
        os.setxattr(self.target, 'user.gpoa-fixture', b'preserve-metadata')
        original = KConfigFile.read('kdeglobals', directory=self.root)
        original.publish(b'[Group]\nKey=policy\n')
        self.assertEqual(os.getxattr(self.target, 'user.gpoa-fixture'), b'preserve-metadata')

    def test_busy_publication_lock_times_out_without_touching_the_file(self):
        original = KConfigFile.read('kdeglobals', directory=self.root)
        fd = os.open(self.root / '.gpupdate-kde.lock', os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(TimeoutError):
                original.publish(b'policy\n', timeout=0)
        finally:
            os.close(fd)
        self.assertEqual(self.target.read_bytes(), original.content)
        self.assertFalse(list(self.root.glob('.gpupdate-kde-*')))

    def test_symlink_shared_inode_and_writable_file_are_rejected(self):
        link = self.root / 'linked'
        link.symlink_to(self.target)
        with self.assertRaises(OSError):
            KConfigFile.read('linked', directory=self.root)
        link.unlink()
        os.link(self.target, link)
        with self.assertRaises(PermissionError):
            KConfigFile.read('kdeglobals', directory=self.root)
        link.unlink()
        self.target.chmod(0o660)
        with self.assertRaises(PermissionError):
            KConfigFile.read('kdeglobals', directory=self.root)

    def test_paths_outside_the_selected_configuration_directory_are_rejected(self):
        for name in ('../outside', '/etc/passwd', '.', '..', '.hidden'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                KConfigFile.read(name, directory=self.root)


_TOOL_PATH = '/usr/lib/kf5/bin:/usr/lib/kf6/bin:/usr/bin'
_READERS = [path for version in (5, 6)
            if (path := shutil.which('kreadconfig' + str(version), path=_TOOL_PATH))]


@unittest.skipUnless(_READERS, 'native KDE Frameworks config readers are not installed')
class KConfigNativeTests(unittest.TestCase):
    def test_native_readers_accept_nested_groups_and_escaped_values(self):
        with tempfile.TemporaryDirectory(prefix='gpoa-kconfig-native-') as directory:
            root = Path(directory)
            target = root / 'fixture.conf'
            document = KConfigDocument(b'[KDE Action Restrictions]\n\n[Parent][Child]\nUnrelated=keep\n')
            document.set(('Parent', 'Child'), 'Text', ' leading\nvalue\\tail ')
            target.write_bytes(document.to_bytes())
            env = dict(PATH=os.defpath, HOME=directory, XDG_CONFIG_HOME=directory,
                       XDG_CONFIG_DIRS=directory, LANG='C.UTF-8', LC_ALL='C.UTF-8')
            for reader in _READERS:
                with self.subTest(reader=reader):
                    result = subprocess.run([reader, '--file', str(target), '--group', 'Parent',
                        '--group', 'Child', '--key', 'Text'], env=env,
                        capture_output=True, text=True, timeout=15, check=True)
                    self.assertEqual(result.stdout, ' leading\nvalue\\tail \n')
                    other = subprocess.run([reader, '--file', str(target), '--group', 'Parent',
                        '--group', 'Child', '--key', 'Unrelated'], env=env,
                        capture_output=True, text=True, timeout=15, check=True)
                    self.assertEqual(other.stdout, 'keep\n')


if __name__ == '__main__':
    unittest.main()
