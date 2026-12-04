#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2020 BaseALT Ltd.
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

import datetime
import gettext
import json
import logging
from pathlib import Path

from ..messages import message_with_code


def configure_cli_logging(level=None, *, locale_dir=None):
    """Set CLI defaults without replacing an embedding application's handlers."""
    logging.basicConfig(level=level, format='%(message)s')
    if locale_dir is None:
        root = Path(__file__).resolve().parents[2]
        locale_dir = root / 'gpoa' / 'locale'
        if not locale_dir.is_dir():
            locale_dir = root.parent / 'gpoa' / 'locale'
    gettext.bindtextdomain('gpoa', str(locale_dir))
    gettext.textdomain('gpoa')


class encoder(json.JSONEncoder):
    def default(self, obj):
        result = super(encoder, self)
        result = result.default(obj)

        if isinstance(obj, set):
            result = tuple(obj)

        return result


class slogm(object):
    '''
    Structured log message class
    '''
    def __init__(self, message, kwargs=None):
        self.message = message
        self.kwargs = kwargs if kwargs is not None else {}

    def __str__(self):
        now = str(datetime.datetime.now().isoformat(sep=' ', timespec='milliseconds'))
        args = {}
        args.update(self.kwargs)
        if args:
            result = '{}|{}|{}'.format(now, self.message, args)
        else:
            result = '{}|{}'.format(now, self.message)

        return result

def log(message_code, data=None):
    # New simplified format: message_code can be a single character for level
    # and data should contain the actual message
    if isinstance(message_code, str) and len(message_code) == 1:
        # Simple level-based logging with message in data
        mtype = message_code

        if data and isinstance(data, dict):
            # Extract message from data
            message = data.get('message', 'No message provided')
            plugin_name = data.get('plugin', 'UnknownPlugin')
            log_data = data.get('data', {})

            # Format the log message
            log_message = f"[{plugin_name}] {message}"
            if log_data:
                log_message += f" | {log_data}"

            if 'I' == mtype:
                logging.info(slogm(log_message, data))
            elif 'W' == mtype:
                logging.warning(slogm(log_message, data))
            elif 'E' == mtype:
                logging.error(slogm(log_message, data))
            elif 'F' == mtype:
                logging.fatal(slogm(log_message, data))
            elif 'D' == mtype:
                logging.debug(slogm(log_message, data))
            else:
                logging.info(slogm(log_message, data))
            return

    # Fallback to old format for compatibility
    mtype = message_code[0] if isinstance(message_code, str) and len(message_code) > 0 else 'E'

    if 'I' == mtype:
        logging.info(slogm(message_with_code(message_code), data))
        return
    if 'W' == mtype:
        logging.warning(slogm(message_with_code(message_code), data))
        return
    if 'E' == mtype:
        logging.error(slogm(message_with_code(message_code), data))
        return
    if 'F' == mtype:
        logging.fatal(slogm(message_with_code(message_code), data))
        return
    if 'D' == mtype:
        logging.debug(slogm(message_with_code(message_code), data))
        return

    logging.error(slogm(message_with_code(message_code), data))
