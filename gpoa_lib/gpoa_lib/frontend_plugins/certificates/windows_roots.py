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

"""Packaged reader for bounded CryptoAPI certificate elements in GPO Blobs."""
from base64 import b64decode, b64encode
from hashlib import sha1
import re
from struct import Struct

from gpoa_lib.storage.windows_ca_policy import WINDOWS_CA_MAX_BLOB


_PROPERTY = Struct('<III')  # Property ID, X509_ASN_ENCODING, byte length
_CERTIFICATE = 0x20
THUMBPRINT = re.compile('[0-9a-f]{40}')
# These are caches of hashes and the public-key size, not trust settings.
_CACHE_PROPERTY_SIZES = {
    3: (20,), 4: (16,), 15: (16, 20, 28, 32, 48, 64), 20: range(1, 65),
    25: (16,), 92: (4,), 107: (32,),
}
_TEXT_PROPERTIES = (11, 13)  # Friendly name and description


class WindowsCAError(ValueError):
    """A fixed diagnostic that does not expose certificate data."""


def decode_certificate(thumbprint, value, *, max_der):
    if not THUMBPRINT.fullmatch(thumbprint):
        raise WindowsCAError('invalid Windows SHA-1 thumbprint name')
    if not value or len(value) > 4 * ((WINDOWS_CA_MAX_BLOB + 2) // 3):
        raise WindowsCAError('expected a Windows REG_BINARY certificate Blob')
    try:
        blob = b64decode(value, validate=True)
    except ValueError:
        raise WindowsCAError('invalid Base64 certificate Blob') from None
    if len(blob) > WINDOWS_CA_MAX_BLOB or b64encode(blob).decode('ascii') != value:
        raise WindowsCAError('invalid or oversized certificate Blob')

    der, cached_hash = None, None
    offset, seen = 0, set()
    while offset < len(blob):
        if len(blob) - offset < _PROPERTY.size:
            raise WindowsCAError('truncated certificate Blob header')
        prop, encoding, length = _PROPERTY.unpack_from(blob, offset)
        offset += _PROPERTY.size
        if encoding != 1 or not 0 < length <= len(blob) - offset or prop in seen:
            raise WindowsCAError('invalid or duplicate certificate Blob property')
        seen.add(prop)
        field = blob[offset:offset + length]
        offset += length
        if prop == _CERTIFICATE:
            if length > max_der:
                raise WindowsCAError('DER certificate exceeds size limit')
            der = field
        elif prop in _CACHE_PROPERTY_SIZES and length in _CACHE_PROPERTY_SIZES[prop]:
            if prop == 3:
                cached_hash = field
        elif prop in _TEXT_PROPERTIES and length % 2 == 0 and field.endswith(b'\x00\x00'):
            continue
        else:
            # E.g. enhanced key usages, disallow times, root constraints, or
            # private-key provider data must not be dropped to widen trust.
            raise WindowsCAError(f'unsupported Windows certificate property {prop:#x}')
    if der is None:
        raise WindowsCAError('certificate Blob has no encoded X.509 certificate')
    fingerprint = sha1(der, usedforsecurity=False).digest()  # Windows key naming only.
    if fingerprint.hex() != thumbprint or cached_hash not in (None, fingerprint):
        raise WindowsCAError('certificate SHA-1 does not match the Windows thumbprint')
    return der
