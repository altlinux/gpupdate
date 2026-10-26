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

"""Exercise real status process/transport boundaries with trusted fixtures."""

import os
import json
import signal
import subprocess
import sys
from pathlib import Path
import tempfile
import time
import unittest

from gpoa_lib.plugin_registration import PluginRegistration
from gpoa_lib.status_execution import execute_status


BRANCH = 'Software/Example/Status'
KEY = BRANCH + '/Flag'
CHECKER = '''
from pathlib import Path
from gpoa_lib import FrontendPlugin
from gpoa_lib.plugin_status import PluginStatusItem, PluginStatusResult
class Probe(FrontendPlugin):
    def run(self):
        raise AssertionError('application must not run')
    def _status(self):
        desired = self.dict_dconf_db['Software/Example/Status']['Flag']
        observed = Path(desired['path']).read_text()
        status = 'compliant' if observed == desired['expected'] else 'non_compliant'
        return PluginStatusResult('Probe', status, [PluginStatusItem(
            'Software/Example/Status/Flag', status,
            detail='' if status == 'compliant' else 'File contents differ')],
            detail='' if status == 'compliant' else 'File contents differ')
def create_status_checker(data, *, username=None, registry_path=None, execution_context=None):
    return Probe(data, username, None, registry_path, execution_context=execution_context)
def create_machine_applier(*args, **kwargs):
    raise AssertionError('application factory must not run')
'''


class StatusExecutionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.path = self.directory / 'observed'
        self.path.write_text('secure')
        self.module = self.directory / 'fixture.py'
        self.module.write_text(CHECKER)
        self.registration = PluginRegistration('example', 'fixture', (BRANCH,),
                                               status_factory='create_status_checker')
        self.data = {BRANCH: {'Flag': {'path': str(self.path), 'expected': 'secure'}}}

    def execute(self, **kwargs):
        kwargs.setdefault('data', self.data)
        kwargs.setdefault('plugin_dir', self.directory)
        return execute_status(self.registration, **kwargs)

    def test_native_worker_observes_fresh_state_without_application(self):
        report = self.execute(keys=[KEY])
        self.assertTrue(report.is_compliant, report.detail)
        self.assertEqual(report.name, 'example')
        self.assertEqual([item.key for item in report.items], [KEY])
        self.path.write_text('drift')
        report = self.execute(keys=[KEY])
        self.assertEqual(report.status, 'non_compliant')
        self.assertEqual(self.path.read_text(), 'drift')
        self.assertFalse((self.directory / '__pycache__').exists())

    def test_timeout_retains_the_selection_established_before_the_checker(self):
        self.module.write_text(CHECKER.replace("observed = Path(desired['path']).read_text()",
                                              "import time; time.sleep(20)\n        observed = ''"))
        start = time.monotonic()
        report = self.execute(timeout=1.5)
        self.assertEqual(report.status, 'error')
        self.assertEqual([item.key for item in report.items], [KEY])
        self.assertLess(time.monotonic() - start, 2.5)

    def test_absent_opt_in_does_not_import_or_even_serialize_the_source(self):
        marker = self.directory / 'imported'
        self.module.write_text('from pathlib import Path\nPath(' + repr(str(marker)) + ').touch()')
        legacy = PluginRegistration('example', 'fixture', (BRANCH,), file_cache=True)
        report = execute_status(legacy, data=object(), plugin_dir=self.directory)
        self.assertEqual(report.status, 'not_implemented')
        self.assertFalse(marker.exists())

    def test_import_factory_constructor_and_checker_failures_do_not_expose_secrets(self):
        sources = ["raise RuntimeError('secret-sentinel')",
                   CHECKER.replace('return Probe(data, username, None, registry_path, execution_context=execution_context)',
                                   "raise SystemExit('secret-sentinel')"),
                   CHECKER.replace('class Probe(FrontendPlugin):', 'class Probe(FrontendPlugin):\n'
                                   "    def __init__(self, *args, **kwargs):\n        raise RuntimeError('secret-sentinel')"),
                   CHECKER.replace("observed = Path(desired['path']).read_text()", "raise RuntimeError('secret-sentinel')"),
                   CHECKER.replace('def _status(self):', 'def status(self):').replace(
                       "observed = Path(desired['path']).read_text()", "raise SystemExit('secret-sentinel')")]
        for source in sources:
            with self.subTest(source=sources.index(source)):
                self.module.write_text(source)
                report = self.execute()
                self.assertEqual(report.status, 'error')
                self.assertEqual([item.key for item in report.items], [KEY])
                self.assertNotIn('secret-sentinel', json.dumps(report.to_dict()))

    def test_import_factory_and_constructor_are_also_deadline_bounded(self):
        for source in ('import time\ntime.sleep(20)\n' + CHECKER,
                       CHECKER.replace('return Probe(data, username, None, registry_path, execution_context=execution_context)',
                                       'import time; time.sleep(20)'),
                       CHECKER.replace('class Probe(FrontendPlugin):', 'class Probe(FrontendPlugin):\n'
                                       '    def __init__(self, *args, **kwargs):\n        import time; time.sleep(20)')):
            with self.subTest(source=source[:60]):
                self.module.write_text(source)
                start = time.monotonic()
                report = self.execute(timeout=1.2)
                self.assertEqual(report.status, 'error')
                self.assertIn('deadline', report.detail)
                self.assertLess(time.monotonic() - start, 2.5)

    def test_source_read_is_deadline_bounded_and_never_falls_back(self):
        database = self.directory / 'blocked'
        os.mkfifo(database)
        report = self.execute(data=None, db_name='blocked', db_dir=self.directory, timeout=1.2)
        self.assertEqual(report.status, 'error')
        self.assertIn('deadline', report.detail)
        report = self.execute(data={}, db_name='blocked', db_dir=self.directory)
        self.assertEqual(report.status, 'error')
        self.assertIn('source', report.detail)

    def test_dead_workers_signals_bad_frames_and_output_floods_are_errors(self):
        sources = ['import os\nos._exit(0)',
                   'import os, signal\nos.kill(os.getpid(), signal.SIGTERM)',
                   'import os, sys\nos.write(int(sys.argv[1]), (2**32).to_bytes(8, "big")); os._exit(0)',
                   'import os, sys\nos.write(int(sys.argv[1]), b"\\x00" * 8); os._exit(0)',
                   'print("secret-sentinel" * 100000, flush=True)\n' + CHECKER]
        for source in sources:
            with self.subTest(source=source[:40]):
                self.module.write_text(source)
                report = self.execute(timeout=2)
                self.assertEqual(report.status, 'error')
                self.assertNotIn('secret-sentinel', json.dumps(report.to_dict()))

    def test_fresh_interpreter_does_not_reuse_import_time_observations(self):
        source = CHECKER.replace('class Probe(FrontendPlugin):',
                                 'at_import = Path(' + repr(str(self.path)) + ').read_text()\nclass Probe(FrontendPlugin):')
        self.module.write_text(source.replace("observed = Path(desired['path']).read_text()", 'observed = at_import'))
        self.assertTrue(self.execute().is_compliant)
        self.path.write_text('drift')
        self.assertEqual(self.execute().status, 'non_compliant')

    def test_descendant_holding_the_pipe_is_stopped_without_waiting_for_eof(self):
        source = CHECKER.replace('from pathlib import Path',
            'import os, time\nfrom pathlib import Path\nchild = os.fork()\n'
            'if child == 0:\n    time.sleep(20)\n    os._exit(0)')
        prefix, suffix = source.rsplit("detail='' if status == 'compliant' else 'File contents differ')", 1)
        source = prefix + "detail='' if status == 'compliant' else 'File contents differ', metadata={'child': child})" + suffix
        self.module.write_text(source)
        start = time.monotonic()
        report = self.execute(timeout=2)
        self.assertTrue(report.is_compliant, report.detail)
        self.assertLess(time.monotonic() - start, 2)
        stat = Path('/proc') / str(report.metadata['child']) / 'stat'
        if stat.exists():
            self.assertIn(stat.read_text().rsplit(') ', 1)[1].split()[0], ('Z', 'X'))

    def test_wire_rejects_duplicate_fields_deep_json_and_false_coverage(self):
        valid = {'schema_version': 1, 'name': 'example', 'status': 'compliant', 'detail': '', 'metadata': {},
                 'items': [{'key': 'Software/Foreign/Flag', 'status': 'compliant', 'detail': '', 'data': {}}]}
        for payload in (b'{"status":"compliant","status":"error"}',
                        b'[' * 1000 + b'0' + b']' * 1000,
                        b'{"x":' + b'1' * 10000 + b'}',
                        b'{"x":NaN}', json.dumps(valid).encode()):
            with self.subTest(payload=payload[:40]):
                self.module.write_text('import os, sys\npayload = ' + repr(payload) + '\n'
                    'os.write(int(sys.argv[1]), len(payload).to_bytes(8, "big") + payload)\nos._exit(0)')
                report = self.execute()
                self.assertEqual(report.status, 'error')
                self.assertFalse(any(item.key.startswith('Software/Foreign') for item in report.items))

    def test_invalid_input_and_timeouts_do_not_escape_or_use_copy_hooks(self):
        for timeout in (False, 0, -1, float('nan'), float('inf'), '5', 10**1000):
            with self.subTest(timeout_type=type(timeout).__name__):
                self.assertEqual(self.execute(timeout=timeout).status, 'error')
        cycle = []
        cycle.append(cycle)
        for value in (object(), float('nan'), cycle, {'object': object()}, [0] * (1024 * 1024 + 1)):
            with self.subTest(value_type=type(value).__name__):
                self.assertEqual(self.execute(data={BRANCH: {'Flag': value}}).status, 'error')

    def test_cancellation_propagates_after_the_owned_worker_is_reaped(self):
        self.module.write_text('import time\ntime.sleep(20)\n' + CHECKER)
        program = '''
from gpoa_lib.plugin_registration import PluginRegistration
from gpoa_lib.status_execution import execute_status
try:
    execute_status(PluginRegistration('example', 'fixture', (%r,), status_factory='create_status_checker'),
                   data=%r, plugin_dir=%r)
except KeyboardInterrupt:
    print('cancelled', flush=True)
else:
    raise SystemExit('cancellation was swallowed')
''' % (BRANCH, self.data, str(self.directory))
        child = subprocess.Popen([sys.executable, '-B', '-c', program], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, start_new_session=True)
        worker = None
        try:
            children = Path('/proc') / str(child.pid) / 'task' / str(child.pid) / 'children'
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                pids = children.read_text().split() if children.exists() else []
                for pid in pids:
                    try:
                        args = Path('/proc', pid, 'cmdline').read_bytes().split(b'\0')
                    except OSError:
                        continue
                    if any(arg.endswith(b'/status_worker.py') for arg in args):
                        worker = int(pid)
                        break
                if worker is not None:
                    break
                time.sleep(0.01)
            self.assertIsNotNone(worker)
            child.send_signal(signal.SIGINT)
            out, err = child.communicate(timeout=3)
            self.assertEqual(child.returncode, 0, err.decode())
            self.assertEqual(out.strip(), b'cancelled')
            self.assertFalse(Path('/proc', str(worker)).exists(), 'worker was not reaped')
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=3)
            child.stdout.close()
            child.stderr.close()
