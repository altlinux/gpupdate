# GPOA - GPO Applier for Linux
# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from gpoa_lib.util.dc_lookup import lookup_dc
from gpoa_lib.util import dc_lookup


class ControllerLookupTests(unittest.TestCase):
    def loadparm(self):
        return SimpleNamespace(configfile=None, get=lambda key: 'EXAMPLE.TEST')

    def test_native_worker_timeout_is_enforced_without_a_live_domain(self):
        started = time.monotonic()
        with patch('gpoa_lib.util.dc_lookup._LOOKUP_SCRIPT',
                   'import time; time.sleep(30)'):
            with self.assertRaises(TimeoutError):
                lookup_dc(self.loadparm(), server='dc.example.test', timeout=0.15)
        self.assertLess(time.monotonic() - started, 3)

    def test_worker_returns_only_controller_and_domain_information(self):
        script = '''import json, sys
assert sys.argv[2] == 'EXAMPLE.TEST'
assert sys.argv[3] == 'dc.example.test'
print(json.dumps({'server': 'dc.example.test', 'domain': 'example.test'}))
'''
        with patch('gpoa_lib.util.dc_lookup._LOOKUP_SCRIPT', script):
            self.assertEqual(lookup_dc(self.loadparm(), server='dc.example.test', timeout=3),
                             {'server': 'dc.example.test', 'domain': 'example.test'})

    def test_worker_constructs_the_real_samba_net_without_network_access(self):
        # Keep native construction and LoadParm parsing. Only CLDAP I/O is
        # replaced, so this catches Samba binding signature incompatibilities.
        replacement = '''from samba.net import Net as NativeNet
from types import SimpleNamespace
def Net(*args, **kwargs):
    native = NativeNet(*args, **kwargs)
    return SimpleNamespace(finddc=lambda **kw: SimpleNamespace(
        pdc_dns_name='dc.example.test', dns_domain='example.test'))
'''
        script = dc_lookup._LOOKUP_SCRIPT.replace('from samba.net import Net', replacement)
        with patch('gpoa_lib.util.dc_lookup._LOOKUP_SCRIPT', script):
            self.assertEqual(lookup_dc(self.loadparm(), server='dc.example.test', timeout=3),
                             {'server': 'dc.example.test', 'domain': 'example.test'})

    def test_worker_error_and_foreign_domain_are_rejected(self):
        for script in ('raise SystemExit(1)',
                       '''print('{"server":"dc.foreign.test","domain":"foreign.test"}')'''):
            with self.subTest(script=script), \
                    patch('gpoa_lib.util.dc_lookup._LOOKUP_SCRIPT', script):
                with self.assertRaises(OSError):
                    lookup_dc(self.loadparm(), timeout=3)

    def test_invalid_timeout_does_not_start_a_worker(self):
        with patch('gpoa_lib.util.dc_lookup.subprocess.Popen') as start:
            for timeout in (0, -1, float('nan'), float('inf')):
                with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                    lookup_dc(self.loadparm(), timeout=timeout)
            start.assert_not_called()
