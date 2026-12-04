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

"""SDK progress observes application without changing its execution contract."""

import copy
from dataclasses import FrozenInstanceError
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from gpoa_lib import ApplierPluginRunner


FIRST = 'Software/Example/ProgressFirst'
SECOND = 'Software/Example/ProgressSecond'


class ProgressTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.trace = self.directory / 'trace'
        install = patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', self.directory)
        install.start()
        self.addCleanup(install.stop)
        self.data = {FIRST: {'Flag': 'private-policy-sentinel'}, SECOND: {'Flag': 2}}
        self.keys = [FIRST + '/Flag', SECOND + '/Flag']
        self.install('first', FIRST)
        self.install('second', SECOND)

    def install(self, name, branch, result=None, extra=''):
        result = result or (
            'ApplierResult.applied(' + repr(name) + ', ['
            'ItemStatus(section + "/" + leaf, "set", "success") '
            'for section, values in self.dict_dconf_db.items() for leaf in values])')
        source = f'''
from pathlib import Path
from gpoa_lib import FrontendPlugin, ApplierResult, ItemStatus
registry_branches = ({branch!r},)
selection_mode = 'exact'
activation_contract = 'context'
def record(kind):
    with Path({str(self.trace)!r}).open('a') as stream:
        stream.write(kind + ':{name}\\n')
class Probe(FrontendPlugin):
    def run(self):
        record('apply')
        return {result}
def create_machine_applier(data, username=None, fs_file_cache=None, *, execution_context=None):
    record('create')
    assert execution_context.activation == 'explicit'
    return Probe(data, username, fs_file_cache, execution_context=execution_context)
{extra}
'''
        (self.directory / (name + '.py')).write_text(source)

    def runner(self, **kwargs):
        kwargs.setdefault('data', self.data)
        return ApplierPluginRunner(**kwargs)

    def trace_lines(self):
        return self.trace.read_text().splitlines() if self.trace.exists() else []

    def execute(self, progress=None, **kwargs):
        self.trace.unlink(missing_ok=True)
        result = self.runner().run(progress=progress, **kwargs)
        return result, self.trace_lines()

    def test_named_events_use_canonical_handler_and_keep_original_result(self):
        from gpoa_lib import ProgressEvent
        events = []
        result, trace = self.execute(events.append, plugin_name='FIRST', keys=[self.keys[0]])
        self.assertTrue(result, result.error)
        self.assertEqual(trace, ['create:first', 'apply:first'])
        self.assertEqual([event.kind for event in events], [
            'operation_started', 'handler_started', 'handler_finished', 'operation_finished'])
        self.assertTrue(all(isinstance(event, ProgressEvent) for event in events))
        self.assertEqual(events[1].handler, 'first')
        self.assertEqual((events[1].completed, events[1].total), (0, 1))
        self.assertEqual((events[-1].completed, events[-1].total), (1, 1))
        self.assertEqual((events[-1].ok, events[-1].status), (result.ok, result.data.status))

    def test_batch_has_one_operation_no_nested_events_and_one_source_read(self):
        events = []
        runner = self.runner()
        with patch.object(runner, '_read_data', return_value=copy.deepcopy(self.data)) as read:
            result = runner.run(keys=self.keys, progress=events.append)
        self.assertTrue(result, result.error)
        self.assertEqual([event.kind for event in events], [
            'operation_started', 'plan_ready', 'handler_started', 'handler_finished',
            'handler_started', 'handler_finished', 'operation_finished'])
        self.assertEqual([event.handler for event in events if event.kind == 'handler_started'],
                         ['first', 'second'])
        self.assertEqual([event.completed for event in events], [0, 0, 0, 1, 1, 2, 2])
        self.assertIsNone(events[0].total)
        self.assertEqual([event.total for event in events[1:]], [2] * 6)
        self.assertEqual(self.trace_lines(), ['create:first', 'apply:first',
                                             'create:second', 'apply:second'])
        read.assert_called_once_with()

    def test_none_and_noop_callbacks_have_identical_results_and_side_effects(self):
        original = copy.deepcopy(self.data)
        plain, plain_trace = self.execute(keys=self.keys)
        observed, observed_trace = self.execute(lambda event: None, keys=self.keys)
        self.assertEqual(observed.data.to_dict(), plain.data.to_dict())
        self.assertEqual(observed.ok, plain.ok)
        self.assertEqual(observed.error, plain.error)
        self.assertEqual(observed_trace, plain_trace)
        self.assertEqual(self.data, original)

    def test_absent_callback_does_not_allocate_an_observer_or_operation_id(self):
        with patch('gpoa_lib.progress._ProgressEmitter', side_effect=AssertionError('observer')), \
                patch('gpoa_lib.progress.uuid.uuid4', side_effect=AssertionError('operation id')):
            self.assertTrue(self.runner().run(keys=self.keys))
            self.assertTrue(self.runner().run('first', keys=[self.keys[0]], progress=None))

    def test_events_are_immutable_detached_and_contain_no_policy_or_error_text(self):
        self.install('first', FIRST,
                     "ApplierResult.failed('first', 'private-error-sentinel')")
        events = []
        result = self.runner().run('first', keys=[self.keys[0]], progress=events.append)
        self.assertFalse(result)
        for event in events:
            with self.assertRaises(FrozenInstanceError):
                event.completed = 100
            data = event.to_dict()
            data['completed'] = 100
            self.assertNotEqual(event.completed, 100)
            self.assertEqual(data['schema_version'], 1)
            self.assertEqual(data['unit'], 'handlers')
        serialized = json.dumps([event.to_dict() for event in events])
        self.assertNotIn('private-policy-sentinel', serialized)
        self.assertNotIn('private-error-sentinel', serialized)
        self.assertNotIn('error', events[-1].to_dict())

    def test_operation_ids_and_sequences_are_local_to_each_call(self):
        events = []
        runner = self.runner()
        for unused in range(2):
            self.assertTrue(runner.run(keys=self.keys, progress=events.append))
        first, second = events[:7], events[7:]
        self.assertNotEqual(first[0].operation_id, second[0].operation_id)
        for selection in (first, second):
            self.assertEqual(len({event.operation_id for event in selection}), 1)
            self.assertEqual([event.sequence for event in selection], list(range(1, 8)))

    def test_callback_failure_at_every_stage_does_not_change_application(self):
        plain, plain_trace = self.execute(keys=self.keys)
        for kind in ('operation_started', 'plan_ready', 'handler_started',
                     'handler_finished', 'operation_finished'):
            for error in (RuntimeError, SystemExit):
                received = []
                def callback(event):
                    received.append(event.kind)
                    if event.kind == kind:
                        raise error('private-callback-sentinel')
                with self.subTest(kind=kind, error=error.__name__):
                    result, trace = self.execute(callback, keys=self.keys)
                    self.assertEqual(result.data.to_dict(), plain.data.to_dict())
                    self.assertEqual((result.ok, result.error), (plain.ok, plain.error))
                    self.assertEqual(trace, plain_trace)
                    self.assertEqual(received[-1], kind)

    def test_callback_delivery_failure_does_not_write_stdout_or_stderr(self):
        def callback(event):
            raise BrokenPipeError('private-callback-sentinel')
        with patch('sys.stdout', new_callable=io.StringIO) as out, \
                patch('sys.stderr', new_callable=io.StringIO) as err:
            result = self.runner().run(keys=self.keys, progress=callback)
        self.assertTrue(result, result.error)
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue(), '')

    def test_callback_return_false_is_not_cancellation_and_observer_failure_is_not_sticky(self):
        runner = self.runner()
        self.assertTrue(runner.run(keys=self.keys, progress=lambda event: False))
        def broken(event):
            raise ValueError('observer only')
        self.assertTrue(runner.run(keys=self.keys, progress=broken))
        events = []
        self.assertTrue(runner.run(keys=self.keys, progress=events.append))
        self.assertEqual(events[-1].kind, 'operation_finished')

    def test_invalid_and_async_callbacks_are_rejected_before_source_reads(self):
        async def asynchronous(event):
            pass
        async def async_generator(event):
            yield event
        class AsyncCallable:
            async def __call__(self, event):
                pass
        for callback in (False, 1, 'module.function', {}, [], object(),
                         asynchronous, async_generator, AsyncCallable()):
            runner = self.runner()
            with self.subTest(callback=type(callback).__name__), \
                    patch.object(runner, '_read_data') as read, \
                    patch.object(runner, 'create') as create:
                with self.assertRaises(TypeError):
                    runner.run(keys=self.keys, progress=callback)
                read.assert_not_called()
                create.assert_not_called()
        self.assertEqual(self.trace_lines(), [])

    def test_unexpected_coroutine_return_is_closed_without_changing_result(self):
        returned = []
        async def asynchronous():
            raise AssertionError('must not be awaited')
        def callback(event):
            value = asynchronous()
            returned.append(value)
            return value
        result = self.runner().run(keys=self.keys, progress=callback)
        self.assertTrue(result, result.error)
        self.assertEqual(len(returned), 1)
        self.assertIsNone(returned[0].cr_frame)

    def test_keyboard_interrupt_is_not_converted_into_a_failed_or_successful_result(self):
        events = []
        def callback(event):
            events.append(event)
            if event.kind == 'handler_finished':
                raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.runner().run(keys=self.keys, progress=callback)
        self.assertEqual(self.trace_lines(), ['create:first', 'apply:first'])
        self.assertNotIn('operation_finished', [event.kind for event in events])

    def test_preflight_errors_do_not_emit_handler_events_or_invent_completion(self):
        selections = [[], self.keys + ['Software/Unknown/Flag'],
                      self.keys + [self.keys[0].lower()], [FIRST + '/Missing']]
        for keys in selections:
            events = []
            with self.subTest(keys=keys):
                result = self.runner().run(keys=keys, progress=events.append)
                self.assertFalse(result)
                self.assertEqual([event.kind for event in events],
                                 ['operation_started', 'operation_finished'])
                self.assertEqual(events[-1].completed, 0)
                self.assertIsNone(events[-1].total)
                self.assertFalse(events[-1].ok)
        self.assertEqual(self.trace_lines(), [])

    def test_unknown_and_unsupported_named_routes_do_not_emit_handler_events(self):
        for name in ('unknown', 'package'):
            events = []
            with self.subTest(name=name):
                result = self.runner().run(name, progress=events.append)
                self.assertFalse(result)
                self.assertEqual([event.kind for event in events],
                                 ['operation_started', 'operation_finished'])
                self.assertEqual(events[-1].completed, 0)

    def test_profile_source_failures_and_whole_branch_rules_are_unchanged(self):
        events = []
        runner = ApplierPluginRunner(registry_profile=True)
        with patch.object(runner, '_read_data', side_effect=OSError('private-source-sentinel')):
            result = runner.run(keys=self.keys, progress=events.append)
        self.assertFalse(result)
        self.assertEqual([event.kind for event in events],
                         ['operation_started', 'operation_finished'])
        self.assertNotIn('private-source-sentinel', json.dumps([event.to_dict() for event in events]))
        path = self.directory / 'first.py'
        path.write_text(path.read_text().replace("selection_mode = 'exact'",
                                               "selection_mode = 'branch'"))
        data = copy.deepcopy(self.data)
        data[FIRST]['Other'] = 'higher layer'
        events = []
        result = self.runner(data=data).run(keys=self.keys, progress=events.append)
        self.assertFalse(result)
        self.assertEqual([event.kind for event in events],
                         ['operation_started', 'operation_finished'])
        self.assertEqual(self.trace_lines(), [])

    def test_failed_construction_finishes_the_attempt_and_other_handlers_continue(self):
        path = self.directory / 'first.py'
        path.write_text(path.read_text().replace("record('create')",
                                               "record('create'); raise RuntimeError('fixture failure')"))
        events = []
        result = self.runner().run(keys=self.keys, progress=events.append)
        self.assertFalse(result)
        finished = [event for event in events if event.kind == 'handler_finished']
        self.assertEqual([event.ok for event in finished], [False, True])
        self.assertEqual([event.completed for event in finished], [1, 2])
        self.assertEqual(self.trace_lines(), ['create:first', 'create:second', 'apply:second'])
        self.assertEqual((events[-1].ok, events[-1].status), (False, 'partial'))

    def test_partial_skipped_and_legacy_results_preserve_their_original_reports(self):
        for expression, status in (
                ("ApplierResult('first', 'partial', [ItemStatus('one', 'set', 'failed')])", 'partial'),
                ("ApplierResult.skipped('first', 'disabled')", 'skipped'),
                ("ApplierResult.not_implemented('first')", 'not_implemented'),
                ('True', 'failed'), ('None', 'failed')):
            self.install('first', FIRST, expression)
            events = []
            with self.subTest(status=status, expression=expression):
                result = self.runner().run('first', progress=events.append)
                self.assertFalse(result)
                self.assertEqual(result.data.status, status)
                self.assertEqual((events[-1].ok, events[-1].status), (False, status))
                self.assertEqual(events[-1].completed, 1)

    def test_applied_label_is_not_mistaken_for_a_confirmed_success(self):
        self.install('first', FIRST,
                     "ApplierResult('first', 'applied', error='private-error-sentinel')")
        events = []
        result = self.runner().run('first', progress=events.append)
        self.assertFalse(result)
        self.assertEqual((events[-1].status, events[-1].ok), ('applied', False))

    def test_unknown_report_status_is_not_exposed_as_progress_text(self):
        self.install('first', FIRST, "ApplierResult('first', 'private-status-sentinel')")
        events = []
        result = self.runner().run('first', progress=events.append)
        self.assertFalse(result)
        self.assertEqual(result.data.status, 'private-status-sentinel')
        self.assertIsNone(events[-1].status)
        self.assertNotIn('private-status-sentinel', json.dumps([event.to_dict() for event in events]))

    def test_observer_allocation_failure_does_not_prevent_application(self):
        events = []
        with patch('gpoa_lib.progress.uuid.uuid4', side_effect=OSError('entropy unavailable')):
            result = self.runner().run(keys=self.keys, progress=events.append)
        self.assertTrue(result, result.error)
        self.assertEqual(events, [])

    def test_progress_never_creates_background_threads(self):
        events = []
        with patch('threading.Thread.start', side_effect=AssertionError('background thread')):
            result = self.runner().run(keys=self.keys, progress=events.append)
        self.assertTrue(result, result.error)

    def test_independent_runners_do_not_share_observer_state(self):
        from concurrent.futures import ThreadPoolExecutor
        events = []
        def execute(unused):
            return self.runner().run(keys=self.keys, progress=events.append)
        with ThreadPoolExecutor(max_workers=2) as callers:
            results = list(callers.map(execute, range(2)))
        self.assertTrue(all(results))
        ids = {event.operation_id for event in events}
        self.assertEqual(len(ids), 2)
        for operation in ids:
            selection = [event for event in events if event.operation_id == operation]
            self.assertEqual([event.sequence for event in selection], list(range(1, 8)))
            self.assertEqual(selection[-1].kind, 'operation_finished')
            self.assertEqual(selection[-1].completed, 2)

    def test_delivery_and_diagnostic_failures_do_not_replace_the_application_result(self):
        def callback(event):
            raise ValueError('private-callback-sentinel')
        with patch('gpoa_lib.progress._LOG.debug', side_effect=RuntimeError('logging failure')):
            result = self.runner().run(keys=self.keys, progress=callback)
        self.assertTrue(result, result.error)
