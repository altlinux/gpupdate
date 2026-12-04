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

"""Explicit read-only observers; never construct application appliers."""

import re
import subprocess
import tempfile

from .plugin.plugin_base import FrontendPlugin
from .plugin_status import PluginStatusItem, aggregate_status


CONTROL = '/usr/sbin/control'
MAX_CONTROL_BYTES = 64 * 1024


def _control_query(name, *args):
    # File-backed capture bounds memory; the runner owns the total process
    # group deadline, including any children of the queried facility.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        subprocess.run([CONTROL, name, *args], stdout=out, stderr=err,
                       check=True, timeout=3)
        out.seek(0)
        value = out.read(MAX_CONTROL_BYTES + 1)
    if len(value) > MAX_CONTROL_BYTES:
        raise ValueError('Control output exceeds the supported limit')
    return value.decode('utf-8').strip()


class ControlChecker(FrontendPlugin):
    def run(self, **kwargs):
        raise NotImplementedError('A control checker never applies settings')

    def status(self):
        from .frontend.appliers.control import control_subst, decode_control_state

        items = []
        for section, values in self.dict_dconf_db.items():
            for leaf, desired in values.items():
                key = section + '/' + leaf
                try:
                    literal, state = decode_control_state(desired)
                    if (section.casefold() !=
                            'software/basealt/policies/control' or
                            not re.fullmatch(
                                r'[A-Za-z0-9_][A-Za-z0-9_.+\-]*', leaf) or
                            (not literal and type(desired) not in (str, int))):
                        raise ValueError('Invalid control assignment')
                    name = control_subst(leaf)
                    lines = _control_query(name, 'list').splitlines()
                    available = lines[0].split() if lines else []
                    if not available:
                        raise ValueError('Control states unavailable')
                    if literal:
                        expected = state
                    else:
                        try:
                            index = int(desired)
                        except ValueError:
                            expected = desired
                        else:
                            if not 0 <= index < len(available):
                                raise ValueError('Control state index out of range')
                            expected = available[index]
                    if expected not in available:
                        raise ValueError('Unsupported control state')
                    observed = _control_query(name)
                    if observed not in available:
                        raise ValueError('Unknown observed control state')
                    matches = observed == expected
                    items.append(PluginStatusItem(
                        key, 'compliant' if matches else 'non_compliant',
                        detail='' if matches else 'Control state differs',
                        data={'expected': expected, 'observed': observed}))
                except (Exception, SystemExit) as exc:
                    items.append(PluginStatusItem(
                        key, 'error', detail='Control observation failed ({})'
                        .format(type(exc).__name__)))
        return aggregate_status(self.plugin_name,
                                [item.key for item in items], items)


def create_control_checker(data, *, username=None, registry_path=None,
                           execution_context=None):
    return ControlChecker(data, username, None, registry_path,
                           execution_context=execution_context)


def create_certificates_checker(data, *, username=None, registry_path=None,
                                execution_context=None):
    from .frontend_plugins.certificates_applier import create_status_checker

    return create_status_checker(data, username=username, registry_path=registry_path,
                                 execution_context=execution_context)
