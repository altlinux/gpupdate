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

"""Bounded, import-free inspection of installed Python plugin entrypoints."""

from dataclasses import dataclass
import os
from pathlib import Path
import stat

from .plugin_inspection import inspect_plugin


MAX_PLUGIN_BYTES = 1024 * 1024
MAX_PLUGINS = 256


@dataclass(frozen=True)
class PluginScan:
    descriptions: tuple = ()
    errors: tuple = ()


def trusted_file(path, *, directory=False):
    info = Path(path).lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (not expected(info.st_mode) or info.st_mode & 0o022 or
            info.st_uid not in (0, os.geteuid())):
        raise ValueError('Untrusted plugin installation: ' + str(path))


def scan_plugins(directory, *, exclude_modules=()):
    directory = Path(directory)
    try:
        trusted_file(directory, directory=True)
    except FileNotFoundError:
        return PluginScan()
    paths = []
    for path in directory.iterdir():
        if path.stem in exclude_modules:
            continue
        if path.suffix == '.py' and path.name != '__init__.py':
            paths.append(path)
            if len(paths) > MAX_PLUGINS:
                raise ValueError('Too many plugin entrypoints')
    descriptions, errors = [], []
    for path in sorted(paths):
        try:
            trusted_file(path)
            with path.open('rb') as stream:
                source = stream.read(MAX_PLUGIN_BYTES + 1)
            if len(source) > MAX_PLUGIN_BYTES:
                raise ValueError('Plugin source exceeds the inspection limit')
            description = inspect_plugin(source, path.stem)
            if description is not None:
                descriptions.append(description)
        except (OSError, ValueError, TypeError, SyntaxError,
                RecursionError) as exc:
            errors.append({'module': path.stem,
                           'error': '{}: {}'.format(type(exc).__name__, exc)})
    return PluginScan(tuple(descriptions), tuple(errors))
