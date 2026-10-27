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

"""Deterministic post-exit I/O at the real public status/worker boundary."""

import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from gpoa_lib import ApplierPluginRunner, PluginRegistration
from gpoa_lib.test.test_status_execution import BRANCH, CHECKER, KEY


class StatusDrainTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / 'observed'
        self.path.write_text('secure')
        (self.directory / 'fixture.py').write_text(CHECKER)
        self.runner = ApplierPluginRunner(
            data={BRANCH: {'Flag': {'path': str(self.path), 'expected': 'secure'}}},
            registrations=[PluginRegistration('example', 'fixture', (BRANCH,),
                                               status_factory='create_status_checker')])
        plugins = patch('gpoa_lib.applier_plugin_runner.PLUGIN_DIR', self.directory)
        plugins.start()
        self.addCleanup(plugins.stop)

    def observe_exited_output(self, stream, read_output, *, timeout=5.0):
        popen, read, waitid, pipe = subprocess.Popen, os.read, os.waitid, os.pipe
        worker, exited = None, False
        pipes, result_pipe = {}, None

        def create_pipe():
            rfd, wfd = pipe()
            pipes[wfd] = rfd
            return rfd, wfd

        def start(*args, **kwargs):
            nonlocal worker, result_pipe
            result_pipe = pipes[kwargs['pass_fds'][0]]
            worker = popen(*args, **kwargs)
            return worker

        def observe_exit(*args):
            nonlocal exited
            # A scheduler may finish the worker before the caller resumes. Wait
            # for that genuine exit without reaping or fabricating its status.
            deadline = time.monotonic() + 4
            while True:
                event = waitid(*args)
                if event is not None:
                    exited = True
                    return event
                if time.monotonic() >= deadline:
                    raise AssertionError('The real fixture worker did not exit')
                time.sleep(0.001)

        def output(fd, count):
            if exited:
                streams = (stream,) if isinstance(stream, str) else stream
                for name in streams:
                    selected_fd = result_pipe if name == 'result' else getattr(worker, name).fileno()
                    if fd == selected_fd:
                        return read_output(count) if isinstance(stream, str) else read_output(name, count)
            return read(fd, count)

        with patch('gpoa_lib.status_execution.subprocess.Popen', side_effect=start), \
                patch('gpoa_lib.status_execution.os.pipe', side_effect=create_pipe), \
                patch('gpoa_lib.status_execution.os.waitid', side_effect=observe_exit), \
                patch('gpoa_lib.status_execution.os.read', side_effect=output):
            result = self.runner.status('example', keys=[KEY], timeout=timeout)
        self.assertIsNotNone(worker)
        self.assertTrue(exited, 'The scenario never reached a genuine worker exit')
        self.assertIsNotNone(worker.returncode, 'The actual worker was not reaped')
        self.assertEqual(self.path.read_text(), 'secure')
        return result

    def test_continuous_output_after_exit_stops_at_the_combined_byte_limit(self):
        for stream in ('stdout', 'stderr'):
            with self.subTest(stream=stream):
                chunks = []

                def ready(count):
                    # Finite fault injection makes even the broken SDK safe:
                    # the third read proves it continued beyond its 64 KiB cap.
                    if len(chunks) == 3:
                        return b''
                    chunks.append(count)
                    return b'x' * count

                report = self.observe_exited_output(stream, ready)
                self.assertEqual(report.status, 'error')
                self.assertIn('ValueError', report.detail)
                self.assertEqual([item.key for item in report.items], [KEY])
                self.assertTrue(chunks, 'Post-exit output was never read')
                self.assertLessEqual(len(chunks), 2, 'Status kept draining output after exceeding its byte limit')

    def test_small_continuous_output_after_exit_obeys_the_total_deadline(self):
        for stream in ('stdout', 'stderr'):
            with self.subTest(stream=stream):
                timeout = 5.0
                started = time.monotonic()
                reads = []

                def ready(count):
                    # Stay readable past the deadline without approaching the
                    # byte limit. The finite provider cannot hang a broken SDK.
                    if time.monotonic() - started > timeout + 0.4:
                        return b''
                    reads.append(count)
                    time.sleep(0.02)
                    return b'x'

                report = self.observe_exited_output(stream, ready, timeout=timeout)
                self.assertEqual(report.status, 'error')
                self.assertIn('deadline', report.detail)
                self.assertTrue(reads, 'Post-exit output was never read')
                self.assertEqual([item.key for item in report.items], [KEY])
                self.assertLess(time.monotonic() - started, timeout + 1)

    def test_incomplete_continuous_result_frame_obeys_the_total_deadline(self):
        timeout = 5.0
        started = time.monotonic()
        prefix = [(1024 * 1024).to_bytes(8, 'big') + b'{']

        def ready(count):
            if prefix:
                return prefix.pop()
            if time.monotonic() - started > timeout + 0.4:
                return b''
            time.sleep(0.02)
            return b' '

        report = self.observe_exited_output('result', ready, timeout=timeout)
        self.assertEqual(report.status, 'error')
        self.assertIn('deadline', report.detail)
        self.assertFalse(prefix, 'The incomplete post-exit frame was never read')
        self.assertEqual([item.key for item in report.items], [KEY])
        self.assertLess(time.monotonic() - started, timeout + 1)

    def test_stdout_and_stderr_share_one_inclusive_byte_budget(self):
        for extra, expected in ((0, 'compliant'), (1, 'error')):
            with self.subTest(extra=extra):
                output = {'stdout': [b'x' * 32768], 'stderr': [b'x' * (32768 + extra)]}

                def ready(stream, count):
                    return output[stream].pop() if output[stream] else b''

                report = self.observe_exited_output(('stdout', 'stderr'), ready)
                self.assertEqual(report.status, expected)
                self.assertTrue(all(not chunks for chunks in output.values()))
                self.assertEqual([item.key for item in report.items], [KEY])
