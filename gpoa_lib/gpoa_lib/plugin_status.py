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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

"""Typed compliance reports, separate from application outcomes.

Wire limits apply to compact UTF-8 JSON (ensure_ascii=False, no whitespace).
The complete envelope counts towards size and nesting; its root is depth 0.
Only built-in JSON value types are accepted, without coercion or copy hooks.
Facts must be chosen safely by the checker: schema validation is not a secret
redactor. These models do not execute checks or prove requested-key coverage.
"""

from dataclasses import dataclass, field
import json
import math

from .storage.policy_source import normalize_path


STATUS_COMPLIANT = 'compliant'
STATUS_NON_COMPLIANT = 'non_compliant'
STATUS_PARTIAL = 'partial'
STATUS_ERROR = 'error'
STATUS_NOT_IMPLEMENTED = 'not_implemented'
SCHEMA_VERSION = 1
MAX_REPORT_BYTES = 1024 * 1024
MAX_REPORT_DEPTH = 32
_STATUSES = frozenset((STATUS_COMPLIANT, STATUS_NON_COMPLIANT, STATUS_PARTIAL,
                       STATUS_ERROR, STATUS_NOT_IMPLEMENTED))
_ITEM_FIELDS = frozenset(('key', 'status', 'detail', 'data'))
_REPORT_FIELDS = frozenset(('schema_version', 'name', 'status', 'items', 'detail', 'metadata'))


def _validate_verdict(status, detail):
    if type(status) is not str or status not in _STATUSES:
        raise ValueError('Invalid compliance status')
    if type(detail) is not str:
        raise ValueError('A verdict reason must be text')
    if len(detail) > MAX_REPORT_BYTES:
        raise ValueError('Status payload exceeds the byte limit')
    if status != STATUS_COMPLIANT and not detail.strip():
        raise ValueError('A non-compliant verdict requires a text reason')


def _validate_fields(payload, fields):
    if type(payload) is not dict or payload.keys() != fields:
        raise ValueError('Status payload does not match the schema fields')


class _JSONCopy:
    """Detach JSON values while charging their compact UTF-8 wire size."""

    def __init__(self):
        self.remaining = MAX_REPORT_BYTES
        self.ancestors = set()

    def spend(self, size):
        if size > self.remaining:
            raise ValueError('Status payload exceeds the byte limit')
        self.remaining -= size

    def copy(self, value, depth=0):
        if depth > MAX_REPORT_DEPTH:
            raise ValueError('Status payload exceeds the nesting limit')
        kind = type(value)
        if value is None:
            self.spend(4)
        elif kind is bool:
            self.spend(4 if value else 5)
        elif kind in (str, int, float):
            if kind is str and len(value) > self.remaining:
                raise ValueError('Status payload exceeds the byte limit')
            if kind is int and value.bit_length() > self.remaining * 4:
                raise ValueError('Status payload exceeds the byte limit')
            if kind is float and not math.isfinite(value):
                raise ValueError('Status facts must contain only finite JSON values')
            try:
                encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
            except (ValueError, UnicodeError, OverflowError):
                raise ValueError('Status value cannot be encoded as JSON') from None
            self.spend(len(encoded))
        elif kind in (dict, list):
            identity = id(value)
            if identity in self.ancestors:
                raise ValueError('Status facts must not contain cycles')
            self.spend(2 + max(0, len(value) - 1) + (len(value) if kind is dict else 0))
            self.ancestors.add(identity)
            try:
                if kind is list:
                    return [self.copy(item, depth + 1) for item in value]
                result = {}
                for key, item in value.items():
                    if type(key) is not str:
                        raise ValueError('Status fact keys must be strings')
                    result[self.copy(key, depth + 1)] = self.copy(item, depth + 1)
                return result
            finally:
                self.ancestors.remove(identity)
        else:
            raise ValueError('Status facts must contain only finite JSON values')
        return value


def _copy_json(value):
    return _JSONCopy().copy(value)


