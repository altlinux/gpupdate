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

"""Keep complete Samba GPT downloads separate from its mutable cache."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile

from samba.credentials import SMB_SIGNING_REQUIRED
from samba.gpo import gpo_get_sysvol_gpt_version


class StaleGptError(ValueError):
    """The selected controller has not replicated the listed GPT version."""


def relative_gpt_path(samba_gp, path):
    relative = Path(samba_gp.check_safe_path(path))
    if relative.is_absolute() or len(relative.parts) < 2 or '..' in relative.parts:
        raise ValueError('Invalid SYSVOL policy path')
    return relative


def _inventory(root):
    entries = {}
    def visit(directory):
        for entry in directory.iterdir():
            mode = entry.lstat().st_mode
            name = entry.relative_to(root).as_posix()
            if stat.S_ISDIR(mode):
                entries[name] = None
                visit(entry)
            elif stat.S_ISREG(mode):
                digest = sha256()
                with entry.open('rb') as source:
                    for block in iter(lambda: source.read(128 * 1024), b''):
                        digest.update(block)
                entries[name] = digest.hexdigest()
            else:
                raise ValueError('Unexpected file type in SYSVOL snapshot')
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError('Missing SYSVOL snapshot directory')
    visit(root)
    return entries


def _reuse(root, relative, version, cached):
    if cached.get('version') != str(version) or not cached.get('correct_path'):
        return None
    path = Path(cached['correct_path'])
    try:
        parts = path.relative_to(root).parts
        if (len(parts) != len(relative.parts) + 1 or not parts[0].startswith('gpt-')
                or tuple(parts[1:]) != Path(str(relative).upper()).parts):
            return None
        snapshot = root / parts[0]
        # Reuse only our immutable copies, not the older in-place Samba cache.
        if path.resolve() != path:
            return None
        receipt = json.loads((snapshot / 'manifest.json').read_text(encoding='utf-8'))
        if receipt == [version, _inventory(path)]:
            return path
    except (OSError, ValueError):
        pass
    return None


def refresh_gpt_snapshots(samba_gp, server, lp, creds, requests):
    """Return paths only after every requested GPT has a complete snapshot."""
    root = Path(lp.cache_path('gpo_cache')).resolve() / '.gpupdate-snapshots'
    snapshots, created, connection = {}, [], None
    try:
        for relative, version, cached in requests:
            key = relative, version
            if key in snapshots:
                continue
            path = _reuse(root, relative, version, cached)
            if path is None:
                if connection is None:
                    old_signing = creds.get_smb_signing()
                    try:
                        creds.set_smb_signing(SMB_SIGNING_REQUIRED)
                        connection = samba_gp.libsmb.Conn(server, 'sysvol', lp=lp, creds=creds)
                    finally:
                        creds.set_smb_signing(old_signing)
                root.mkdir(parents=True, exist_ok=True)
                stage = Path(tempfile.mkdtemp(prefix='gpt-', dir=root))
                created.append(stage)
                samba_gp.cache_gpo_dir(connection, str(stage), str(relative))
                path = stage / str(relative).upper()
                if int(gpo_get_sysvol_gpt_version(str(path))[1]) != version:
                    raise StaleGptError('SYSVOL GPT version does not match the GPO list')
                receipt = [version, _inventory(path)]
                (stage / 'manifest.json').write_text(json.dumps(receipt), encoding='utf-8')
            snapshots[key] = str(path)
        return snapshots
    except Exception:
        for stage in created:
            shutil.rmtree(stage, ignore_errors=True)
        raise
