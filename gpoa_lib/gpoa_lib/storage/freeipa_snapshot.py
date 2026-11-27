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

"""Verify version and file inventory before reusing a FreeIPA SYSVOL cache."""

import configparser
from hashlib import sha256
import json
from pathlib import Path
import stat


def verify_gpt_version(directory, expected):
    root = Path(directory)
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError('Invalid FreeIPA SYSVOL directory')
    candidates = [path for path in root.iterdir() if path.name.casefold() == 'gpt.ini']
    if len(candidates) != 1 or not stat.S_ISREG(candidates[0].lstat().st_mode):
        raise ValueError('Missing or ambiguous FreeIPA GPT.INI')
    with candidates[0].open('rb') as stream:
        data = stream.read(65537)
    if len(data) > 65536:
        raise ValueError('Oversized FreeIPA GPT.INI')
    parser = configparser.ConfigParser(interpolation=None)
    try:
        encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
        parser.read_string(data.decode(encoding))
        version = parser.getint('General', 'Version')
    except (configparser.Error, ValueError) as exc:
        raise ValueError('Invalid FreeIPA GPT.INI version') from exc
    if not 0 <= version <= 0xffffffff or version != expected:
        raise ValueError('FreeIPA SYSVOL GPT version does not match the policy chain')


def _inventory(root):
    files = {}
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            mode = path.lstat().st_mode
            name = path.relative_to(root).as_posix()
            if stat.S_ISDIR(mode):
                files[name] = None
                pending.append(path)
            elif stat.S_ISREG(mode):
                digest = sha256()
                with path.open('rb') as stream:
                    for block in iter(lambda: stream.read(128 * 1024), b''):
                        digest.update(block)
                files[name] = digest.hexdigest()
            else:
                raise ValueError('Invalid file type in FreeIPA SYSVOL snapshot')
    return files


def record_snapshot(directory, version):
    path = Path(directory)
    (path.parent / 'manifest.json').write_text(
        json.dumps([version, _inventory(path)]), encoding='utf-8')


def reusable_snapshot(directory, version):
    path = Path(directory)
    try:
        if (not path.is_absolute() or not path.parent.name.startswith('.snapshot-') or
                path.resolve() != path):
            return False
        verify_gpt_version(path, version)
        manifest = path.parent / 'manifest.json'
        if not stat.S_ISREG(manifest.lstat().st_mode):
            return False
        return json.loads(manifest.read_text(encoding='utf-8')) == [version, _inventory(path)]
    except (OSError, ValueError, RuntimeError):
        return False
