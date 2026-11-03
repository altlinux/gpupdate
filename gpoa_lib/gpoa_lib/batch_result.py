#
# GPOA - GPO Applier for Linux
# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

"""Application batches retain handler reports without inventing key verdicts."""

from dataclasses import dataclass, field

from .applier_result import ApplierResult
from .result import Result


@dataclass
class HandlerApplyResult:
    name: str
    keys: tuple
    result: Result

    def to_dict(self):
        return {'name': self.name, 'keys': list(self.keys),
                'ok': bool(self.result), 'error': self.result.error,
                'report': self.result.data.to_dict()
                if isinstance(self.result.data, ApplierResult) else None}


@dataclass
class BatchApplyResult:
    keys: tuple
    routes: dict = field(default_factory=dict)
    results: tuple = ()
    errors: dict = field(default_factory=dict)

    @property
    def status(self):
        if self.errors or not self.keys or not self.results:
            return 'failed'
        covered = [key for group in self.results for key in group.keys]
        if (len(covered) != len(self.keys) or set(covered) != set(self.keys) or
                any(self.routes.get(key) != group.name
                    for group in self.results for key in group.keys)):
            return 'failed'
        if all(group.result and isinstance(group.result.data, ApplierResult)
               and group.result.data.status == 'applied'
               and not group.result.data.error
               and all(item.result == 'success'
                       for item in group.result.data.items)
               for group in self.results):
            return 'applied'
        statuses = {group.result.data.status for group in self.results
                    if isinstance(group.result.data, ApplierResult)}
        if any(group.result for group in self.results) or 'partial' in statuses:
            return 'partial'
        if statuses == {'not_implemented'}:
            return 'not_implemented'
        if statuses == {'skipped'}:
            return 'skipped'
        return 'failed'

    def __bool__(self):
        return self.status == 'applied'

    def to_dict(self):
        return {'status': self.status, 'keys': list(self.keys),
                'routes': dict(self.routes), 'errors': dict(self.errors),
                'results': [group.to_dict() for group in self.results]}