@dataclass(frozen=True)
class PluginStatusItem:
    """Observation verdict for one full logical registry value path."""

    key: str
    status: str
    detail: str = field(default='', repr=False)
    data: dict = field(default_factory=dict, repr=False)

    def __post_init__(self):
        _validate_verdict(self.status, self.detail)
        if type(self.key) is not str:
            raise ValueError('A status item requires a full registry value path')
        if len(self.key) > MAX_REPORT_BYTES:
            raise ValueError('Status payload exceeds the byte limit')
        key = normalize_path(self.key)
        if '/' not in key:
            raise ValueError('A status item requires a full registry value path')
        if type(self.data) is not dict:
            raise ValueError('Status item facts must be a dictionary')
        object.__setattr__(self, 'key', key)
        object.__setattr__(self, 'data', self.to_dict()['data'])

    def _payload(self):
        return {'key': self.key, 'status': self.status, 'detail': self.detail, 'data': self.data}

    def to_dict(self):
        return _copy_json(self._payload())

    @classmethod
    def from_dict(cls, payload):
        _validate_fields(payload, _ITEM_FIELDS)
        return cls(**_copy_json(payload))


@dataclass(frozen=True)
class PluginStatusResult:
    """A versioned compliance report; it does not describe application.

    Items are stored as a tuple. Facts and metadata are detached JSON
    dictionaries and are revalidated when serialized. This model validates
    representation, not requested-key coverage or actual OS compliance.
    """

    name: str
    status: str
    items: tuple = field(default_factory=tuple, repr=False)
    detail: str = field(default='', repr=False)
    metadata: dict = field(default_factory=dict, repr=False)
    schema_version: int = SCHEMA_VERSION

    def __post_init__(self):
        _validate_verdict(self.status, self.detail)
        if type(self.name) is not str:
            raise ValueError('A status report requires a nonempty plugin name')
        if len(self.name) > MAX_REPORT_BYTES:
            raise ValueError('Status payload exceeds the byte limit')
        if (not self.name.strip() or
                any(char in self.name for char in '\x00\r\n')):
            raise ValueError('A status report requires a nonempty plugin name')
        if type(self.schema_version) is not int or self.schema_version != SCHEMA_VERSION:
            raise ValueError('Unsupported status report schema version')
        if type(self.items) not in (list, tuple):
            raise ValueError('Status report items must be PluginStatusItem values')
        if type(self.metadata) is not dict:
            raise ValueError('Status report metadata must be a dictionary')
        payload = self.to_dict()
        if self.status not in (STATUS_ERROR, STATUS_NOT_IMPLEMENTED) and not payload['items']:
            raise ValueError('A compliance verdict requires nonempty status items')
        if self.status == STATUS_COMPLIANT and any(
                item['status'] != STATUS_COMPLIANT for item in payload['items']):
            raise ValueError('A compliant report must contain only compliant items')
        object.__setattr__(self, 'items', tuple(
            PluginStatusItem.from_dict(item) for item in payload['items']))
        object.__setattr__(self, 'metadata', payload['metadata'])

    @property
    def is_compliant(self):
        """True only for a valid, nonempty report containing compliant items."""
        if self.status != STATUS_COMPLIANT or not self.items:
            return False
        try:
            self.to_dict()
        except ValueError:
            return False
        return all(item.status == STATUS_COMPLIANT for item in self.items)

    def __bool__(self):
        return self.is_compliant

    def to_dict(self):
        copier = _JSONCopy()
        payload = copier.copy({'schema_version': self.schema_version, 'name': self.name,
                               'status': self.status, 'detail': self.detail,
                               'metadata': self.metadata})
        copier.spend(len(',"items":') + 2 + max(0, len(self.items) - 1))
        items = []
        for item in self.items:
            if type(item) is not PluginStatusItem:
                raise ValueError('Status report items must be PluginStatusItem values')
            items.append(copier.copy(item._payload(), depth=2))
        payload['items'] = items
        return payload

    @classmethod
    def from_dict(cls, payload):
        _validate_fields(payload, _REPORT_FIELDS)
        if type(payload['items']) is not list:
            raise ValueError('Serialized status items must be a list')
        fields = _copy_json(payload)
        fields['items'] = [PluginStatusItem.from_dict(item) for item in fields['items']]
        return cls(**fields)
