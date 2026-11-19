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


from gpt.gpt import get_local_gpt
from storage import registry_factory
from storage.dconf_registry import Dconf_registry
from util.util import get_policy_uid

from .applier_backend import applier_backend


class nodomain_backend(applier_backend):
    strict_policy_retrieval = False

    def __init__(self, username=None, is_machine=True):
        self.storage = registry_factory()
        self.username = username
        self.is_machine = is_machine


    def retrieve_and_store(self):
        '''
        Retrieve settings and strore it in a database
        '''
        uid = get_policy_uid(self.username, self.is_machine)
        Dconf_registry.get_dictionary_from_dconf_file_db(uid, save_dconf_db=True)
        self.storage.wipe_hklm()
        local_policy = get_local_gpt()
        if not self.is_machine:
            local_policy.username = self.username
        merge = local_policy.merge_machine if self.is_machine else local_policy.merge_user
        merge(**({'strict': True} if self.strict_policy_retrieval else {}))
