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

"""Transport Windows machine Root assignments without interpreting certificates."""
from base64 import b64encode
import re


WINDOWS_CA_ROOT = 'Software/Policies/Microsoft/SystemCertificates/Root/Certificates'
WINDOWS_CA_TRANSPORT = 'Software/BaseALT/Policies/Certificates/WindowsRoots'
WINDOWS_CA_VALUE = 'Snapshot'
WINDOWS_CA_VERSION = '1'
WINDOWS_CA_UNSET = 'unset'
WINDOWS_CA_MAX_BLOB = 8192
WINDOWS_CA_MAX_ROWS = 128
WINDOWS_CA_MAX_TEXT = 384 * 1024
_MAPPING_SECTION = 'Software/BaseALT/Policies/GPUpdate'
_MAPPING_NAME = 'WindowsPoliciesMapping'
_THUMBPRINT = re.compile('[0-9a-f]{40}')
_REG_NONE, _REG_BINARY = 0, 3
_CERTIFICATES = 'software/policies/microsoft/systemcertificates'
_TRUST_RESTRICTIONS = tuple(_CERTIFICATES + suffix for suffix in (
    '/root', '/disallowed', '/trust/ctls'))


def _path(path):
    return '/'.join(part for part in path.replace('\\', '/').split('/') if part).casefold()


def _under(path, branch):
    return path == branch or path.startswith(branch + '/')


def reserved_windows_ca_key(path):
    """A Registry.pol row (or lock) cannot supply the client's transport."""
    path = _path(path)
    while path.split('/', 1)[0] in ('source', 'previous', 'locks') and '/' in path:
        path = path.split('/', 1)[1]
    branch = WINDOWS_CA_TRANSPORT.casefold()
    return _under(path, branch)


def without_windows_ca_snapshot(data):
    return {path: fields for path, fields in data.items() if not reserved_windows_ca_key(path)}


def collect_windows_ca(entry, rows):
    """Recognize the exact Windows certificate registry representation."""
    path = _path(entry.keyname)
    empty = entry.type == _REG_NONE and not entry.valuename and entry.data in (None, b'')
    root = WINDOWS_CA_ROOT.casefold()
    if not _under(path, root):
        if not empty and (any(_under(path, branch) for branch in _TRUST_RESTRICTIONS) or
                          path == _CERTIFICATES and entry.valuename.startswith('**')):
            rows[:] = ['restricted']
        # Leave the existing projection of other stores untouched.
        return False
    if rows == ['restricted']:
        return True
    name = entry.valuename.casefold()
    if name.startswith('**'):
        rows[:] = ['restricted']  # Cannot emulate cross-GPO deletion directives.
        return True
    thumbprint = path.removeprefix(root + '/') if path != root else ''
    if empty and (not thumbprint or _THUMBPRINT.fullmatch(thumbprint)):
        return True  # Windows emits empty REG_NONE keys for certificate stores.
    if len(rows) > WINDOWS_CA_MAX_ROWS:
        return True
    if not _THUMBPRINT.fullmatch(thumbprint):
        thumbprint = ''
    if (thumbprint and name == 'blob' and entry.type == _REG_BINARY and
            type(entry.data) is bytes and 0 < len(entry.data) <= WINDOWS_CA_MAX_BLOB):
        value = b64encode(entry.data).decode('ascii')
    else:
        value = ''
    rows.append((thumbprint, value))
    return True


def stage_windows_cas(target, origin, rows):
    """Keep each GPO's rows, even when another GPO has the same thumbprint."""
    if not rows:
        return
    data = target.setdefault(WINDOWS_CA_TRANSPORT, {})
    pending = data.setdefault(WINDOWS_CA_VALUE, [])
    if pending in (['invalid'], ['restricted']):
        return
    if rows == ['restricted']:
        data[WINDOWS_CA_VALUE] = rows
        return
    same_origin = [(key, value) for owner, key, value in
                   zip(pending[::3], pending[1::3], pending[2::3]) if owner == origin]
    if same_origin == rows:
        return  # The same GPO can be linked at more than one level.
    if (origin is None or len(pending) // 3 + len(rows) > WINDOWS_CA_MAX_ROWS or
            same_origin or
            sum(map(len, pending)) + sum(len(origin) + len(k) + len(v) for k, v in rows)
            > WINDOWS_CA_MAX_TEXT):
        data[WINDOWS_CA_VALUE] = ['invalid']
        return
    for thumbprint, value in rows:
        pending.extend((origin, thumbprint, value))


def _mapping_values(data):
    return [value for section, fields in data.items()
            if _path(section) == _MAPPING_SECTION.casefold() and isinstance(fields, dict)
            for key, value in fields.items() if key.casefold() == _MAPPING_NAME.casefold()]


def _mapping_state(data, *, expected=False):
    values = _mapping_values(data)
    if not values:
        return 'invalid-mapping' if expected else WINDOWS_CA_UNSET
    if len(values) != 1 or type(values[0]) is not int or values[0] not in (0, 1):
        return 'invalid-mapping'
    return str(values[0])


def publish_windows_ca_snapshot(data, *, complete_machine):
    """Publish one atomic, versioned array, including for authoritative absence."""
    fields = data.get(WINDOWS_CA_TRANSPORT, {})
    result = without_windows_ca_snapshot(data)
    if complete_machine:
        pending = fields.get(WINDOWS_CA_VALUE, [])
        snapshot = [WINDOWS_CA_VERSION, _mapping_state(data), *pending]
        result[WINDOWS_CA_TRANSPORT] = {WINDOWS_CA_VALUE: snapshot}
    return result


def project_windows_ca_snapshot(managed, effective):
    """Detect native-layer hiding/replacement before adapting the effective flag."""
    expected = managed.get(WINDOWS_CA_TRANSPORT)
    paths = [path for path in effective if reserved_windows_ca_key(path)]
    actual = [effective[path] for path in paths if _path(path) == WINDOWS_CA_TRANSPORT.casefold()]
    if expected is None and not actual:
        return
    for path in paths:
        del effective[path]
    snapshot = ['invalid']
    if (isinstance(expected, dict) and set(expected) == {WINDOWS_CA_VALUE}
            and actual == [expected] and len(paths) == 1):
        values = expected[WINDOWS_CA_VALUE]
        if (isinstance(values, list) and len(values) >= 2 and
                values[0] == WINDOWS_CA_VERSION and
                values[1] in (WINDOWS_CA_UNSET, '0', '1', 'invalid-mapping')):
            state = (values[1] if values[1] == 'invalid-mapping' else
                     _mapping_state(effective, expected=values[1] != WINDOWS_CA_UNSET))
            snapshot = [values[0], state, *values[2:]]
    effective[WINDOWS_CA_TRANSPORT] = {WINDOWS_CA_VALUE: snapshot}
