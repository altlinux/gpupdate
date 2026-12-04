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

"""Plan exact-key batches before constructing application handlers."""

from .batch_result import BatchApplyResult, HandlerApplyResult
from .handler_catalog import BuiltinHandler
from .plugin_status import _selected_status_keys
from .result import Result
from .storage.policy_source import select_handler_data


def route_keys(catalog, keys):
    selected = tuple(_selected_status_keys(keys))
    routes, groups, errors = {}, {}, {}
    for key in selected:
        try:
            name = catalog.resolve(key)
            if name is None:
                raise ValueError('No handler for selected registry key')
            routes[key] = name
            groups.setdefault(name, []).append(key)
        except ValueError as exc:
            routes[key] = None
            errors[key] = str(exc)
    return selected, routes, groups, errors


def run_batch(runner, keys, *, _progress=None):
    selected, routes, errors, prepared = (), {}, {}, []
    try:
        selected, routes, groups, errors = route_keys(runner._catalog, keys)
        for name, group in groups.items():
            entry = runner._catalog.get(name)
            try:
                runner._context(entry)
                if isinstance(entry, BuiltinHandler) and not entry.supported:
                    raise ValueError('Explicit input is not supported: ' + name)
            except (Exception, SystemExit) as exc:
                errors.update({key: str(exc) or type(exc).__name__
                               for key in group})
        if not errors:
            # One detached policy snapshot, not a new database read per group.
            branches = tuple(branch for name in groups
                             for branch in runner._catalog.get(name).branches)
            source = (runner._read_data(branches) if runner.registry_profile
                      else runner._read_data())
            for name, group in groups.items():
                entry = runner._catalog.get(name)
                try:
                    data = select_handler_data(
                        source, entry.branches, group,
                        selection_mode=entry.selection_mode,
                        required_keys=getattr(entry, 'required_keys', ()))
                    if isinstance(entry, BuiltinHandler):
                        from .builtin_execution import prepare_builtin_data
                        data = prepare_builtin_data(entry, data)
                    prepared.append((entry, tuple(group), data))
                except (Exception, SystemExit) as exc:
                    errors.update({key: str(exc) or type(exc).__name__
                                   for key in group})
    except (Exception, SystemExit) as exc:
        errors.update({key: str(exc) or type(exc).__name__
                       for key in selected or ('selection',)})
    if errors:
        report = BatchApplyResult(selected, routes, errors=errors)
        return Result(False, data=report,
                      error='Batch preflight failed; no handler was executed')
    if _progress is not None:
        _progress.plan_ready(len(prepared))
    results = []
    for entry, group, data in prepared:
        if _progress is not None:
            _progress.handler_started(entry.name)
        # Detached runners share this catalog snapshot, not modules/data/cache
        # from another invocation. The existing named boundary catches errors.
        child = type(runner)(data=data, uid=runner.uid, force=runner.force,
                             registrations=[])
        child._catalog = runner._catalog
        child._registrations = runner._registrations
        child._discovered = runner._discovered
        result = child.run(entry.name, keys=list(group))
        results.append(HandlerApplyResult(entry.name, group, result))
        if _progress is not None:
            _progress.handler_finished(entry.name, result)
    report = BatchApplyResult(selected, routes, tuple(results))
    error = None if report else (
        'Batch did not confirm complete application: ' + report.status)
    return Result(bool(report), data=report, error=error)
