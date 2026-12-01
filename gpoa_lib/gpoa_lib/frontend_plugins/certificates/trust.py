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

"""Packaged policy validation and journaling for dedicated CA anchors."""
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
import subprocess
from tempfile import NamedTemporaryFile
from time import monotonic, sleep

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.x509.oid import ExtensionOID

from gpoa_lib.storage.windows_ca_policy import (WINDOWS_CA_MAX_ROWS, WINDOWS_CA_MAX_TEXT,
                                                WINDOWS_CA_TRANSPORT, WINDOWS_CA_VALUE,
                                                WINDOWS_CA_UNSET, WINDOWS_CA_VERSION)
from .windows_roots import THUMBPRINT, WindowsCAError, decode_certificate

BRANCH = 'Software/BaseALT/Policies/Certificates/TrustedCA'
RECORD_BRANCH = 'Software/BaseALT/Policies/Certificates/ByPolicy'
RECORD_VALUE = 'AnchorParameters'
MANIFEST_BRANCH = 'Software/BaseALT/Policies/Certificates/Transport'
MANIFEST_VALUE = 'Contributions'
ORIGIN = re.compile(r'(?:local|gpo-[0-9a-f]{64}-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\Z')
MAX_CONTRIBUTIONS = 512
NAMESPACE = 'certificates'
RESOURCE = 'system-ca-anchors'
KEY = re.compile(r'sha256-[0-9a-f]{64}\Z')
HASH = re.compile(r'[0-9a-f]{64}\Z')
PEM_CERT = re.compile(rb'-----BEGIN CERTIFICATE-----\s+([A-Za-z0-9+/=\s]+?)'
                      rb'-----END CERTIFICATE-----')
MAX_DER = 4096
MAX_ANCHORS = 32
MAX_TRANSITION_ANCHORS = MAX_ANCHORS * 2
_WINDOWS_ROOT_CONSTRAINTS = frozenset((
    ExtensionOID.EXTENDED_KEY_USAGE, ExtensionOID.NAME_CONSTRAINTS,
    ExtensionOID.POLICY_CONSTRAINTS, ExtensionOID.INHIBIT_ANY_POLICY,
    ExtensionOID.POLICY_MAPPINGS,
))


class TrustError(RuntimeError):
    """Fixed diagnostic suitable for a structured policy result."""


def _normalized(path):
    return path.replace('\\', '/').strip('/').casefold()


def policy_keys(data, branch=BRANCH):
    roots = (_normalized(branch), RECORD_BRANCH.casefold(), MANIFEST_BRANCH.casefold(),
             WINDOWS_CA_TRANSPORT.casefold())
    return [section + '/' + key for section, values in data.items()
            if any(_normalized(section) == root or _normalized(section).startswith(root + '/')
                   for root in roots) and isinstance(values, dict) for key in values]


def parse(data, branch=BRANCH):
    """Strict reader for callers that need every certificate to be valid."""
    desired, skipped = parse_policy(data, branch)
    if skipped:
        field, reason = skipped[0]
        raise TrustError(f'{field}: {reason}')
    return desired


def parse_policy(data, branch=BRANCH):
    desired, skipped, _ = read_policy(data, branch)
    return desired, skipped


def read_policy(data, branch=BRANCH):
    """Return wanted anchors, warnings and whether a Windows contribution exists.

    None in the third position means there is no authoritative Windows input.
    False can explicitly withdraw those anchors once all rows are validated.
    """
    native, skipped = _parse_native(data, branch)
    windows, windows_skipped = _parse_windows(data, branch)
    desired = native | (windows or {})
    if len(desired) > MAX_ANCHORS:
        raise TrustError('Too many CA anchors')
    return desired, skipped + windows_skipped, None if windows is None else bool(windows)


