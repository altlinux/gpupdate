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

"""Exercise verified GPT cache replacement without talking to a controller."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from util.samba_gpt import refresh_gpt_snapshots
from util.windows import smbcreds


class SambaGptSnapshotTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.cache = Path(temporary.name)
        self.lp = Mock()
        self.lp.cache_path.return_value = str(self.cache)
        self.creds = Mock()
        self.relative = Path('example.test/Policies/{FIXTURE}')
        self.samba = Mock()
        self.samba.cache_gpo_dir.side_effect = self.download
        self.version = 17
        self.registry = b'fixture'

    def refresh(self, cached=None, *, relative=None):
        relative = relative or self.relative
        paths = refresh_gpt_snapshots(self.samba, 'dc.example.test', self.lp,
                                      self.creds, [(relative, 17, cached or {})])
        return Path(paths[relative, 17])

    def download(self, connection, cache, relative):
        gpt = Path(cache) / relative.upper()
        (gpt / 'MACHINE').mkdir(parents=True, exist_ok=True)
        (gpt / 'GPT.INI').write_text('[General]\nVersion={}\n'.format(self.version))
        if self.registry is not None:
            (gpt / 'MACHINE/REGISTRY.POL').write_bytes(self.registry)

    def test_same_version_requires_a_complete_verified_copy(self):
        old = self.cache / str(self.relative).upper()
        old.mkdir(parents=True)
        legacy = {'version': '17', 'correct_path': str(old)}
        snapshot = self.refresh(legacy)
        self.assertNotEqual(snapshot, old)
        cached = dict(legacy, correct_path=str(snapshot))
        self.assertEqual(self.refresh(cached), snapshot)
        self.assertEqual(self.samba.cache_gpo_dir.call_count, 1)
        (snapshot / 'MACHINE/REGISTRY.POL').unlink()
        recovered = self.refresh(cached)
        self.assertNotEqual(recovered, snapshot)
        self.assertEqual((recovered / 'MACHINE/REGISTRY.POL').read_bytes(), self.registry)

    def test_a_fresh_download_does_not_keep_removed_policy_files(self):
        old = self.refresh()
        self.registry = None
        new = self.refresh()
        self.assertFalse((new / 'MACHINE/REGISTRY.POL').exists())
        self.assertTrue((old / 'MACHINE/REGISTRY.POL').exists())

    def test_mixed_refresh_failure_keeps_only_preexisting_snapshots(self):
        old = self.refresh()
        root = old.parents[len(self.relative.parts)]
        expected = set(root.iterdir())
        other = Path('example.test/Policies/{OTHER}')
        broken = Path('example.test/Policies/{BROKEN}')
        def download(connection, cache, relative):
            self.version = 16 if relative == str(broken) else 17
            self.download(connection, cache, relative)
        self.samba.cache_gpo_dir.side_effect = download
        with self.assertRaisesRegex(ValueError, 'version'):
            refresh_gpt_snapshots(self.samba, 'dc.example.test', self.lp, self.creds,
                                  [(other, 17, {}), (broken, 17, {})])
        self.assertEqual(set(root.iterdir()), expected)
        self.creds.set_smb_signing.assert_called_with(self.creds.get_smb_signing.return_value)

    def test_lists_in_the_same_pass_share_verified_paths(self):
        creds = smbcreds.__new__(smbcreds)
        creds.strict_policy_retrieval = True
        creds.lp, creds.creds = self.lp, self.creds
        creds._strict_cache = {}
        gpo = SimpleNamespace(file_sys_path=str(self.relative), version=17, name='fixture')
        self.samba.check_safe_path.side_effect = lambda path: path
        with patch('util.windows.samba_gp', self.samba):
            creds._refresh_gpos('dc.example.test', [gpo])
            first = creds.strict_gpt_path(gpo)
            creds._refresh_gpos('dc.example.test', [gpo, gpo])
            self.assertEqual(creds.strict_gpt_path(gpo), first)
        self.samba.cache_gpo_dir.assert_called_once()
