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

"""Private bounded JSON framing, usable before importing the SDK/checker.

Each request/control/report frame is limited independently. No pickle,
implicit conversions, object copy hooks or executable request fields.
"""

import json
import math
import os

MAX_BYTES = 1024 * 1024
MAX_DEPTH = 32
MAX_NUMBER_DIGITS = 4300


def _number(text, convert):
    if len(text) > MAX_NUMBER_DIGITS + 1:
        raise ValueError('JSON number exceeds the supported limit')
    value = convert(text)
    if type(value) is float and not math.isfinite(value):
        raise ValueError('Non-finite JSON number')
    return value


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON field')
        result[key] = value
    return result


def _constant(_value):
    raise ValueError('Non-finite JSON constant')


def _copy(value, budget, depth=0):
    if depth > MAX_DEPTH:
        raise ValueError('JSON nesting exceeds the supported limit')
    kind = type(value)
    if kind in (dict, list):
        budget[0] -= 2 + max(0, len(value) - 1) + (len(value) if kind is dict else 0)
        if budget[0] < 0:
            raise ValueError('JSON payload exceeds the supported limit')
        if kind is list:
            return [_copy(item, budget, depth + 1) for item in value]
        result = {}
        for key, item in value.items():
            if type(key) is not str:
                raise ValueError('JSON object fields must be strings')
            result[_copy(key, budget, depth + 1)] = _copy(item, budget, depth + 1)
        return result
    if kind not in (str, int, float, bool, type(None)):
        raise ValueError('Unsupported JSON value type')
    if kind is str and len(value) > budget[0]:
        raise ValueError('JSON string exceeds the supported limit')
    if kind is int and value.bit_length() > MAX_NUMBER_DIGITS * 4:
        raise ValueError('JSON number exceeds the supported limit')
    encoded = json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
    if kind in (int, float) and len(encoded) > MAX_NUMBER_DIGITS + 1:
        raise ValueError('JSON number exceeds the supported limit')
    budget[0] -= len(encoded)
    if budget[0] < 0:
        raise ValueError('JSON payload exceeds the supported limit')
    return value


def encode(value):
    detached = _copy(value, [MAX_BYTES])
    return json.dumps(detached, ensure_ascii=False, allow_nan=False,
                      separators=(',', ':')).encode('utf-8')


def decode(payload):
    if len(payload) > MAX_BYTES:
        raise ValueError('JSON payload exceeds the supported limit')
    # Bound lexical nesting before json.loads can recurse; ignore quoted braces.
    depth, quoted, escaped = 0, False, False
    for byte in payload:
        if quoted:
            if escaped:
                escaped = False
            elif byte == 92:
                escaped = True
            elif byte == 34:
                quoted = False
        elif byte == 34:
            quoted = True
        elif byte in (91, 123):
            depth += 1
            if depth > MAX_DEPTH + 1:
                raise ValueError('JSON nesting exceeds the supported limit')
        elif byte in (93, 125):
            depth -= 1
    value = json.loads(payload.decode('utf-8'), object_pairs_hook=_pairs,
                       parse_constant=_constant,
                       parse_int=lambda text: _number(text, int),
                       parse_float=lambda text: _number(text, float))
    return _copy(value, [MAX_BYTES])


def send(fd, value):
    payload = encode(value)
    remaining = memoryview(len(payload).to_bytes(8, 'big') + payload)
    while remaining:
        count = os.write(fd, remaining)
        if not count:
            raise OSError('Status result channel closed')
        remaining = remaining[count:]
