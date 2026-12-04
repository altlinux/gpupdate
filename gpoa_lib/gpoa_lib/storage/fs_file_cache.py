#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2021-2025 BaseALT Ltd. <org@basealt.ru>
# Copyright (C) 2021 Igor Chudov <nir@nir.org.ru>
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
import os.path
from pathlib import Path
import tempfile

import smbc
from ..util.exceptions import NotUNCPathError
from ..util.logging import log
from ..util.paths import UNCPath, file_cache_dir, file_cache_path_home
from ..util.util import get_machine_name


class fs_file_cache:
    # Each read may require a synchronous SMB round trip.
    __read_blocksize = 64 * 1024

    def __init__(self, cache_name, username = None):
        self.cache_name = cache_name
        self.username = username
        if username and username != get_machine_name():
            try:
                self.storage_uri = file_cache_path_home(username)
            except Exception as exc:
                log('D323', {'username': username, 'exc': str(exc)})
                self.storage_uri = file_cache_dir()
        else:
            self.storage_uri = file_cache_dir()
        logdata = {'cache_file': self.storage_uri}
        log('D20', logdata)
        self.samba_context = smbc.Context(use_kerberos=1)
                #, debug=10)

    def store(self, uri, destfile = None, *, checked=False):
        try:
            uri_path = UNCPath(uri)
            if not destfile:
                file_name = os.path.basename(uri_path.get_path())
                file_path = os.path.dirname(uri_path.get_path())
                destdir = Path('{}/{}/{}'.format(self.storage_uri,
                    uri_path.get_domain(),
                    file_path))
            else:
                destdir = destfile.parent
        except NotUNCPathError:
            if checked:
                raise
            return None

        except Exception as exc:
            logdata = {'exception': str(exc)}
            log('D144', logdata)
            raise exc

        if not destdir.exists():
            destdir.mkdir(parents=True, exist_ok=True)

        if not destfile:
            destfile = Path('{}/{}/{}'.format(self.storage_uri,
                uri_path.get_domain(),
                uri_path.get_path()))

        tmpfile = None
        file_handler = None
        try:
            fd, tmpfile = tempfile.mkstemp(prefix='.' + destfile.name, dir=destdir)
            df = os.fdopen(fd, 'wb')
            try:
                file_handler = self.samba_context.open(str(uri_path), os.O_RDONLY)
                while True:
                    data = file_handler.read(self.__read_blocksize)
                    if not data:
                        break
                    df.write(data)
            finally:
                try:
                    if file_handler is not None:
                        file_handler.close()
                except Exception as exc:
                    log('D321', {'exc': str(exc)})
                df.close()
            os.rename(tmpfile, destfile)
            os.chmod(destfile, 0o644)
            return destfile if checked else None
        except Exception as exc:
            logdata = {'exception': str(exc)}
            log('W25', logdata)
            if tmpfile is not None:
                try:
                    Path(tmpfile).unlink(missing_ok=True)
                except OSError as cleanup_error:
                    log('D321', {'exc': str(cleanup_error)})
            if checked:
                raise

    def copy_to(self, uri, output):
        '''Stream SMB contents to a caller-owned descriptor without chmod/rename.'''
        uri_path = UNCPath(uri)
        source = self.samba_context.open(str(uri_path), os.O_RDONLY)
        try:
            while True:
                data = source.read(self.__read_blocksize)
                if not data:
                    break
                output.write(data)
        finally:
            source.close()

    def get(self, uri):
        destfile = uri
        try:
            uri_path = UNCPath(uri)
            file_name = os.path.basename(uri_path.get_path())
            file_path = os.path.dirname(uri_path.get_path())
            destfile = Path('{}/{}/{}'.format(self.storage_uri,
                uri_path.get_domain(),
                uri_path.get_path()))
        except NotUNCPathError as exc:
            logdata = {'path': str(exc)}
            log('D62', logdata)
        except Exception as exc:
            logdata = {'exception': str(exc)}
            log('E36', logdata)
            raise exc
        if Path(destfile).exists():
            return str(destfile)
        else:
            return None

    def get_ls_smbdir(self, uri, *, checked=False):
        type_file_smb = 8
        try:
            uri_path = UNCPath(uri)
            opendir = self.samba_context.opendir(str(uri_path))
            try:
                ls_obj = opendir.getdents()
            finally:
                # smbc.Dir has no close(); its destructor closes the native handle.
                del opendir
            ls = [obj.name for obj in ls_obj if obj.smbc_type == type_file_smb]
            return ls
        except Exception as exc:
            if checked:
                raise
            if Path(uri).exists():
                return None
            logdata = {'exception': str(exc)}
            log('W12', logdata)
            return None
