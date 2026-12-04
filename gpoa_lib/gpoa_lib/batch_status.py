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

"""Fresh mixed-key observations with one source snapshot and total deadline."""

from dataclasses import asdict
from pathlib import Path
import time

from .batch_execution import route_keys
from .handler_catalog import BuiltinHandler
from .plugin_registration import PluginRegistration
from .plugin_status import PluginStatusItem, aggregate_status
from .status_execution import (_exchange, _failure, _prepare,
                               observe_in_worker)
from .storage.policy_source import read_policy_data, select_policy_data


def status_registration(entry):
    if isinstance(entry, BuiltinHandler):
        return PluginRegistration(
            entry.name, 'builtin_status', entry.branches, entry.contexts,
            status_factory=entry.status_factory), entry.name
    return entry, None


def execute_batch_status(catalog, keys, *, data, db_name, uid, timeout,
                         plugin_dir, db_dir, db_path=None, registry_profile=False):
    started = time.monotonic()
    selected = None
    try:
        selected, routes, groups, errors = route_keys(catalog, keys)
        # Validate timeout/identity even when every selected route is unknown.
        branches = tuple(dict.fromkeys(key.rpartition('/')[0]
                                       for key in selected))
        envelope = PluginRegistration('batch', 'batch', branches,
                                      ('machine', 'user'))
        _prepare(envelope, uid, None, list(selected), timeout)
        deadline = started + timeout
        items = [PluginStatusItem(key, 'error', detail=detail)
                 for key, detail in errors.items()]
        handlers, reports = [], {}
        for name, group in groups.items():
            entry, builtin = status_registration(catalog.get(name))
            try:
                _prepare(entry, uid, None, group, timeout)
                if entry.status_factory is None:
                    report = aggregate_status(
                        name, group, [], status='not_implemented',
                        detail='No read-only status factory is declared')
                else:
                    payload = asdict(entry)
                    payload['branches'] = list(entry.branches)
                    payload['contexts'] = list(entry.contexts)
                    payload['required_keys'] = list(entry.required_keys)
                    handlers.append({'entry': payload, 'builtin': builtin,
                                     'keys': group})
                    continue
            except (Exception, SystemExit) as exc:
                report = _failure(name, 'Status preflight failed ({})'.format(
                    type(exc).__name__), group)
            items.extend(report.items)
            reports[name] = report.to_dict()
        if time.monotonic() >= deadline:
            raise TimeoutError('Status deadline exceeded')
        if not handlers:
            return aggregate_status('batch', list(selected), items,
                                    metadata={'routes': routes,
                                              'handlers': reports})
        request = {'entry': {'name': 'batch'}, 'batch': True,
                   'handlers': handlers, 'initial_reports': reports,
                   'initial_items': [item.to_dict() for item in items],
                   'routes': routes, 'keys': list(selected),
                   'data': data, 'db_name': db_name, 'uid': uid,
                   'db_path': db_path,
                   'registry_profile': registry_profile, 'profile_deadline': deadline,
                   'plugin_dir': str(plugin_dir), 'db_dir': str(db_dir)}
        return _exchange(request, deadline, branches, list(selected))
    except (Exception, SystemExit) as exc:
        detail = ('Status deadline exceeded' if isinstance(exc, TimeoutError)
                  else 'Batch status failed ({})'.format(type(exc).__name__))
        return _failure('batch', detail, selected)


def check_batch_in_worker(request, username, send):
    """The exec bootstrap has already established the target identity."""
    selected = request['keys']
    send(selected)
    items = [PluginStatusItem.from_dict(item)
             for item in request['initial_items']]
    reports = request['initial_reports']
    try:
        profile_timeout = (min(30, request['profile_deadline'] - time.monotonic())
                           if request.get('registry_profile', False) else 30)
        source = read_policy_data(
            request['data'], request['db_name'], request['uid'],
            db_dir=Path(request['db_dir']), db_path=request.get('db_path'),
            registry_profile=request.get('registry_profile', False),
            profile_timeout=profile_timeout, profile_worker=True,
            profile_branches=tuple(branch for handler in request['handlers']
                                   for branch in handler['entry']['branches']))
        source_error = None
    except (Exception, SystemExit) as exc:
        source = None
        source_error = 'Status source failed ({})'.format(type(exc).__name__)
    for handler in request['handlers']:
        entry = PluginRegistration(**handler['entry'])
        keys = handler['keys']
        try:
            if source_error:
                raise ValueError(source_error)
            data = select_policy_data(source, entry.branches, keys)
            report = observe_in_worker(
                entry, data, username, entry.branches, keys,
                plugin_dir=request['plugin_dir'],
                builtin_name=handler['builtin'])
        except (Exception, SystemExit) as exc:
            report = _failure(entry.name, source_error or
                              'Status source failed ({})'.format(
                                  type(exc).__name__), keys)
        items.extend(report.items)
        reports[entry.name] = report.to_dict()
    result = aggregate_status('batch', selected, items, metadata={
        'routes': request['routes'], 'handlers': reports})
    send(result.to_dict())
