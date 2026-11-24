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

"""Storage contract for GPO applicability by ALT branch."""

from pathlib import Path
import re
import shlex


FILTER_KEY = 'Software/BaseALT/Policies/GPUpdate/GPOBranchFilter'
BRANCH_LIST_KEY = FILTER_KEY + '/Branches'
DIAGNOSTICS = 'GPUpdate/Diagnostics'
SKIPPED_GPOS = DIAGNOSTICS + '/SkippedGPOs'
SNAPSHOT = DIAGNOSTICS + '/BranchFilterSnapshot'
_BRANCH = re.compile(r'(?:p[1-9][0-9]{0,5}|sisyphus)\Z', re.ASCII)
_OS_RELEASE = (Path('/etc/os-release'), Path('/usr/lib/os-release'))


class BranchFilterError(ValueError):
    """An invalid filter or a snapshot that needs a policy refresh."""


def _branch(value):
    if isinstance(value, str) and _BRANCH.fullmatch(value):
        return value
    return None


def current_branch():
    """Use ALT's packaged branch identifier, never product or APT versions."""
    from .registry_profile import _read_file

    for path in _OS_RELEASE:
        try:
            text = _read_file(path, 64 * 1024).decode('utf-8')
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            raise BranchFilterError(
                'Cannot read trusted ALT release data') from None
        fields = [line.partition('=')[2] for line in text.splitlines()
                  if line.partition('=')[0] == 'ALT_BRANCH_ID']
        if not fields:
            continue
        try:
            tokens = shlex.split(fields[0])
        except ValueError:
            tokens = []
        if len(fields) == len(tokens) == 1 and _branch(tokens[0]):
            return tokens[0]
        break
    raise BranchFilterError('Cannot determine ALT branch from ALT_BRANCH_ID')


def _normalize(path):
    return '/'.join(filter(None, path.replace('\\', '/').lower().split('/')))


def _under(path, root):
    return path == root or path.startswith(root + '/')


def without_branch_metadata(data):
    """Exclude selectors and diagnostic records from active policy inputs."""
    return {path: values for path, values in data.items()
            if not reserved_registry_key(path)}


def reserved_registry_key(path):
    """Neither the selector nor client-generated metadata is an assignment."""
    normalized = _normalize(path)
    return (_under(normalized, FILTER_KEY.lower()) or
            _under(normalized, DIAGNOSTICS.lower()))


def allowed_branches(entries):
    """Parse an ADMX allowlist from one hive before it is merged with others."""
    marker, rows = [], []
    for entry in entries:
        path = _normalize(entry.keyname)
        name = entry.valuename.lower()
        if path == FILTER_KEY.lower() and name == 'enabled':
            marker.append(entry)
        elif path == BRANCH_LIST_KEY.lower() and name != '**delvals.':
            rows.append(entry)
    if not marker:
        return ()
    if (len(marker) != 1 or marker[0].type != 4 or
            type(marker[0].data) is not int or marker[0].data not in (0, 1)):
        raise BranchFilterError('Invalid GPO branch filter enable flag')
    if marker[0].data == 0:
        return ()
    if not 1 <= len(rows) <= 64:
        raise BranchFilterError('GPO branch filter requires 1 to 64 branches')

    names, branches = set(), set()
    for row in rows:
        name = row.valuename.lower()
        branch = (_branch(row.data.strip().lower())
                  if type(row.data) is str else None)
        if (row.type != 1 or not re.fullmatch(r'branch[1-9][0-9]{0,5}', name)
                or name in names or branch is None):
            raise BranchFilterError('Invalid GPO branch filter list row')
        names.add(name)
        branches.add(branch)
    return tuple(sorted(branches))


def check_cached_branch(data, *, target='Cached'):
    if SNAPSHOT not in data and not any(
            _under(_normalize(path), SKIPPED_GPOS.lower()) for path in data):
        return  # Snapshots without a filter predate or do not need the stamp.
    marker = data.get(SNAPSHOT)
    if not isinstance(marker, dict) or not _branch(marker.get('Branch')):
        raise BranchFilterError(
            f'{target} policy branch stamp is invalid; refresh policy')
    if marker['Branch'] != current_branch():
        raise BranchFilterError(
            f'{target} policy is for another ALT branch; refresh policy')
