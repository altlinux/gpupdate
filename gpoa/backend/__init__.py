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


from gpoa_lib.storage.branch_filter import SNAPSHOT, check_cached_branch
from storage.dconf_registry import (
    Dconf_registry,
    add_preferences_to_global_registry_dict,
    create_dconf_ini_file,
)
from util.config import GPConfig
from util.logging import log
from util.paths import get_dconf_config_file
from util.util import get_policy_uid, touch_file
from util.windows import smbcreds

from .nodomain_backend import nodomain_backend
from .samba_backend import samba_backend

def backend_factory(dc, username, is_machine, no_domain = False):
    '''
    Return one of backend objects. Please note that backends must
    store their configuration in a storage with administrator
    write permissions in order to prevent users from modifying
    policies enforced by domain administrators.
    '''
    get_policy_uid(username, is_machine)
    back = None
    config = GPConfig()

    if config.get_backend() == 'samba' and not no_domain:
        dc_list = ()
        if not dc:
            dc_list = config.get_dc_list()
            dc = config.get_dc()
            if dc:
                ld = dict({'dc': dc})
                log('D52', ld)
        sc = smbcreds(dc, dc_list=dc_list, dc_fallback=config.get_dc_fallback())
        domain = sc.get_domain()
        ldata = dict({'domain': domain, "username": username, 'is_machine': is_machine})
        log('I13', ldata)
        log('D9', ldata)
        try:
            back = samba_backend(sc, username, domain, is_machine)
        except Exception as exc:
            logdata = dict({'error': str(exc)})
            log('E7', logdata)

    if config.get_backend() == 'freeipa' and not no_domain:
        try:
            from util.ipacreds import ipacreds
            from .freeipa_backend import freeipa_backend
            if not dc:
                dc = config.get_dc()
                if dc:
                    ld = {'dc': dc}
                    log('D52', ld)
            ipac = ipacreds()
            domain = ipac.get_domain()
            back = freeipa_backend(ipac, username, domain, is_machine)
        except Exception as exc:
            logdata = {'error': str(exc)}
            log('E79', logdata)
            raise

    if config.get_backend() == 'local' or no_domain:
        log('I14')
        log('D8')
        try:
            back = nodomain_backend(username, is_machine)
        except Exception as exc:
            logdata = dict({'error': str(exc)})
            log('E8', logdata)

    return back

def save_dconf(username, is_machine, nodomain=None, uid=None, *, strict=False,
                update_profile=True, complete_machine=False, assignment_source='domain', assignment_complete=True):
    uid = _save_uid(username, is_machine, uid)
    target_file = get_dconf_config_file(uid)
    add_preferences_to_global_registry_dict(username, is_machine)
    Dconf_registry.update_dict_to_previous()
    return _publish_dconf(target_file, uid, nodomain, strict, update_profile, complete_machine,
                          assignment_source, assignment_complete)


def save_dconf_without_previous(username, is_machine, nodomain=None, uid=None, *,
                                strict=False, update_profile=True, complete_machine=False,
                                assignment_source='domain', assignment_complete=True):
    uid = _save_uid(username, is_machine, uid)
    target_file = get_dconf_config_file(uid)
    add_preferences_to_global_registry_dict(username, is_machine)
    return _publish_dconf(target_file, uid, nodomain, strict, update_profile, complete_machine,
                          assignment_source, assignment_complete)


def _publish_dconf(target_file, uid, nodomain, strict, update_profile, complete_machine,
                   assignment_source='domain', assignment_complete=True):
    accepted_assignments = strict
    # Branch-filter metadata can upgrade publication to strict mode, but it
    # does not retroactively make legacy backend retrieval complete.
    complete_machine = complete_machine and strict and uid is None and not nodomain
    metadata = Dconf_registry._branch_filter_metadata
    if metadata:
        check_cached_branch(metadata, target='New')
    if metadata or SNAPSHOT in Dconf_registry._dconf_db:
        # Do not retain assignments from a GPO which no longer applies.
        strict, nodomain = True, False
    if not strict:
        touch_file(target_file)
    if update_profile:
        Dconf_registry.apply_template(uid)
    data = Dconf_registry.global_registry_dict | metadata
    if accepted_assignments:
        from gpoa_lib.storage.managed_scope import with_assignment_manifest
        data = with_assignment_manifest(data, source=assignment_source, complete=assignment_complete)
    else:
        # Strict compilation due to a branch stamp does not make legacy
        # retrieval complete. Also invalidate a manifest retained by append.
        from gpoa_lib.storage.managed_scope import MANIFEST
        data = data | {MANIFEST: {'Version': 0}}
    options = {'complete_machine': True} if complete_machine else {}
    return create_dconf_ini_file(target_file, data, uid, nodomain, strict=strict, **options)


def _save_uid(username, is_machine, uid):
    if is_machine:
        return None
    if uid is None:
        uid = get_policy_uid(username)
    if not isinstance(uid, int) or isinstance(uid, bool) or uid <= 0:
        raise ValueError('Invalid UID for user policy')
    return uid
