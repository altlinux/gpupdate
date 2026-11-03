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

"""Reference-only read-only checker, not a production security measure.

No packaged production route. A trusted entrypoint may declare its branches
and re-export create_status_checker. Each selected value is a nonempty list of
{path, mode, optional uid/gid} rules. Only filesystem metadata is observed:
this does not certify file contents, ACLs, daemon runtime or boot state.
"""

import os
from pathlib import Path
import stat

from .plugin.plugin_base import FrontendPlugin
from .plugin_status import PluginStatusItem, aggregate_status


MAX_SAMPLES = 8
_IMPORT_IDENTITY = {'uid': os.getuid(), 'euid': os.geteuid(), 'gid': os.getgid(),
                    'groups': os.getgroups(), 'home': os.environ.get('HOME')}


def _valid_rules(rules):
    if type(rules) is not list or not rules:
        return False
    for rule in rules:
        if (type(rule) is not dict or not {'path', 'mode'}.issubset(rule) or
                set(rule) - {'path', 'mode', 'uid', 'gid'}):
            return False
        if type(rule['path']) is not str or '\x00' in rule['path'] or not Path(rule['path']).is_absolute():
            return False
        if type(rule['mode']) is not int or not 0 <= rule['mode'] <= 0o7777:
            return False
        for key in ('uid', 'gid'):
            if key in rule and (type(rule[key]) is not int or not 0 <= rule[key] < 2**32 - 1):
                return False
    return True


def _inspect(key, rules):
    if not _valid_rules(rules):
        return PluginStatusItem(key, 'error', detail='Invalid file metadata rules')
    counts = {'compliant': 0, 'non_compliant': 0, 'error': 0}
    samples = []
    for rule in rules:
        observed = None
        try:
            info = Path(rule['path']).lstat()
            observed = {'mode': stat.S_IMODE(info.st_mode), 'uid': info.st_uid, 'gid': info.st_gid}
            matches = stat.S_ISREG(info.st_mode) and all(
                observed[field] == rule[field] for field in ('mode', 'uid', 'gid') if field in rule)
            verdict = 'compliant' if matches else 'non_compliant'
        except FileNotFoundError:
            verdict = 'non_compliant'
        except OSError:
            verdict = 'error'
        counts[verdict] += 1
        if len(samples) < MAX_SAMPLES:
            samples.append({'path': rule['path'], 'status': verdict, 'observed': observed,
                            'expected': {field: rule[field] for field in ('mode', 'uid', 'gid') if field in rule}})
    if counts['error']:
        verdict, detail = 'error', 'Some required file metadata could not be read'
    elif counts['compliant'] and counts['non_compliant']:
        verdict, detail = 'partial', 'Required files contain matching and mismatching metadata'
    elif counts['non_compliant']:
        verdict, detail = 'non_compliant', 'Required files are missing or their metadata differs'
    else:
        verdict, detail = 'compliant', ''
    data = {'total': len(rules), 'checked': counts['compliant'] + counts['non_compliant'],
            'compliant': counts['compliant'], 'non_compliant': counts['non_compliant'],
            'errors': counts['error'], 'samples': samples, 'details_truncated': len(rules) > len(samples)}
    return PluginStatusItem(key, verdict, detail=detail, data=data)


class FileMetadataChecker(FrontendPlugin):
    def __init__(self, data, username, registry_path, execution_context):
        super().__init__(data, username, None, registry_path, execution_context=execution_context)
        self.factory_uid = os.getuid()

    def run(self, **kwargs):
        raise NotImplementedError('This reference checker has no application handler')

    def status(self):
        items = [_inspect(section + '/' + leaf, rules)
                 for section, values in self.dict_dconf_db.items() for leaf, rules in values.items()]
        return aggregate_status(self.plugin_name, [item.key for item in items], items, metadata={
            'observation_layer': 'filesystem_metadata', 'import_identity': _IMPORT_IDENTITY,
            'factory_uid': self.factory_uid, 'observation_uid': os.getuid(), 'username': self.username})


def create_status_checker(data, *, username=None, registry_path=None, execution_context=None):
    """New read-only factory protocol; never create a cache or call apply."""
    return FileMetadataChecker(data, username, registry_path, execution_context)
