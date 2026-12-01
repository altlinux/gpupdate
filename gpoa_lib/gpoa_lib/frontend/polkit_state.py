# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

"""Own generated Polkit outputs, without claiming their pre-installation history."""

import hashlib
import os
from pathlib import Path
import re

from ..storage.managed_scope import assignment_context
from ..storage.policy_publication import _read
from ..storage.resource_state import ResourceStateStore, StateUnavailable
from ..util.atomic_files import publish_files


def _namespace(storage):
    uid = storage.uid
    return 'polkit-machine' if uid is None else 'polkit-user-' + str(uid)


def _records(store, namespace):
    records = store.records(namespace)
    for record in records.values():
        if (set(record) - {'digest', 'pending', 'source'} or
                record.get('source') not in ('local', 'domain') or 'digest' not in record or
                any(value is not None and (type(value) is not str or not re.fullmatch('[a-f0-9]{64}', value))
                    for field, value in record.items() if field != 'source')):
            raise StateUnavailable('Invalid Polkit ownership record')
    return records


def polkit_required(storage, current):
    store, namespace = ResourceStateStore(), _namespace(storage)
    try:
        records = _records(store, namespace)
    except StateUnavailable:
        if os.geteuid() == 0:
            raise
        return current  # Unprivileged User execution has no Polkit writer.
    source, complete = assignment_context(storage._managed_data)
    if current and source == 'domain' and complete and os.geteuid() == 0:
        for resource, record in records.items():
            if record['source'] != 'domain':
                store.put(namespace, resource, dict(record, source='domain'))
    return current or any(record['digest'] is not None or 'pending' in record for record in records.values())


def has_local_polkit(uid):
    namespace = 'polkit-machine' if uid is None else 'polkit-user-' + str(uid)
    return any(record['source'] == 'local' and (record['digest'] is not None or 'pending' in record)
               for record in _records(ResourceStateStore(), namespace).values())


def recover_polkit_ownership(managed, uid):
    from types import SimpleNamespace
    from ..handler_catalog import builtin_handlers
    from ..storage.managed_scope import assignment_paths
    from ..storage.policy_source import within_branch

    paths = assignment_paths(managed, required=True)
    current = any(within_branch(path, branch) for path in paths
                  for branch in builtin_handlers()['polkit'].branches)
    polkit_required(SimpleNamespace(uid=uid, _managed_data=managed), current)


def publish_polkit(storage, policy):
    if vars(storage).get('_scope') is None:
        policy.generate()
        return
    store, namespace = ResourceStateStore(), _namespace(storage)
    record = _records(store, namespace).get(policy.template_name)
    source, complete = assignment_context(storage._managed_data)
    if record and record['source'] == 'domain' and not complete:
        return  # A local fragment cannot reconstruct or withdraw a domain rule file.
    desired = policy.render()
    if desired is None and (record is None or record.get('digest') is None and 'pending' not in record):
        return  # Never clean an unknown legacy or administrator-owned output.
    path = Path(policy.outfile)
    before = _read(path)
    digest = lambda content: None if content is None else hashlib.sha256(content).hexdigest()
    if record and digest(before) not in {record['digest'], record.get('pending', record['digest'])}:
        raise StateUnavailable('Polkit output changed outside policy; file preserved')
    wanted = digest(desired)
    owner = 'domain' if record and record['source'] == 'domain' else source
    store.put(namespace, policy.template_name,
              {'digest': digest(before), 'pending': wanted, 'source': owner})
    publish_files({path: desired}, expected={path: before}, preserve_times=False)
    store.put(namespace, policy.template_name, {'digest': wanted, 'source': owner})
