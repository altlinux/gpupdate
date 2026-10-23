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
redactor. Models validate representation; aggregate_status enforces exact key
coverage. Neither layer executes checks or proves actual OS compliance.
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


_STATUS_REASONS = {
    STATUS_COMPLIANT: '',
    STATUS_NON_COMPLIANT: 'Selected settings do not match observed state',
    STATUS_PARTIAL: 'Selected settings contain matching and mismatching observations',
    STATUS_ERROR: 'Some selected settings could not be checked',
    STATUS_NOT_IMPLEMENTED: 'Some selected settings are not supported by the checker',
}


def _selected_status_keys(keys):
    if type(keys) not in (list, tuple) or not keys:
        raise ValueError('Status selection must be a nonempty list of exact keys')
    copier = _JSONCopy()
    copier.spend(2 + max(0, len(keys) - 1))
    selected = []
    seen = set()
    for key in keys:
        if type(key) is not str:
            raise ValueError('Status selection requires registry value paths')
        copier.copy(key, depth=1)
        key = normalize_path(key)
        if '/' not in key or key.casefold() in seen:
            raise ValueError('Status selection requires distinct registry value paths')
        selected.append(key)
        seen.add(key.casefold())
    return selected


def aggregate_status(name, keys, items, *, status=None, detail='', metadata=None):
    """Aggregate observations for one exact, nonempty selected-key set.

    ``name`` follows PluginStatusResult's identity validation. ``keys`` and
    ``items`` accept built-in lists or tuples; items must be typed observations.
    Keys are matched case-insensitively and returned in selection order with
    its normalized spelling. Caller-owned containers and facts are detached.

    The optional ``status`` is a checker claim, not an override. Missing,
    duplicate, foreign or invalid results and contradictory claims give error.
    Keep unambiguous selected observations, but omit foreign/ambiguous facts
    and report-level extras from contract errors. Empty error/not_implemented
    reports expand to per-key failures when the selection is known.

    Error dominates unsupported; partial means a fully checked mixture, never
    missing coverage. Limits apply to the complete report. If no bounded
    per-key report can be represented, return an overall error without items.
    This function neither reads policy/OS state nor invokes a plugin.
    """
    try:
        selected = _selected_status_keys(keys)
    except ValueError:
        return PluginStatusResult(name, STATUS_ERROR, detail='Invalid selected status keys')
    invalid_detail = type(detail) is not str
    if invalid_detail:
        detail = ''
    observed = {}
    duplicates = set()
    selected_identities = {key.casefold() for key in selected}
    foreign = False
    invalid = type(items) not in (list, tuple)
    if invalid:
        items = ()
    if len(items) >= MAX_REPORT_BYTES:
        # Array separators alone already exceed the complete wire budget.
        return PluginStatusResult(name, STATUS_ERROR,
                                  detail='Status result collection exceeds the supported limits')
    fallback = (status if not invalid and not items and type(status) is str
                and status in (STATUS_ERROR, STATUS_NOT_IMPLEMENTED) else None)
    for item in items:
        if type(item) is not PluginStatusItem:
            invalid = True
            continue
        identity = item.key.casefold()
        if identity not in selected_identities:
            foreign = True
            continue
        if identity in observed:
            duplicates.add(identity)
        else:
            observed[identity] = item
    ordered = []
    copier = _JSONCopy()
    for key in selected:
        identity = key.casefold()
        item = observed.get(identity)
        if identity in duplicates:
            ordered.append({'key': key, 'status': STATUS_ERROR,
                            'detail': 'Duplicate status results for the selected key', 'data': {}})
        elif item is None:
            missing_status = fallback or STATUS_ERROR
            missing_detail = ((detail or _STATUS_REASONS[missing_status]) if fallback else
                              'No status result for the selected key')
            ordered.append({'key': key, 'status': missing_status,
                            'detail': missing_detail, 'data': {}})
        else:
            try:
                validated = PluginStatusItem.from_dict(copier.copy(item._payload(), depth=2))
            except ValueError:
                invalid = True
                ordered.append({'key': key, 'status': STATUS_ERROR,
                                'detail': 'Invalid status item for the selected key', 'data': {}})
            else:
                ordered.append(dict(validated._payload(), key=key))
    statuses = {item['status'] for item in ordered}
    if invalid_detail or invalid or foreign or STATUS_ERROR in statuses:
        overall = STATUS_ERROR
    elif STATUS_NOT_IMPLEMENTED in statuses:
        overall = STATUS_NOT_IMPLEMENTED
    elif STATUS_PARTIAL in statuses or len(statuses) > 1:
        overall = STATUS_PARTIAL
    elif STATUS_NON_COMPLIANT in statuses:
        overall = STATUS_NON_COMPLIANT
    else:
        overall = STATUS_COMPLIANT
    missing = fallback is None and len(observed) != len(selected)
    coverage_error = invalid_detail or invalid or foreign or bool(duplicates) or missing
    if invalid_detail:
        reason = 'Status report detail must be text'
    elif invalid:
        reason = 'Status report contains invalid items'
    elif foreign:
        reason = 'Status report contains results for unselected keys'
    elif duplicates:
        reason = 'Status report contains duplicate results for selected keys'
    elif missing:
        reason = 'Status report is missing results for selected keys'
    else:
        reason = detail or _STATUS_REASONS[overall]
    if status is not None and (type(status) is not str or status != overall):
        overall = STATUS_ERROR
        if not coverage_error:
            reason = 'Overall status contradicts the selected-key verdicts'
        coverage_error = True
    payload = {
        'schema_version': SCHEMA_VERSION, 'name': name, 'status': overall,
        'items': ordered, 'detail': reason, 'metadata': {} if metadata is None else metadata,
    }
    if coverage_error:
        payload['metadata'] = {}
    try:
        return PluginStatusResult.from_dict(payload)
    except ValueError:
        payload.update(status=STATUS_ERROR, detail='Invalid or oversized status report', metadata={})
        try:
            return PluginStatusResult.from_dict(payload)
        except ValueError:
            return PluginStatusResult(name, STATUS_ERROR,
                                      detail='Status report exceeds the supported limits')
