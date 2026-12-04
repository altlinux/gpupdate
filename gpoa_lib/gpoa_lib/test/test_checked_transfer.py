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

import tempfile
import io
import unittest
import smbc
import weakref
from pathlib import Path
from unittest.mock import Mock, patch
from gpoa_lib.storage.fs_file_cache import fs_file_cache


class CheckedTransferTest(unittest.TestCase):
    def test_dictionary_transfer_uses_large_reads_and_preserves_binary_content(self):
        content = (bytes(range(256)) * 18256)[:4673503]
        cache = fs_file_cache.__new__(fs_file_cache)
        cache.samba_context = Mock()
        source = io.BytesIO(content)
        reader = cache.samba_context.open.return_value
        reader.read.side_effect = source.read
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'ru.bdic'
            self.assertEqual(cache.store('smb://server/share/ru.bdic', target, checked=True),
                             target)
            self.assertEqual(target.read_bytes(), content)
            self.assertLessEqual(reader.read.call_count, 80)
            reader.close.assert_called_once()

    def test_short_read_is_not_mistaken_for_end_of_file(self):
        cache = fs_file_cache.__new__(fs_file_cache)
        cache.samba_context = Mock()
        cache.samba_context.open.return_value.read.side_effect = [b'first', b'\x00last', b'']
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'file'
            cache.store('smb://server/share/file', target, checked=True)
            self.assertEqual(target.read_bytes(), b'first\x00last')

    def test_smb_listing_requires_only_getdents_and_preserves_error_contract(self):
        class Directory:
            __slots__ = ('__weakref__',)

            def getdents(self):
                return [smbc.Dirent(name=name, comment='', smbc_type=kind)
                        for name, kind in (('file.pub', smbc.FILE), ('folder', smbc.DIR))]

        references = []
        def opendir(uri):
            directory = Directory()
            references.append(weakref.ref(directory))
            return directory

        cache = fs_file_cache.__new__(fs_file_cache)
        cache.samba_context = Mock()
        cache.samba_context.opendir.side_effect = opendir
        self.assertEqual(['file.pub'], cache.get_ls_smbdir('smb://server/share', checked=True))
        self.assertIsNone(references[0]())
        cache.samba_context.opendir.side_effect = OSError('offline')
        with self.assertRaisesRegex(OSError, 'offline'):
            cache.get_ls_smbdir('smb://server/share', checked=True)
        self.assertIsNone(cache.get_ls_smbdir('smb://server/share'))

    def test_partial_read_preserves_old_file_and_reports_error(self):
        cache = fs_file_cache.__new__(fs_file_cache)
        cache.samba_context = Mock()
        cache.samba_context.open.return_value.read.side_effect = [b'partial', OSError('read failed')]
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'file'
            target.write_text('old')
            with self.assertRaises(OSError):
                cache.store('smb://server/share/file', target, checked=True)
            self.assertEqual(target.read_text(), 'old')
            self.assertEqual(list(Path(tmp).iterdir()), [target])
            cache.samba_context.open.side_effect = OSError('offline')
            self.assertIsNone(cache.store('smb://server/share/file', target))
            with patch('gpoa_lib.storage.fs_file_cache.tempfile.mkstemp', side_effect=OSError('full')):
                with self.assertRaisesRegex(OSError, 'full'):
                    cache.store('smb://server/share/file', target, checked=True)
