# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from gpoa_lib.storage.policy_update_lock import PolicyUpdateBusy, policy_update_lock
from test.test_exit_propagation import load_script


class PolicyUpdateLockTests(unittest.TestCase):
    def test_same_target_cannot_overlap_and_other_targets_can_progress(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary) / 'locks'
            with policy_update_lock(1001, directory=directory):
                with self.assertRaisesRegex(PolicyUpdateBusy, 'user-1001'):
                    with policy_update_lock(1001, directory=directory, timeout=0.01):
                        self.fail('Second User pass acquired the same lock')
                with policy_update_lock(None, directory=directory), \
                        policy_update_lock(1002, directory=directory):
                    pass
            with policy_update_lock(1001, directory=directory):
                pass

    def test_privileged_cli_holds_one_lock_until_the_entire_backend_pass_returns(self):
        cli = load_script('gpoa')
        controller = cli.gpoa_controller.__new__(cli.gpoa_controller)
        controller.username, controller.is_machine = 'fixture', False
        events = []

        @contextmanager
        def guard(uid):
            self.assertEqual(uid, 1001)
            events.append('enter')
            try:
                yield
            finally:
                events.append('leave')

        with patch.object(cli.os, 'geteuid', return_value=0), \
                patch.object(cli, 'get_policy_uid', return_value=1001), \
                patch.object(cli, 'policy_update_lock', guard), \
                patch.object(controller, '_start_backend', side_effect=lambda: events.append('apply')):
            controller.start_backend()
        self.assertEqual(events, ['enter', 'apply', 'leave'])
