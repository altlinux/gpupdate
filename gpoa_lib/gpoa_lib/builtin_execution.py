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

"""Adapters for explicit application; never imported to discover routes."""

import importlib
import re

from .handler_catalog import FIREWALL
from .plugin.plugin import plugin as PluginBase
from .storage.policy_source import select_policy_data
from .storage.storage_adapter import StorageAdapter


def prepare_builtin_data(entry, data):
    """Validate inputs that legacy writers might otherwise ignore or widen."""
    if not entry.supported:
        raise NotImplementedError(
            'Explicit input is not supported: ' + entry.name)
    data = select_policy_data(data, entry.branches)
    if entry.name == 'ntp':
        from .frontend.ntp_applier import prepare_explicit_data
        return prepare_explicit_data(data)
    if entry.name in ('control', 'systemd'):
        branch = entry.branches[0]
        for section, values in data.items():
            if section != branch:
                raise ValueError('Expected direct values below ' + branch)
            for leaf, value in values.items():
                if type(value) not in (str, int):
                    raise ValueError('Expected string/integer value: ' + leaf)
                if entry.name == 'control':
                    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.+\-]*', leaf):
                        raise ValueError('Invalid control facility name')
                elif str(value) not in ('0', '1'):
                    raise ValueError('Systemd state must be 0 or 1')
    elif entry.name == 'firewall':
        values = data.get(FIREWALL + 'DomainProfile', {})
        values = {key.casefold(): value for key, value in values.items()}
        if set(values) != {'enablefirewall'} or str(
                values['enablefirewall']) not in ('0', '1'):
            raise ValueError('Firewall requires explicit EnableFirewall=0/1')
        rules = FIREWALL + 'FirewallRules'
        other = [section for section in data
                 if section != FIREWALL + 'DomainProfile']
        if any(section != rules and not section.startswith(rules + '/')
               for section in other):
            raise ValueError('Unsupported firewall input section')
        if str(values['enablefirewall']) == '0' and other:
            raise ValueError('Disabled firewall would ignore selected rules')
        data[FIREWALL + 'DomainProfile'] = {
            'EnableFirewall': values['enablefirewall']}
    return data


class BuiltinPlugin(PluginBase):
    """Give packaged appliers the same structured application boundary."""

    def __init__(self, entry, data, username, cache, execution_context):
        super().__init__(data, username, cache,
                         execution_context=execution_context)
        self.plugin_name = entry.name
        self.force = False
        module = importlib.import_module('gpoa_lib.' + entry.module)
        factory = getattr(module, entry.factory)
        if entry.plugin:
            kwargs = ({'execution_context': execution_context}
                      if 'execution_context' in entry.extra else {})
            self.applier = factory(data, username, cache, **kwargs)
        else:
            args = [StorageAdapter.from_dict(data)]
            for extra in entry.extra:
                args.append(username if extra == 'username' else cache)
            options = {'output_namespace': 'api'} if entry.name == 'polkit' else {}
            self.applier = factory(*args, execution_context=execution_context, **options)

    def run(self, **kwargs):
        if hasattr(self.applier, 'force'):
            self.applier.force = getattr(self, 'force', False)
        return self.applier.apply(**kwargs)
