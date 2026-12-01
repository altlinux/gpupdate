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

"""Machine-only system CA policy, with a read-only readiness check."""
import os

from gpoa_lib import ApplierResult, FrontendPlugin
from gpoa_lib.applier_result import ItemStatus
from gpoa_lib.plugin_status import PluginStatusItem, PluginStatusResult, aggregate_status
from gpoa_lib.storage.resource_state import ResourceStateStore
from .certificates.trust import (AnchorStore, BRANCH, NAMESPACE, TrustError,
                                      hashes_of, policy_keys, read_policy, reconcile,
                                      require_windows_snapshot, saved_record)

registry_branches = ('Software/BaseALT/Policies/Certificates/TrustedCA',
                     'Software/BaseALT/Policies/Certificates/ByPolicy',
                     'Software/BaseALT/Policies/Certificates/Transport',
                     'Software/BaseALT/Policies/Certificates/WindowsRoots')
contexts = ('machine',)
execution_phase = 'before_packages'
selection_mode = 'branch'
activation_contract = 'context'


def _skipped_diagnostic(skipped):
    field, reason = skipped[0]
    return f'{field}: {reason} ({len(skipped)} skipped; CA removals deferred)'


class CertificatesApplier(FrontendPlugin):
    domain = 'certificates_applier'

    def __init__(self, data, username, file_cache, registry_path, *, execution_context,
                 anchors, state_store, allow_removals=True):
        super().__init__(data, username, file_cache, registry_path, execution_context=execution_context)
        self.anchors = anchors or AnchorStore()
        self.state = state_store or ResourceStateStore()
        self.requires_root = anchors is None
        self.is_machine = True
        self.allow_removals = allow_removals
        self._init_plugin_log(message_dict={
            'i': {
                1: 'Certificate policy application started',
                2: 'System CA trust updated',
                3: 'System CA trust is unchanged',
                4: 'No CA policy or managed anchors; application skipped',
            },
            'w': {
                10: 'CA policy rows were skipped; managed CA removals deferred',
            },
            'e': {
                20: 'Certificate policy validation failed',
                21: 'System CA trust update failed',
            },
        }, domain=self.domain)

    def set_context(self, is_machine, username=None):
        self.is_machine = is_machine

    def run(self):
        validating = True
        self.log('I1')
        try:
            if not self.is_machine or self.requires_root and os.geteuid() != 0:
                raise TrustError('System CA changes require the privileged Machine context')
            desired, skipped, windows = read_policy(self.dict_dconf_db, self._registry_path or BRANCH)
            validating = False
            changed = reconcile(desired, self.anchors, self.state,
                                allow_removals=self.allow_removals and not skipped,
                                windows=windows, complete=self.allow_removals)
            if skipped:
                result = ApplierResult(self.plugin_name, 'partial',
                                       items=[ItemStatus(field, 'add', 'skipped', reason)
                                              for field, reason in skipped])
                result.metadata.update(changed=bool(changed), configuration_ready=False,
                                       optional_policy_skips=True,
                                       policy_diagnostic=_skipped_diagnostic(skipped))
                self.log('W10', {'desired_count': len(desired), 'skipped_count': len(skipped),
                                 'changed': bool(changed),
                                 'diagnostic': _skipped_diagnostic(skipped)})
                return result
            if changed is None:
                self.log('I4')
                return ApplierResult.skipped(self.plugin_name, 'No CA policy or managed anchors')
            result = ApplierResult.applied(self.plugin_name)
            result.metadata.update(changed=changed, configuration_ready=bool(desired) and self.allow_removals,
                                   configuration_absent=not desired and self.allow_removals)
            self.log('I2' if changed else 'I3', {'desired_count': len(desired)})
        except Exception as exc:
            # Exception text can contain paths, subprocess output or policy data.
            # The event code identifies the stage without publishing that text.
            self.log('E20' if validating else 'E21', {'error_type': type(exc).__name__})
            detail = str(exc) if isinstance(exc, TrustError) else type(exc).__name__
            result = ApplierResult.failed(self.plugin_name, detail)
            result.metadata['configuration_ready'] = False
            if isinstance(exc, TrustError):
                result.metadata['policy_diagnostic'] = (
                    detail + '; system trust not changed' if validating else detail)
        return result


class CertificatesStatus(FrontendPlugin):
    def __init__(self, data, username, registry_path, *, execution_context, anchors, state_store):
        super().__init__(data, username, None, registry_path, execution_context=execution_context)
        self.anchors = anchors or AnchorStore()
        self.state = state_store or ResourceStateStore()

    def run(self):
        raise RuntimeError('Read-only CA status factory')

    def status(self):
        branch = self._registry_path or BRANCH
        metadata = {'configuration_ready': False, 'observation_layer': 'system_ca_trust'}
        keys = policy_keys(self.dict_dconf_db, branch)
        if not keys:
            return PluginStatusResult('CertificatesApplier', 'error', detail='No selected CA policy keys',
                                      metadata=metadata)
        verdict, detail = 'non_compliant', 'Managed CA configuration differs from policy'
        try:
            desired, skipped, windows = read_policy(self.dict_dconf_db, branch)
            if skipped:
                field, reason = skipped[0]
                raise TrustError(f'{field}: {reason} ({len(skipped)} invalid CA rows)')
            record = saved_record(self.state.records(NAMESPACE))
            require_windows_snapshot(record, windows)
            if (record and 'pending' not in record and record.get('committed') == hashes_of(desired) and
                    all(self.anchors.read(key) == value for key, value in desired.items()) and
                    self.anchors.contains(desired)):
                verdict, detail = 'compliant', ''
                # An empty transport proves withdrawal, not a CA prerequisite.
                metadata['configuration_ready'] = bool(desired)
        except TrustError as exc:
            verdict, detail = 'error', str(exc)
            metadata['policy_diagnostic'] = detail
        except Exception:
            verdict, detail = 'error', 'System CA trust could not be observed'
        return aggregate_status('CertificatesApplier', keys,
                                [PluginStatusItem(key, verdict, detail=detail) for key in keys],
                                metadata=metadata)


def create_machine_applier(data, username=None, fs_file_cache=None, registry_path=None, *,
                           execution_context=None, anchors=None, state_store=None, allow_removals=True):
    return CertificatesApplier(data, username, fs_file_cache, registry_path,
                               execution_context=execution_context, anchors=anchors, state_store=state_store,
                               allow_removals=allow_removals)


def create_status_checker(data, *, username=None, registry_path=None, execution_context=None,
                          anchors=None, state_store=None):
    return CertificatesStatus(data, username, registry_path, execution_context=execution_context,
                              anchors=anchors, state_store=state_store)
