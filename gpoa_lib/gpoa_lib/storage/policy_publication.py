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

"""Compile a dconf policy snapshot before replacing any live file."""

import io
from pathlib import Path
import stat
import subprocess
import tempfile

from .dconf_registry import _policy_lock_path, _write_policy_locks
from ..util.atomic_files import publish_files
from ..util.ini_writer import write_ini_sections


def _read(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Policy input must be a regular file')
    return path.read_bytes()


def _fragments(directory):
    fragments = {}
    for parent in (directory, directory / 'locks'):
        try:
            info = parent.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError('Policy source must be a directory')
        for source in parent.iterdir():
            if source.name.startswith('.') or source == directory / 'locks':
                continue
            content = _read(source)
            if content is None:
                raise RuntimeError('Policy source disappeared during compilation')
            fragments[source] = content
    return fragments


def publish_policy(ini, data, *, append=False):
    directory = ini.parent
    locks = _policy_lock_path(ini)
    original = _fragments(directory)
    ini_text, lock_text = io.StringIO(), io.StringIO()
    write_ini_sections(ini_text, data)
    _write_policy_locks(lock_text, data)
    prefix = original.get(ini, b'') if append else b''
    contents = {ini: prefix + ini_text.getvalue().encode(), locks: lock_text.getvalue().encode()}
    files, expected = _prepare_policy(directory, original, contents)
    publish_files(files, expected=expected, preserve_times=False)
    from .policy_snapshot import PolicySnapshot
    database = directory.with_name(directory.name.removesuffix('.d'))
    return PolicySnapshot.from_content(database, files[database])


def prepare_policy_fragment(fragment, content, previous):
    """Prepare a change to a single source/lock fragment, without publishing."""
    directory = fragment.parent.parent
    original = _fragments(directory)
    if original.get(fragment) != previous:
        raise RuntimeError('Policy lock source changed during preparation')
    return _prepare_policy(directory, original, {fragment: content})


def _prepare_policy(directory, original, contents):
    if not directory.name.endswith('.d'):
        raise ValueError('Policy source directory must end in .d')
    database = directory.with_name(directory.name.removesuffix('.d'))
    original_db = _read(database)
    with tempfile.TemporaryDirectory(prefix='.gpupdate-compile-', dir=directory.parent) as temporary:
        stage = Path(temporary)
        inputs = stage / 'input'
        (inputs / 'locks').mkdir(parents=True)
        for path, content in (original | contents).items():
            (inputs / path.relative_to(directory)).write_bytes(content)
        compiled = stage / 'compiled'
        result = subprocess.run(['/usr/bin/dconf', 'compile', str(compiled), str(inputs)],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        if result.returncode or result.stderr:
            raise RuntimeError('dconf policy compilation failed or reported diagnostics')
        binary = compiled.read_bytes()
    if _fragments(directory) != original:
        raise RuntimeError('Policy sources changed during compilation')
    expected = original | {file: original.get(file) for file in contents} | {database: original_db}
    # Commit the binary last, after the matching source and lock files.
    return contents | {database: binary}, expected
