# GPOA - GPO Applier for Linux
# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

"""Publish a managed browser's apply/restore tasks without replacing neighbours."""

import json
from pathlib import Path

from .original_state import _browser_payload, _json_snapshot, BROWSERS
from ..util.atomic_files import publish_files


def publish_managed_browser(storage, handler, documents):
    """Return False for the standalone SDK's unchanged full-document contract."""
    lifecycle = None if storage is None else vars(storage).get('managed_lifecycle')
    if lifecycle is None:
        return False
    files, expected = {}, {}
    branch = BROWSERS[handler][1]
    removals = vars(storage).get('browser_removals', {}).get(handler, ())
    wrapped = handler in ('firefox', 'thunderbird')
    for filename, suffix, assignments in documents:
        prefix = ('browser:' + handler + suffix + ':').casefold()
        tasks = {resource[len(prefix):] for resource in lifecycle.current | lifecycle.restorations.keys()
                 if resource.startswith(prefix)}
        if not tasks:
            continue
        path = Path(filename)
        snapshot = _json_snapshot(path, handler)
        original = None if snapshot is None else bytes(snapshot.unpack())
        document = {} if original is None else json.loads(original)
        payload = {} if original is None else _browser_payload(original, handler)
        removed = {key[len(branch + suffix) + 1:] for key in removals
                   if key.rpartition('/')[0].casefold() == (branch + suffix).casefold()}
        if tasks != {key.casefold() for key in (*assignments, *removed)}:
            raise ValueError('Browser tasks were not completely prepared')
        for key in removed:
            payload.pop(key, None)
        payload.update(assignments)
        if wrapped:
            document['policies'] = payload
        else:
            document = payload
        files[path] = json.dumps(document, ensure_ascii=False, allow_nan=False).encode('utf-8')
        expected[path] = original
    publish_files(files, expected=expected, preserve_times=False)
    return True


def confirmed_browser_items(storage, handler):
    lifecycle = None if storage is None else vars(storage).get('managed_lifecycle')
    return [] if lifecycle is None else lifecycle.confirmed_items(handler)
