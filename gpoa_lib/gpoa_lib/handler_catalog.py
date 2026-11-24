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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

"""Trusted, import-free routes for administrative SDK execution.

Installed Python declarations are inspected without execution. A catalog is
a per-runner snapshot, never executable routes supplied by policy values.
"""

from dataclasses import dataclass

from .plugin_registration import PluginRegistration
from .storage.policy_source import normalize_path, within_branch


BASE = 'Software/BaseALT/Policies/'
W32TIME = 'Software/Policies/Microsoft/W32time/'
FIREWALL = 'SOFTWARE/Policies/Microsoft/WindowsFirewall/'


@dataclass(frozen=True)
class BuiltinHandler:
    name: str
    module: str
    factory: str
    branches: tuple
    selection_mode: str = 'branch'
    contexts: tuple = ('machine',)
    extra: tuple = ()
    plugin: bool = False
    supported: bool = True
    status_factory: str = None
    execution_phase: str = 'after_appliers'
    entity: str = None


def builtin_handlers():
    """Describe packaged code without importing application dependencies."""
    specs = (
        BuiltinHandler('control', 'frontend.control_applier',
                       'control_applier', (BASE + 'Control',),
                       selection_mode='exact',
                       status_factory='create_control_checker'),
        BuiltinHandler('systemd', 'frontend.systemd_applier',
                       'systemd_applier', (BASE + 'SystemdUnits',),
                       selection_mode='exact'),
        BuiltinHandler('ntp', 'frontend.ntp_applier', 'ntp_applier',
                       tuple(W32TIME + part for part in (
                           'Parameters', 'TimeProviders/NtpClient',
                           'TimeProviders/NtpServer')),
                       selection_mode='exact'),
        BuiltinHandler('firewall', 'frontend.firewall_applier',
                       'firewall_applier', (FIREWALL + 'FirewallRules',
                                           FIREWALL + 'DomainProfile')),
        BuiltinHandler('chromium', 'frontend.chromium_applier',
                       'chromium_applier',
                       ('Software/Policies/Google/Chrome',),
                       extra=('username',)),
        BuiltinHandler('firefox', 'frontend.firefox_applier',
                       'firefox_applier',
                       ('Software/Policies/Mozilla/Firefox',),
                       extra=('username',)),
        BuiltinHandler('thunderbird', 'frontend.thunderbird_applier',
                       'thunderbird_applier',
                       ('Software/Policies/Mozilla/Thunderbird',),
                       extra=('username',)),
        BuiltinHandler('yandex_browser', 'frontend.yandex_browser_applier',
                       'yandex_browser_applier',
                       ('Software/Policies/YandexBrowser',),
                       extra=('username',)),
        BuiltinHandler('kde', 'frontend.kde_applier', 'kde_applier',
                       (BASE + 'KDE', BASE + 'KDELocks')),
        BuiltinHandler('polkit', 'frontend.polkit_applier', 'polkit_applier',
                       (BASE + 'Polkit', BASE + 'PolkitLocks',
                        'Software/Policies/Microsoft/Windows/'
                        'RemovableStorageDevices')),
        BuiltinHandler('gsettings', 'frontend.gsettings_applier',
                       'gsettings_applier',
                       (BASE + 'gsettings', BASE + 'GSettingsLocks'),
                       extra=('file_cache',)),
        # The legacy package helper reads its own policy database and cannot
        # confirm application of this runner's detached input.
        BuiltinHandler('package', 'frontend.package_applier',
                       'package_applier', (BASE + 'Packages',),
                       supported=False),
        BuiltinHandler('dm', 'frontend_plugins.dm_applier',
                       'create_machine_applier',
                       (BASE + 'DisplayManager',),
                       extra=('file_cache',), plugin=True),
        BuiltinHandler('certificates', 'frontend_plugins.certificates_applier',
                       'create_machine_applier',
                       (BASE + 'Certificates/TrustedCA',
                        BASE + 'Certificates/ByPolicy',
                        BASE + 'Certificates/Transport',
                        BASE + 'Certificates/WindowsRoots'),
                       plugin=True, extra=('execution_context',),
                       status_factory='create_certificates_checker',
                       execution_phase='before_packages',
                       entity='CertificatesApplier'),
    )
    return {entry.name: entry for entry in specs}


class HandlerCatalog:
    def __init__(self, plugins=(), *, builtins=False):
        self.builtins = builtin_handlers() if builtins else {}
        self.plugins = {}
        self.descriptions = {}
        self.errors = ()
        for entry in plugins:
            if not isinstance(entry, PluginRegistration):
                raise TypeError('Expected PluginRegistration')
            name = entry.name.casefold()
            if name in self.plugins:
                raise ValueError('Duplicate plugin registration: ' + entry.name)
            if name == 'dm' and entry.module == 'dm_applier':
                self.builtins.pop('dm', None)
            elif name in self.builtins:
                raise ValueError('Plugin name conflicts with built-in: ' + name)
            self.plugins[name] = entry

    @classmethod
    def discover(cls, directory):
        from .plugin_discovery import scan_plugins
        # This former external module must not shadow the packaged CA writer.
        scan = scan_plugins(directory, exclude_modules=('certificates_applier',))
        result = cls((item.registration for item in scan.descriptions),
                     builtins=True)
        result.descriptions = {
            item.registration.name.casefold(): item for item in scan.descriptions}
        result.errors = scan.errors
        return result

    def describe(self):
        """Detached declarations, not proof of successful runtime execution."""
        result = []
        for entry in (*self.builtins.values(), *self.plugins.values()):
            builtin = isinstance(entry, BuiltinHandler)
            description = self.descriptions.get(entry.name.casefold())
            factories = (dict(description.factories) if description else
                         {context: entry.factory if builtin else
                          'create_' + context + '_applier'
                          for context in entry.contexts})
            entities = ({context: list(names) for context, names
                         in description.entities.items()} if description else
                         {context: [entry.entity or entry.factory] if builtin else []
                         for context in entry.contexts})
            result.append({
                'name': entry.name,
                'kind': 'applier' if builtin and not entry.plugin else 'plugin',
                'module': 'gpoa_lib.' + entry.module if builtin else entry.module,
                'branches': list(entry.branches),
                'contexts': list(entry.contexts),
                'factories': factories, 'entities': entities,
                'selection_mode': entry.selection_mode,
                'required_keys': list(getattr(entry, 'required_keys', ())),
                'application_supported': entry.supported if builtin else any(
                    context in factories for context in entry.contexts),
                'status_factory': entry.status_factory,
                'execution_phase': entry.execution_phase})
        return result

    def get(self, name):
        if type(name) is not str:
            raise ValueError('Handler name must be a string')
        entry = self.plugins.get(name.casefold())
        if entry is None:
            entry = self.builtins.get(name.casefold())
        if entry is None:
            raise ValueError('Unknown handler: ' + name)
        return entry

    def resolve(self, path):
        path = normalize_path(path)
        matches = [entry.name for entry in (
            *self.builtins.values(), *self.plugins.values())
            if any(within_branch(path, branch) for branch in entry.branches)]
        if len(matches) > 1:
            raise ValueError('Ambiguous handler registry path: ' + path)
        return matches[0] if matches else None
