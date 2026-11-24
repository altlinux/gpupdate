#
# GPOA - GPO Applier for Linux
# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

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
