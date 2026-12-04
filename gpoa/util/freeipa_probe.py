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

"""Check that the FreeIPA server exposes a configured Group Policy Master."""

import sys

from gpoa_lib.util.logging import configure_cli_logging, log


def check_policy_server():
    from ipalib import api

    if not api.isdone('bootstrap'):
        api.bootstrap(context='cli')
    if not api.isdone('finalize'):
        api.finalize()
    api.Backend.rpcclient.connect()
    try:
        if not hasattr(api.Command, 'gpmaster_show_pdc'):
            raise RuntimeError('FreeIPA server has no Group Policy API; run ipa-gpo-install')

        master = api.Command.gpmaster_show_pdc()
        server = master.get('result', {}).get('pdc_emulator')
        if not isinstance(server, str) or not server.strip() or \
                server.strip().lower() == 'not configured':
            raise RuntimeError('FreeIPA Group Policy Master has no policy server')

        return server.strip()
    finally:
        api.Backend.rpcclient.disconnect()


def main():
    configure_cli_logging()
    try:
        check_policy_server()
    except Exception as exc:
        log('E95', {'error_type': type(exc).__name__, 'error': str(exc)})
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