def _parse_native(data, branch):
    """Check the snapshot structure; report bad individual rows separately."""
    if not isinstance(data, dict):
        raise TrustError('Invalid CA policy')
    prefix = RECORD_BRANCH.casefold()
    records = [(path, values) for path, values in data.items()
               if (_normalized(path) == prefix or _normalized(path).startswith(prefix + '/'))]
    transport = MANIFEST_BRANCH.casefold()
    manifests = [(path, values) for path, values in data.items()
                 if _normalized(path) == transport or _normalized(path).startswith(transport + '/')]
    checked = {}
    if not records and not manifests:
        return _parse_flat(data, branch, checked)
    if (_normalized(branch) != BRANCH.casefold() or not 0 < len(records) <= MAX_CONTRIBUTIONS or
            len(manifests) != 1 or _normalized(manifests[0][0]) != transport):
        raise TrustError('Invalid CA contribution selection')
    fields = manifests[0][1]
    if not isinstance(fields, dict) or set(fields) != {MANIFEST_VALUE}:
        raise TrustError('Invalid CA contribution manifest')
    origins = fields[MANIFEST_VALUE]
    if (not isinstance(origins, (list, tuple)) or len(origins) != 1 + len(records) or origins[0] != '1' or
            any(type(origin) is not str or not ORIGIN.fullmatch(origin) for origin in origins[1:]) or
            len(set(origins[1:])) != len(records)):
        raise TrustError('Incomplete or invalid CA contribution manifest')
    desired, seen, skipped, rejected_rows = {}, set(), [], set()
    for path, values in records:
        origin = _normalized(path).removeprefix(prefix + '/')
        if not ORIGIN.fullmatch(origin) or origin in seen or not isinstance(values, dict):
            raise TrustError('Invalid CA contribution origin')
        seen.add(origin)
        label = 'Local Policy' if origin == 'local' else 'GPO ' + origin[-36:]
        if len(values) != 1:
            raise TrustError(label + ': invalid CA contribution record')
        key, pairs = next(iter(values.items()))
        if (key.casefold() != RECORD_VALUE.casefold() or not isinstance(pairs, (list, tuple)) or
                not 3 <= len(pairs) <= 1 + 2 * MAX_ANCHORS or len(pairs) % 2 != 1 or pairs[0] != '1' or
                any(type(value) is not str for value in pairs)):
            raise TrustError(label + ': invalid CA contribution record')
        rows = zip(pairs[1::2], pairs[2::2])
        skipped.extend(_merge_anchors(desired, rows, checked, label=label,
                                      rejected_rows=rejected_rows))
        if len(desired) > MAX_ANCHORS:
            raise TrustError('Too many CA anchors')
    if seen != set(origins[1:]):
        raise TrustError('CA contribution origins differ from the manifest')
    # During migration both views are written by the same SDK. A partial view
    # or a lock that hides part of either projection must not remove trust.
    flat, flat_skipped = _parse_flat(data, branch, checked, projection=True)
    from ...util.util import clean_data
    explained = rejected_rows | {(key, clean_data(value)) for key, value in rejected_rows}
    flat_rows = [(key.casefold(), value) for path, fields in data.items()
                 if _normalized(path) == _normalized(branch) and isinstance(fields, dict)
                 for key, value in fields.items()]
    # The legacy projection can sanitize a malformed value (e.g. remove an
    # embedded line break). Such a row must never supply an anchor on its own.
    explained_keys = {key for key, value in flat_rows if type(value) is str and (key, value) in explained}
    if (any(flat.get(key) != value and key not in explained_keys for key, value in desired.items()) or
            any((key not in desired or key not in flat) and
                (type(value) is not str or (key, value) not in explained) for key, value in flat_rows)):
        raise TrustError('CA contribution records differ from the effective CA list')
    return desired, skipped


