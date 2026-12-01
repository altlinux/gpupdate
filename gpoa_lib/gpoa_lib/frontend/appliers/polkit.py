#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2019-2025 BaseALT Ltd.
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

import os
from pathlib import Path
import stat
import jinja2

from ...util.logging import log
from ...util.atomic_files import publish_files

class polkit:
    __template_path = '/usr/share/gpupdate/templates'
    __policy_dir    = '/etc/polkit-1/rules.d'
    __template_loader = jinja2.FileSystemLoader(searchpath=__template_path)
    __template_environment = jinja2.Environment(loader=__template_loader)

    def __init__(self, template_name, arglist, username=None, *, output_namespace='policy'):
        if output_namespace not in ('policy', 'api'):
            raise ValueError('Unknown Polkit output namespace')
        self.template_name = template_name
        self.args = arglist
        self.username = username
        self.infilename = '{}.rules.j2'.format(self.template_name)
        output_name = ('49-z-gpupdate-api-' if output_namespace == 'api' else '') + self.template_name
        if self.username:
            self.outfile = os.path.join(self.__policy_dir, '{}.{}.rules'.format(output_name, self.username))
        else:
            self.outfile = os.path.join(self.__policy_dir, '{}.rules'.format(output_name))

    def _is_empty(self):
        for key, item in self.args.items():
            if key == 'User':
                continue
            elif item:
                return False
        return True

    def generate(self):
        try:
            path = Path(self.outfile)
            try:
                info = path.lstat()
            except FileNotFoundError:
                info = None
            if self._is_empty():
                if info is not None:
                    if not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                        raise ValueError('Polkit cleanup target is not a rule file')
                    path.unlink()
                return
            template = self.__template_environment.get_template(self.infilename)
            content = template.render(**self.args).encode('utf-8')
            original = None
            if info is not None:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError('Polkit output is not a regular dedicated file')
                original = path.read_bytes()
            publish_files({path: content}, expected={path: original}, preserve_times=False)
            log('D77', {'file': self.outfile})
        except Exception as exc:
            log('E44', {'file': self.outfile, 'error_type': type(exc).__name__})
            raise RuntimeError('Polkit rule publication failed') from exc
