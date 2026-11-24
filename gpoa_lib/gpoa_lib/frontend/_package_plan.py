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

"""Private, bounded protocol between Packages and pkcon_runner."""

from ast import literal_eval
from dataclasses import dataclass
import json
import re


MAX_PLAN_BYTES = 1024 * 1024
_MAX_PACKAGES = 4096
_NAME = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.+-]{0,254}')


def _names(values):
    if not isinstance(values, (list, tuple)) or len(values) > _MAX_PACKAGES:
        raise ValueError('Invalid package list')
    result = []
    for value in values:
        if type(value) is not str or len(value) > 255 or not _NAME.fullmatch(value.strip()):
            raise ValueError('Invalid RPM package name')
        result.append(value.strip())
    return tuple(dict.fromkeys(result))


def _policy_list(value):
    if value is None or value == '':
        return ()
    if isinstance(value, str):
        if len(value) > MAX_PLAN_BYTES:
            raise ValueError('Package policy value exceeds size limit')
        # Older dconf databases can store the array as a serialized string.
        value = literal_eval(value)
    return _names(value)


@dataclass(frozen=True)
class PackagePlan:
    install: tuple
    remove: tuple

    @classmethod
    def from_policy(cls, install, remove):
        return cls(_policy_list(install), _policy_list(remove))

    @classmethod
    def read(cls, stream):
        raw = stream.read(MAX_PLAN_BYTES + 1)
        if not raw or len(raw) > MAX_PLAN_BYTES:
            raise ValueError('Missing or oversized package plan')
        data = json.loads(raw)
        if type(data) is not dict or data.keys() != {'install', 'remove'}:
            raise ValueError('Invalid package plan')
        return cls(_names(data['install']), _names(data['remove']))

    def to_bytes(self):
        data = json.dumps({'install': self.install, 'remove': self.remove}).encode('ascii')
        if len(data) > MAX_PLAN_BYTES:
            raise ValueError('Package plan exceeds size limit')
        return data