def _parse_windows(data, branch):
    root = WINDOWS_CA_TRANSPORT.casefold()
    sections = [(path, fields) for path, fields in data.items()
                if _normalized(path) == root or _normalized(path).startswith(root + '/')]
    if not sections:
        return None, []
    if (len(sections) != 1 or _normalized(sections[0][0]) != root or
            _normalized(branch) != BRANCH.casefold()):
        raise TrustError('Invalid Windows CA snapshot selection')
    fields = sections[0][1]
    if not isinstance(fields, dict) or set(fields) != {WINDOWS_CA_VALUE}:
        raise TrustError('Invalid Windows CA snapshot')
    snapshot = fields[WINDOWS_CA_VALUE]
    if (not isinstance(snapshot, (list, tuple)) or not 2 <= len(snapshot) <= 2 + 3 * WINDOWS_CA_MAX_ROWS or
            snapshot[0] != WINDOWS_CA_VERSION or any(type(value) is not str for value in snapshot) or
            sum(map(len, snapshot[2:])) > WINDOWS_CA_MAX_TEXT):
        raise TrustError('Incomplete or invalid Windows CA snapshot; refresh machine policy')
    rows = list(snapshot[2:])
    if len(rows) % 3 and rows not in (['invalid'], ['restricted']):
        raise TrustError('Incomplete or invalid Windows CA contributions')
    if snapshot[1] in ('0', WINDOWS_CA_UNSET):
        return {}, []
    if snapshot[1] == 'invalid-mapping':
        return {}, ([('Windows GPO', 'WindowsPoliciesMapping must be an effective DWORD 0 or 1')]
                    if rows else [])
    if snapshot[1] != '1':
        raise TrustError('Invalid Windows CA snapshot mapping state')
    if rows == ['restricted']:
        return {}, [('Windows GPO', 'Windows trust restrictions cannot be represented on ALT')]
    if rows == ['invalid']:
        raise TrustError('Incomplete or invalid Windows CA contributions')

    accepted, skipped, rejected, seen, checked = {}, [], set(), set(), {}
    for index in range(0, len(rows), 3):
        origin, thumbprint, value = rows[index:index + 3]
        if not ORIGIN.fullmatch(origin):
            raise TrustError('Invalid Windows CA contribution origin')
        gpo = 'Local Policy' if origin == 'local' else 'GPO ' + origin[-36:]
        field = f'{gpo}: Windows CA row {index // 3 + 1}'
        try:
            identity = (origin, thumbprint)
            if identity in seen:
                raise WindowsCAError('duplicate Windows thumbprint in GPO')
            seen.add(identity)
            if (thumbprint, value) not in checked:
                der = decode_certificate(thumbprint, value, max_der=MAX_DER)
                key = 'sha256-' + sha256(der).hexdigest()
                checked[(thumbprint, value)] = key, _validate_der(key, der, self_signed=True)
            key, pem = checked[(thumbprint, value)]
            if thumbprint in accepted and accepted[thumbprint][0] != key:
                raise WindowsCAError('conflicting certificates for the Windows thumbprint')
            accepted[thumbprint] = key, pem
        except (TrustError, WindowsCAError, x509.DuplicateExtension) as exc:
            skipped.append((field, 'duplicate X.509 extension' if isinstance(
                exc, x509.DuplicateExtension) else str(exc)))
            if THUMBPRINT.fullmatch(thumbprint):
                rejected.add(thumbprint)
    return {key: pem for thumbprint, (key, pem) in accepted.items() if thumbprint not in rejected}, skipped


def _parse_flat(data, branch, checked, *, projection=False):
    desired = {}
    skipped = []
    found = False
    prefix = _normalized(branch)
    for path, entries in data.items():
        normalized = _normalized(path)
        if normalized != prefix:
            if normalized.startswith(prefix + '/'):
                raise TrustError('Unknown CA policy section')
            continue
        found = True
        if not isinstance(entries, dict) or len(entries) > MAX_ANCHORS:
            raise TrustError('Invalid CA list or too many anchors')
        skipped.extend(_merge_anchors(desired, entries.items(), checked, label='TrustedCA',
                                      reject_duplicates=not projection))
    if len(desired) > MAX_ANCHORS:
        raise TrustError('Too many CA anchors')
    if projection and not found:
        raise TrustError('Missing effective CA list')
    return desired, skipped


