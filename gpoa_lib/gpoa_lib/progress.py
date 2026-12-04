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

"""Optional SDK observations, independent of policy execution and transport."""

from dataclasses import dataclass
import inspect
import logging
from typing import Optional
import uuid

from .applier_result import (ApplierResult, STATUS_APPLIED, STATUS_PARTIAL,
                             STATUS_FAILED, STATUS_SKIPPED, STATUS_NOT_IMPLEMENTED)
from .batch_result import BatchApplyResult
from .result import Result


_LOG = logging.getLogger(__name__)
_REPORT_STATUSES = (STATUS_APPLIED, STATUS_PARTIAL, STATUS_FAILED,
                    STATUS_SKIPPED, STATUS_NOT_IMPLEMENTED)


@dataclass(frozen=True)
class ProgressEvent:
    """Detached facts about an SDK call; completion is not proof of success."""

    operation_id: str
    sequence: int
    kind: str
    handler: Optional[str] = None
    completed: int = 0
    total: Optional[int] = None
    ok: Optional[bool] = None
    status: Optional[str] = None
    unit: str = 'handlers'
    schema_version: int = 1

    def to_dict(self):
        return {'schema_version': self.schema_version,
                'operation_id': self.operation_id, 'sequence': self.sequence,
                'kind': self.kind, 'handler': self.handler,
                'completed': self.completed, 'total': self.total,
                'unit': self.unit, 'ok': self.ok, 'status': self.status}


class _ProgressEmitter:
    """One caller-owned observer, never stored on runners, plugins or workers."""

    def __init__(self, callback):
        call = getattr(type(callback), '__call__', None)
        if (not callable(callback) or inspect.iscoroutinefunction(callback) or
                inspect.isasyncgenfunction(callback) or
                inspect.iscoroutinefunction(call) or inspect.isasyncgenfunction(call)):
            raise TypeError('progress must be a synchronous callable or None')
        self._callback = callback
        self._operation_id = None
        self._sequence = 0
        self._completed = 0
        self._total = None

    def emit(self, kind, handler=None, result=None):
        if self._callback is None:
            return
        try:
            if self._operation_id is None:
                self._operation_id = uuid.uuid4().hex
            self._sequence += 1
            ok, status = None, None
            if isinstance(result, Result):
                ok = result.ok if type(result.ok) is bool else None
                if isinstance(result.data, (ApplierResult, BatchApplyResult)):
                    reported = result.data.status
                    if type(reported) is str and reported in _REPORT_STATUSES:
                        status = reported
            event = ProgressEvent(self._operation_id, self._sequence, kind,
                                  handler, self._completed, self._total, ok, status)
            returned = self._callback(event)
            if inspect.isawaitable(returned) or inspect.isasyncgen(returned):
                if inspect.iscoroutine(returned):
                    returned.close()
                raise TypeError('progress callbacks cannot return asynchronous work')
        except (Exception, SystemExit):
            # An observer cannot turn an already-applied setting into a failure.
            # Do not expose callback/exception text or use an API output stream.
            self._callback = None
            try:
                _LOG.debug('SDK progress callback disabled for this call')
            except (Exception, SystemExit):
                pass

    def plan_ready(self, total):
        self._total = total
        self.emit('plan_ready')

    def handler_started(self, name):
        if self._total is None:
            self._total = 1
        self.emit('handler_started', name)

    def handler_finished(self, name, result):
        self._completed += 1
        self.emit('handler_finished', name, result)
