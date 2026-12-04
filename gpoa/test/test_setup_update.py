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

import importlib.machinery
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import Mock, patch


def load_setup():
    path = Path(__file__).resolve().parents[1] / 'gpupdate-setup'
    loader = importlib.machinery.SourceFileLoader('setup_under_test', str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


class SetupUpdateTests(unittest.TestCase):
    def test_update_defaults_are_unspecified(self):
        module = load_setup()
        with patch('sys.argv', ['gpupdate-setup', 'update']):
            args = module.parse_arguments()
        self.assertIsNone(args.backend)
        self.assertIsNone(args.local_policy)

    def test_update_failure_does_not_publish_requested_sources(self):
        module = load_setup()
        for backend in ('samba', 'freeipa', 'local'):
            config = Mock()
            config.get_backend.return_value = backend
            with patch.object(module, 'GPConfig', return_value=config), \
                    patch.object(module, 'get_default_policy_name', return_value='default'), \
                    patch.object(module.os.path, 'isdir', return_value=True), \
                    patch.object(module, 'validate_policy_name', return_value=True), \
                    patch.object(module, 'runcmd', return_value=(0, '')), \
                    patch.object(module, 'verify_freeipa_cifs'), \
                    patch.object(module, 'verify_freeipa_server'), \
                    patch.object(module, 'run_checked', side_effect=RuntimeError('stop')), \
                    patch.object(module, 'disable_gp'):
                with self.assertRaisesRegex(RuntimeError, 'stop'):
                    module.act_update(None, None)
                config.set_backend.assert_not_called()
                config.set_local_policy_template.assert_not_called()
                with self.assertRaisesRegex(RuntimeError, 'stop'):
                    module.act_update('custom', 'local')
                config.set_backend.assert_not_called()
                config.set_local_policy_template.assert_not_called()

    def test_successful_update_accepts_explicit_overrides(self):
        module = load_setup()
        config = Mock()
        with patch.object(module, 'GPConfig', return_value=config), \
                patch.object(module, 'get_default_policy_name', return_value='default'), \
                patch.object(module.os.path, 'isdir', return_value=True), \
                patch.object(module, 'validate_policy_name', return_value=True), \
                patch.object(module, 'run_checked'), \
                patch.object(module, 'require_unit_enabled'):
            module.act_update('custom', 'local')
        config.set_backend.assert_called_once_with('local')
        config.set_local_policy_template.assert_called_once_with('custom')