def _merge_anchors(desired, rows, checked, *, label, reject_duplicates=True, rejected_rows=None):
    skipped, seen = [], set()
    for row, (name, value) in enumerate(rows, 1):
        field = f'{label}: CA row {row}'
        key = name.casefold() if isinstance(name, str) else ''
        try:
            if not KEY.fullmatch(key):
                raise TrustError('invalid name; expected sha256- and 64 hexadecimal digits')
            if reject_duplicates and key in seen:
                raise TrustError('duplicate fingerprint')
            if type(value) is not str or not value or len(value) > ((MAX_DER + 2) // 3) * 4:
                raise TrustError('expected a CA certificate in single-line Base64 DER')
            identity = (key, value)
            if identity not in checked:
                checked[identity] = _validate_ca(key, value)
        except (TrustError, x509.DuplicateExtension) as exc:
            reason = str(exc) if isinstance(exc, TrustError) else 'duplicate X.509 extension'
            skipped.append((field, reason))
            if rejected_rows is not None and type(value) is str:
                rejected_rows.add((key, value))
            continue
        seen.add(key)
        pem = checked[identity]
        if key in desired and desired[key] != pem:
            raise TrustError(field + ': conflicting CA fingerprints')
        desired[key] = pem
    return skipped


def _validate_ca(key, value):
    try:
        der = base64.b64decode(value, validate=True)
    except ValueError:
        raise TrustError('invalid Base64; expected one line of Base64 DER') from None
    if len(der) > MAX_DER or base64.b64encode(der).decode('ascii') != value:
        raise TrustError('invalid or oversized Base64 DER')
    return _validate_der(key, der)


def _validate_der(key, der, *, self_signed=False):
    try:
        cert = x509.load_der_x509_certificate(der)
        if cert.public_bytes(serialization.Encoding.DER) != der:
            raise ValueError('Not a single DER certificate')
    except ValueError:
        raise TrustError('expected one DER-encoded X.509 certificate') from None
    if sha256(der).hexdigest() != key[7:]:
        raise TrustError('certificate SHA-256 fingerprint does not match the name')
    now = datetime.now(timezone.utc)
    if not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
        raise TrustError('CA certificate is expired or not yet valid')
    try:
        if not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
            raise TrustError('certificate is not a CA')
    except x509.ExtensionNotFound:
        raise TrustError('certificate does not declare CA constraints') from None
    try:
        usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        pass
    else:
        if not usage.key_cert_sign:
            raise TrustError('CA key usage does not permit signing certificates')
    if self_signed:
        try:
            cert.verify_directly_issued_by(cert)
        except (ValueError, TypeError, InvalidSignature, UnsupportedAlgorithm):
            raise TrustError('Windows Root requires a self-signed CA certificate') from None
        if any(ext.oid in _WINDOWS_ROOT_CONSTRAINTS or
               (ext.critical and isinstance(ext.value, x509.UnrecognizedExtension))
               for ext in cert.extensions):
            raise TrustError('Windows Root certificate has unsupported trust constraints')
    return cert.public_bytes(serialization.Encoding.PEM)


def digest(content):
    return sha256(content).hexdigest() if content is not None else None


def hashes_of(entries):
    return {key: digest(data) for key, data in entries.items() if data is not None}


def saved_record(records):
    if set(records) - {RESOURCE}:
        raise TrustError('Unknown CA lifecycle state')
    record = records.get(RESOURCE)
    if record is None:
        return None
    if record.get('capture_status') != 'saved' or record.get('baseline') is not None:
        raise TrustError('Original CA state is unavailable')
    if type(record.get('windows_managed', False)) is not bool:
        raise TrustError('Invalid Windows CA lifecycle state')
    maps = ('committed', 'pending') if 'pending' in record else ('committed',)
    for name in maps:
        values = record.get(name, {})
        limit = MAX_TRANSITION_ANCHORS if name == 'committed' and 'pending' in record else MAX_ANCHORS
        if (type(values) is not dict or len(values) > limit or
                any(not KEY.fullmatch(key) or type(value) is not str or not HASH.fullmatch(value)
                    for key, value in values.items())):
            raise TrustError('Invalid CA lifecycle state')
    return record


def _check(st, kind):
    if (not kind(st.st_mode) or st.st_uid not in (0, os.geteuid()) or st.st_mode & 0o022 or
            kind is stat.S_ISREG and st.st_nlink != 1):
        raise TrustError('Untrusted CA file or directory')


def _directory(path):
    if not path.is_absolute():
        raise TrustError('CA paths must be absolute')
    # Do not accept a user-controlled ancestor when called as root.
    for parent in (path, *path.parents):
        _check(parent.lstat(), stat.S_ISDIR)


class AnchorStore:
    def __init__(self, anchors='/etc/pki/ca-trust/source/anchors',
                 lock='/run/lock/gpupdate-certificates.lock',
                 bundle='/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem', extract=None):
        self.anchors, self.lock, self.bundle = Path(anchors), Path(lock), Path(bundle)
        self._extract = extract

    def path(self, key):
        if not KEY.fullmatch(key):
            raise TrustError('Invalid anchor name')
        return self.anchors / ('gpupdate-ca-' + key[7:] + '.crt')

    def read(self, key):
        _directory(self.anchors)
        try:
            fd = os.open(self.path(key), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, 'rb') as file:
            _check(os.fstat(file.fileno()), stat.S_ISREG)
            data = file.read(8193)
        if len(data) > 8192:
            raise TrustError('CA anchor exceeds size limit')
        return data

    def replace(self, key, current, desired):
        if self.read(key) != current:
            raise TrustError('CA anchor changed concurrently')
        if current == desired:
            return
        if desired is None:
            self.path(key).unlink()
        else:
            with NamedTemporaryFile(dir=self.anchors, prefix='.gpupdate-ca-', delete=False) as file:
                temporary = Path(file.name)
                try:
                    file.write(desired)
                    file.flush()
                    os.fchmod(file.fileno(), 0o644)
                    os.fsync(file.fileno())
                    os.replace(temporary, self.path(key))
                finally:
                    temporary.unlink(missing_ok=True)
        fd = os.open(self.anchors, os.O_DIRECTORY | os.O_RDONLY | os.O_CLOEXEC)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    @contextmanager
    def locked(self):
        _directory(self.lock.parent)
        fd = os.open(self.lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                     0o600)
        try:
            _check(os.fstat(fd), stat.S_ISREG)
            deadline = monotonic() + 5
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if monotonic() >= deadline:
                        raise TrustError('CA trust lock timed out')
                    sleep(.02)
            yield
        finally:
            os.close(fd)

    def extract(self):
        if self._extract is not None:
            self._extract()
            return
        subprocess.run(['/usr/bin/update-ca-trust', 'extract'], check=True, timeout=45,
                       env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'},
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def contains(self, desired):
        if not desired:
            return True
        _directory(self.bundle.parent)
        fd = os.open(self.bundle, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        with os.fdopen(fd, 'rb') as stream:
            st = os.fstat(stream.fileno())
            # ALT's generated PEM bundle may also have hard links at fixed system paths.
            if not stat.S_ISREG(st.st_mode) or st.st_uid not in (0, os.geteuid()) or st.st_mode & 0o022:
                raise TrustError('Untrusted generated CA bundle')
            data = stream.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024:
            raise TrustError('Generated CA bundle exceeds size limit')
        found = {'sha256-' + sha256(base64.b64decode(b''.join(pem.split()), validate=True)).hexdigest()
                 for pem in PEM_CERT.findall(data)}
        return set(desired) <= found


def require_windows_snapshot(record, windows):
    if windows is None and record and record.get('windows_managed', False):
        raise TrustError('Windows CA snapshot is unavailable; refresh machine policy')


def reconcile(desired, anchors, state, *, allow_removals=True, windows=None, complete=True):
    with anchors.locked():
        record = saved_record(state.records(NAMESPACE))
        if complete:
            require_windows_snapshot(record, windows)
        if not desired and record is None:
            return None
        had_windows = bool(record and record.get('windows_managed'))
        manages_windows = bool(windows) or (had_windows and not allow_removals)
        committed = record.get('committed', {}) if record else {}
        pending = record.get('pending') if record else None
        keys = set(committed) | set(pending or {}) | set(desired)
        before = {key: anchors.read(key) for key in keys}
        for key, content in before.items():
            expected = {committed.get(key)}
            if pending is not None:
                expected.add(pending.get(key))
            if digest(content) not in expected:
                raise TrustError('Existing or manually changed CA anchor was preserved')
        requested = desired
        if not allow_removals:
            # A rejected row is not evidence that an old anchor was withdrawn.
            retained = {key: content for key, content in before.items() if content is not None}
            desired = retained | desired
            if len(desired) > MAX_ANCHORS:
                raise TrustError('Too many CA anchors while removals are deferred')
        new_hashes = hashes_of(desired)
        if pending is None and committed == new_hashes and anchors.contains(requested):
            if had_windows != manages_windows:
                state.put(NAMESPACE, RESOURCE, dict(record, windows_managed=manages_windows))
            return False
        if record is None:
            record = state.capture(NAMESPACE, RESOURCE, lambda: None)
            saved_record({RESOURCE: record})
        previous = hashes_of(before)
        transition = dict(record, committed=previous, pending=new_hashes,
                          windows_managed=had_windows or manages_windows)
        saved_record({RESOURCE: transition})
        state.put(NAMESPACE, RESOURCE, transition)
        # Add new anchors before removing obsolete anchors; extraction is still a
        # distinct step, so pending state is persisted until it is verified.
        prune_first = len(previous.keys() | desired.keys()) > MAX_TRANSITION_ANCHORS
        order = sorted(keys, key=lambda key: ((key in desired) if prune_first else (key not in desired), key))
        changed = []
        try:
            for key in order:
                if before[key] != desired.get(key):
                    changed.append(key)
                    anchors.replace(key, before[key], desired.get(key))
            anchors.extract()
            if not anchors.contains(requested):
                raise TrustError('Generated trust bundle lacks a requested CA')
        except Exception:
            try:
                for key in reversed(changed):
                    current = anchors.read(key)
                    if current != before[key]:
                        anchors.replace(key, desired.get(key), before[key])
                anchors.extract()
                # A recovered starting set can itself be transitional. Keep
                # its pending marker until a complete target is published.
                state.put(NAMESPACE, RESOURCE, record)
            except Exception:
                raise TrustError('CA extraction and recovery failed; pending state retained') from None
            raise TrustError('CA update failed; previous anchors restored') from None
        state.put(NAMESPACE, RESOURCE, {'committed': new_hashes, 'windows_managed': manages_windows})
        return True
