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

"""Protected metadata must stay on the opened, unshared destination object."""

import ast
from contextlib import ExitStack
import __future__
import os
from pathlib import Path
import pwd
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gpoa_lib.frontend.appliers.file_cp import Files_cp
from gpoa_lib.frontend.appliers.folder import Folder
from gpoa_lib.util import secure_paths


class SecurePathMutationTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.protected = self.root / 'private'
        self.protected.mkdir()
        self.target = self.protected / 'secret'
        self.victim = self.root / 'unrelated'
        self.victim.write_bytes(b'private original contents')
        self.victim.chmod(0o640)
        self.source = self.root / 'source'
        self.source.write_bytes(b'policy contents')
        self.real_getpwnam = pwd.getpwnam
        self.stack.enter_context(patch.dict(secure_paths.SECURE_DIRECTORIES, {
            str(self.protected): secure_paths.SecureDirectory(
                0o600, 0o700, ('fixture', 'fixture')),
        }))
        self.stack.enter_context(patch.object(
            secure_paths.pwd, 'getpwnam',
            return_value=SimpleNamespace(pw_uid=os.geteuid())))
        self.stack.enter_context(patch.object(
            secure_paths.grp, 'getgrnam',
            return_value=SimpleNamespace(gr_gid=os.getegid())))

    def snapshot(self, path):
        info = path.stat()
        return (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode),
                path.read_bytes() if path.is_file() else None)

    def copy(self):
        item = SimpleNamespace(
            fromPath=str(self.source), targetPath=str(self.target), action='C',
            readOnly=False, archive=False, hidden=False, suppress=False,
            executable=False)
        check = Mock()
        check.get_list_markers.return_value = []
        return Files_cp(item, Mock(), check)

    def test_create_rejects_file_symlink_without_changing_its_referent(self):
        self.target.symlink_to(self.victim)
        before = self.snapshot(self.victim)
        with self.assertRaises((OSError, ValueError)):
            self.copy()
        self.assertEqual(self.snapshot(self.victim), before)
        self.assertTrue(self.target.is_symlink())

    def test_create_rejects_symlinked_parent_before_creating_descendants(self):
        outside = self.root / 'outside'
        outside.mkdir(mode=0o750)
        link = self.protected / 'link'
        link.symlink_to(outside, target_is_directory=True)
        self.target = link / 'new' / 'secret'
        before = self.snapshot(outside)
        with self.assertRaises((OSError, ValueError)):
            self.copy()
        self.assertEqual(self.snapshot(outside), before)
        self.assertFalse((outside / 'new').exists())

    def test_folder_rejects_directory_symlink_without_changing_its_referent(self):
        outside = self.root / 'outside'
        outside.mkdir(mode=0o750)
        self.target.symlink_to(outside, target_is_directory=True)
        item = SimpleNamespace(path=str(self.target), action='C',
            delete_files=False, delete_folder=False, delete_sub_folders=False,
            hidden_folder=False)
        before = self.snapshot(outside)
        with self.assertRaises((OSError, ValueError)):
            Folder(item).act()
        self.assertEqual(self.snapshot(outside), before)

    def test_create_rejects_shared_inode_without_changing_other_link(self):
        os.link(self.victim, self.target)
        before = self.snapshot(self.victim)
        with self.assertRaises((OSError, ValueError)):
            self.copy()
        self.assertEqual(self.snapshot(self.victim), before)

    def test_leaf_swap_cannot_redirect_metadata_to_another_file(self):
        self.target.write_bytes(b'original managed inode')
        self.target.chmod(0o644)
        saved = self.protected / 'opened-inode'
        before = self.snapshot(self.victim)
        real_fchmod = os.fchmod

        def swap_then_chmod(fd, mode):
            self.target.rename(saved)
            self.target.symlink_to(self.victim)
            real_fchmod(fd, mode)

        with patch.object(secure_paths.os, 'fchmod',
                          side_effect=swap_then_chmod) as change:
            self.assertTrue(secure_paths.apply_secure_permissions(self.target))
        change.assert_called_once()
        self.assertEqual(self.snapshot(self.victim), before)
        self.assertEqual(stat.S_IMODE(saved.stat().st_mode), 0o600)

    @unittest.skipUnless(os.geteuid() == 0, 'real ownership regression requires root')
    def test_create_cannot_transfer_root_owned_referent_to_another_uid(self):
        try:
            account = self.real_getpwnam('nobody')
        except KeyError:
            self.skipTest('the nobody fixture account is unavailable')
        self.target.symlink_to(self.victim)
        before = self.snapshot(self.victim)
        with patch.object(secure_paths.pwd, 'getpwnam',
                          return_value=SimpleNamespace(pw_uid=account.pw_uid)), \
                patch.object(secure_paths.grp, 'getgrnam',
                             return_value=SimpleNamespace(gr_gid=account.pw_gid)):
            with self.assertRaises((OSError, ValueError)):
                self.copy()
        self.assertEqual(self.snapshot(self.victim), before)
        self.assertEqual(self.victim.stat().st_uid, 0)


class SecurePathCompatibilityTests(unittest.TestCase):
    def test_module_annotations_keep_the_python39_import_contract(self):
        path = Path(secure_paths.__file__)
        source = path.read_text()
        code = compile(source, str(path), 'exec', dont_inherit=True)
        if code.co_flags & __future__.annotations.compiler_flag:
            return
        # A syntax-only 3.9 parse accepts '|': it is eager evaluation of
        # type.__or__ that fails on 3.9. Guard that unsupported class annotation.
        cls = next(node for node in ast.parse(source).body
                   if isinstance(node, ast.ClassDef)
                   and node.name == 'SecureDirectory')
        for field in cls.body:
            if isinstance(field, ast.AnnAssign):
                self.assertFalse(any(
                    isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr)
                    for node in ast.walk(field.annotation)),
                    'Python 3.9 requires postponed or compatible annotations')
