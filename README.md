# GPOA - GPO Applier for Linux

## Contents

* [Introduction](#introduction)
* [Packages](#packages)
* [Features](#features)
* [Architecture](#architecture)
* [Installation](#installation)
* [Usage](#usage)
* [External API (gpoa-lib)](#external-api-gpoa-lib)
* [Plugin Development](#plugin-development)
* [Project Structure](#project-structure)
* [Operational behaviour](#operational-behaviour)
* [Contributing](#contributing)
* [License](#license)

* * *

## Introduction

GPOA (GPO Applier for Linux) is a comprehensive facility to fetch, reinterpret and apply Group Policy Objects (GPOs) from Windows Active Directory domains in Linux environments. Developed by ALT Linux team, it enables seamless integration of Linux machines into corporate Windows infrastructure.


## Packages

Starting from version 0.16.0, the project is split into two RPM packages:

| Package | Description |
|---------|-------------|
| **gpupdate** | Entry points, backends, GPT processing. Depends on `gpoa-lib`. |
| **gpoa-lib** | Standalone library: policy appliers, storage, plugin framework, utilities. Can be used independently. |

The shared applier, storage, plugin and utility implementations live in
`gpoa_lib/`. The corresponding modules under `gpoa/` are compatibility wrappers;
CLI entry points, backends and GPT parsers remain under `gpoa/`.

## Features

### Changes for 0.16.5

- **Registry views and originals**: ordinary `gpoa` defaults to `profile`, adds
  isolated `policy` inputs and retains explicit `legacy`. Supported Control,
  GSettings and browser originals live in private per-target state, never in a
  profile. Current GPOs select targets; profile layers supply effective values.
  Removed assignments are explicitly restored and acknowledged, independently
  of `Previous`. This is not universal rollback or an OS/state transaction.
  Explicit SDK sources and GPP/Preferences keep their own semantics.
- **Deferred Control and rule cleanup**: uninstalled facilities stay pending
  without fictitious originals; installed peers proceed after capture. Query
  errors remain failures. Enabled Polkit handlers retain fixed-name GPO cleanup
  on complete passes, including older outputs without a journal; partial modern
  passes defer Polkit. SDK rules use separate `49-z-gpupdate-api-` filenames.
- **GSettings safety**: missing schemas/keys are skipped without empty
  publication. Machine schema/lock compilations are prepared before publication;
  real failures preserve live files and fail the pass after independent handlers.
  Unrelated override keys, independent override files and locks are retained.
- **Exact ALT branch filtering**: each GPO's Machine/User part is evaluated
  independently using offline branch metadata. Base branches do not include
  their ports. See [configuration and diagnostics](doc/gpo-branch-filter.md).
- **APT configuration and Packages**: the separate Source plugin consumes
  per-GPO source lists, vendor definitions and protocol permissions. Enabled
  early plugins finish before Packages and their errors block package actions.
  User passes do not apply or automatically check Machine Source or Certificates.
  Packages refreshes APT indexes before actions; Source readiness alone proves
  neither network access nor signature acceptance.
- **Packaged Certificates**: Machine CA trust and a read-only checker are
  included in `gpoa-lib`; activation follows the common plugin settings and
  templates are in `admx-basealt`. Native ALT CA rows and
  explicitly enabled Windows Machine Root mapping are supported. APT signing
  keys and repository availability are outside this handler's scope.
- **Configurable secure paths**: trusted `/etc/gpupdate/secure-paths.conf` rules
  extend built-in protection with named permission profiles and NSS ownership.
  Computer Files/INI configuration edits are validated before other writes in the
  same pass. Alternate local spellings such as `//etc/gpupdate/secure-paths.conf`
  cannot bypass preflight or User restrictions; failed filesystem withdrawals
  remain errors even with `bypassErrors`. See [secure paths](doc/secure-paths.md).
- **Review fixes**: indirect and re-exported early factories no longer silently
  permit Packages without running; ambiguous class allowlists fail closed before
  import. CUPS actions match existing queue names without regard to case.
- **Domain retrieval and speed**: preferred Samba DCs, bounded discovery,
  SID-based qualified names, failover on LDAP/SYSVOL version skew, complete
  trusted-domain lists and verified Samba/FreeIPA snapshots. Local path macros
  avoid DC discovery, SMB uses 64-KiB reads, and privileged profile-default
  verification uses one batched libdconf worker. FreeIPA setup verifies host
  credentials, the GPO API and Policy Master before CIFS setup/checks.
- **Execution and diagnostics**: a privileged pass is serialized per Machine/UID.
  D-Bus clients have a 600-second deadline per target without resending or
  cancelling server work; the direct runner is unchanged. Multi-string policy
  arrays retain order/types, literal script `%` is preserved, and optional
  dictionary probes no longer log false parse errors or expose Source values.

### Core Functionality
- **Multi-backend Support**: Samba, FreeIPA, and no-domain backends
- **Policy Types**: Registry settings, files, folders, environment variables, scripts, services, and more
- **Display Manager Integration**: LightDM, GDM, SDDM with background and theme support
- **Plugin System**: Extensible architecture for custom policy types
- **Targeting Filters**: Computer, domain, user, group, date, time, CPU, battery, disk, RAM, language, file, environment variable, IP range and MAC range
- **Privilege Separation**: Secure execution with proper privilege contexts
- **External API**: `StorageAdapter`, `StorageWriter`, `ApplierRunner`, `Result`, and `ApplierResult` for using gpoa-lib as a standalone library
- **Standalone Plugins**: Automatic discovery from Python declarations, key-batch
  execution and opt-in read-only compliance through `ApplierPluginRunner`;
  explicit `PluginRegistration` catalogs remain optional
- **Execution Status**: Per-item success/failure/skip tracking across all appliers

### Supported Policy Areas
- **System Configuration**: Control facilities, systemd units, environment variables, NTP, firewall
- **Desktop Settings**: GSettings, KDE configuration
- **Security**: Polkit policies, LAPS (Local Administrator Password Solution), managed system CA trust
- **APT Repositories**: Source lists, signing-vendor definitions and protocol permissions (via the separate Source plugin)
- **Network**: CIFS/autofs network shares
- **Applications**: Firefox, Chromium, Thunderbird, Yandex Browser
- **Files and Folders**: File deployment, folder redirection, INI file configuration
- **Hardware**: Udev rules (via external plugin)

## Architecture

### Backend System
- **Samba Backend**: Traditional Active Directory integration
- **FreeIPA Backend**: Enhanced FreeIPA/IdM integration
- **No-domain Backend**: Local policy application

### Frontend System
- **Policy Appliers**: Specialized handlers for the supported policy areas
- **Plugin Framework**: Extensible plugin system with logging and translations
- **Targeting Filters**: GPP preference-level targeting with caching

### Storage
- **Dconf Registry**: Policy data stored in dconf databases
- **GPP State**: Lifecycle management (applyOnce, removePolicy, disabled)
- **File Cache**: Secure file storage and retrieval

### Plugin System
- **Machine Context**: Root-privileged system-wide changes
- **User Context**: User-specific configuration application with privilege dropping
- **Message Codes**: Structured logging with translation support
- **Registry Access**: Secure access to policy registry data via `get_dict_registry()`
- **Custom registry_path**: Override registry path at construction time

## Installation

### From Source
```bash
# Clone the repository
git clone https://github.com/altlinux/gpupdate.git
cd gpupdate

# Build RPM packages using the source archive rules in .gear/rules
gear-rpm -ba

# Install both packages
rpm -ivh ~/rpmbuild/RPMS/noarch/gpupdate-*.rpm ~/rpmbuild/RPMS/noarch/gpoa-lib-*.rpm

# Or install only the library
rpm -ivh ~/rpmbuild/RPMS/noarch/gpoa-lib-*.rpm
```

Install the ALT gear/RPM build tools and the spec's build dependencies first.
Gear prepares `Source0` from the selected Git tree; a normal invocation does not
include uncommitted changes. Use a packaging tree whose spec and SDK versions
match. A direct `rpmbuild -ba gpupdate.spec` requires the matching
`gpupdate-%version.tar` to have been prepared in RPM's source directory already.

### Dependencies
- Python 3.9+ for the current sources
- Samba client tools
- FreeIPA client (optional)
- Systemd
- D-Bus

The SDK's `requires-python` metadata declares `>=3.9`, matching the Python 3.9
APIs and runtime annotations used by the code. SDK Python dependencies include
`cryptography>=42`. Certificates additionally requires the system `ca-trust`
package providing `/usr/bin/update-ca-trust`; pip does not install that helper.
Distribution package dependencies are specified by `gpupdate.spec`.

## Usage

### Apply Policies for Machine
```bash
# Run as root for system-wide policies
sudo gpoa
```

### Apply Policies for User
```bash
# Run as root for user-specific policies
sudo gpoa username
```

### Force Policy Refresh
```bash
# Can be run as regular user
gpupdate --force
```

### dconf Registry Views and Original Settings

[Русское описание](doc/registry-profile_RU.md).

By default, `gpoa` reads registry parameters and plugin inputs from the effective
dconf profile. Native dconf resolves layer priority, repeated entries and locks.

```bash
sudo gpoa --registry-view=profile
sudo gpoa username --registry-view=profile

# Machine: policy only. User: policy + policy<UID>, without other layers.
sudo gpoa --registry-view=policy
sudo gpoa username --registry-view=policy

# Use cached GPO data without retrieving or saving a refreshed policy database.
# This still applies settings; it is not a dry-run.
sudo gpoa --noupdate --registry-view=profile
```

The default can also be stated explicitly in `/etc/gpupdate/gpupdate.ini`:

```ini
[gpoa]
registry-view = profile
```

An explicit `--registry-view=legacy` retains the previous input/application path,
without the new original-state capture. It is rejected while the target has any
private original records or pending captures. Restore and acknowledge outstanding
originals, and resolve pending captures, in a modern mode before switching; do not
delete state to bypass this guard. Accepted modes are `profile`, `policy` and
`legacy`; a CLI option overrides the configuration. Invalid modes and failed
profile reads are errors, never reasons to switch sources silently.

Profile mode uses the existing `/etc/dconf/profile/system` for machine policy
and `/run/dconf/user/<UID>` for user policy. Root uses the existing template
generator to create the standard UID stack without injecting original-state
layers. Unknown custom runtime profiles require explicit migration. It does
not rewrite the system profile or deduplicate entries. Machine profiles support
`system-db:` entries; user profiles also support a leading `user-db:` entry.
dconf itself resolves priorities and locks. Registry values under `/Software/`
and `/SOFTWARE/` retain their native types. Only current GPO assignments (including
supported resource aliases) select application targets. A profile-only key cannot
introduce unrelated work. After compilation/cached loading a detached snapshot
supplies current inputs to built-in appliers and plugins through the final save.
Private restore inputs are never passed to plugins as current assignments.
Profile values are not copied into the backend's writable policy dictionary.

Polkit's fixed-name GPO cleanup is an exception to empty-handler skipping: a
complete pass runs the enabled handler even without current Polkit assignments.
Modern partial local passes skip it to preserve shared domain rules. SDK calls
use separate `49-z-gpupdate-api-` files. Reapply old API configurations through the
updated SDK before the first full GPO cleanup, since old shared filenames do not
identify their creator. See [Polkit output names](API_REFERENCE.md#polkit-output-names).

This is **not a merged GPP/Preferences mode**. The
`Software/BaseALT/Policies/Preferences` and
`Software/BaseALT/Policies/GpoPriority` branches, application history, metadata,
retain their managed sources. Contextual Machine registry dependencies (including
User Polkit/CIFS) use a separate snapshot from the selected registry view.
Explicit SDK sources (`data`, `db_name`, and `db_path`) are unchanged and do not
opt into profile mode through this configuration. SDK runners can separately
select the effective profile with `registry_profile=True`; see the
[SDK profile source](API_REFERENCE.md#effective-dconf-profile-source).

Before supported handlers change OS settings, originals are saved once per
management period under `/var/lib/gpupdate/original-state/machine/state.gvdb` or
`users/<UID>/state.gvdb`. These private databases **never belong in a profile**.
When an accepted snapshot withdraws a resource, its handler explicitly restores
the original and the confirmed record is removed. Failures retain it for retry;
reassignment captures a new original. `Previous` delays do not affect this plan.
Capture failure blocks the affected handler, not independent handlers. Existing
distribution `default` layers are not modified. No migration from the unpublished
default/dirty design is provided. In `profile` and `policy`, `--noupdate` requires
a trusted assignment manifest from a modern refresh and still applies settings;
it is not read-only. Cached `legacy` does not require that modern manifest, but
the original-state/pending-capture guard above still applies.

With a domain backend, `--nodomain` supplies only partial local authority and
cannot release domain-owned resources. A refresh with `backend=local` is complete,
even with `--nodomain`, and can restore withdrawn resources recorded from either
source. Before a partial local refresh replaces the cache, the CLI completes
pending ownership promotion recorded by a complete domain manifest in that cache.
If local original records remain and the prior cache or its manifest is unreadable
or invalid, a complete refresh is required instead of inferring domain withdrawal.

See [original-state semantics and coverage](doc/original-state.md), including
coverage/retry limits and the outstanding Source release gate.

User profile reads run with the target UID, primary GID and supplementary groups,
using the account's NSS home and normalized XDG paths, without starting a session
bus. Before a root invocation can use a profile containing `user-db:`, each
effective registry value must equal its native `dconf read -d` default. A user
override that changes an effective value is rejected; system values protected
by locks remain usable. Profiles and existing system layers must be regular
files in trusted, non-group/world-writable locations and, for root, root-owned.

An isolated policy-only view is verified by a native probe. If an ALT mandatory
profile prevents an unprivileged caller from selecting it, the invocation fails
and must be run as an administrator; it never reads the full profile instead.

Missing or invalid profiles, corrupt existing layers, dconf diagnostics, timeouts,
and oversized input fail without falling back to legacy mode. Absent optional
system databases follow native dconf semantics. Profile capture is limited to
30 seconds, 16 MiB of output per dconf command, 64 KiB of profile text and 64 MiB
per validated system database. Root's user-override check reads all defaults in
one bounded libdconf worker running with the target user's identity, under the
same deadline and output limits.
In modern modes, failure of the initial policy/policyUID compilation prevents
appliers from using stale inputs. Failure of the final policy compilation stops
late plugins, but does not roll back earlier applier changes. A Machine GSettings
schema/lock compilation failure is local to that handler: its live outputs remain
unchanged, independent handlers and late plugins can still run, and the CLI
reports failure.

### SSH Login Policy Updates

User policy updates during SSH login are enabled by default. Administrators can
skip the synchronous PAM update for SSH sessions without affecting graphical or
console logins:

```bash
control gpupdate-ssh disabled
```

The setting can be managed by machine policy through
`HKLM\Software\BaseALT\Policies\Control`, using the value name
`gpupdate-ssh`. Values `0`/`disabled` disable SSH updates and `1`/`enabled`
enable them. A never-managed value leaves local control state unchanged.
In `profile` and `policy`, withdrawing a previously managed assignment restores
its captured original; explicit `legacy` does not enable this lifecycle.
Previously applied policy and the policy environment remain available in SSH sessions.

### Windows Variable Expansion

Supported `%NAME%` macros are case-insensitive. `%COMPUTERNAME%` omits the
machine account's terminal `$`. A user SID is resolved only when
`%LDAPUSERSID%` is explicitly requested with a username, not for ordinary path
macros. A matching local passwd/NSS account uses the synthetic local SID
`S-1-5-21-0-0-0-<UID>`; for local root this is `S-1-5-21-0-0-0-0`.
Domain accounts retain the existing SID lookup and error reporting.
See [Windows Variable Expansion](API_REFERENCE.md#windows-variable-expansion)
for cache, fallback and identity-matching details.

### Plugin Management
Plugins are automatically discovered from:
- `/usr/lib/gpoa/plugins/` (system-wide plugins)

### Diagnostics and Log Levels

Core diagnostics use `timestamp|core[code]| translated message|context`;
plugins retain their own named prefixes. Expected policy-processing failures
use `E83` with the available Computer/User target and reason, without a Python
traceback. Unexpected programming exceptions are not silently converted to
successful results. Error details in structured context stay on one log line;
an error's nonzero exit status does not depend on whether its log level is shown.

For direct `gpoa` execution, `--loglevel 0`/`1` selects DEBUG, `2` INFO,
`3` WARNING, `4` ERROR (the default), and `5` FATAL. Each level includes more
severe messages. Nonfatal early-plugin diagnostics also use WARNING (`W61`)
instead of unconditional plain-text output; use level `2` or `3` to see them.

Direct CLI diagnostics go to stderr. D-Bus server output is forwarded unchanged
by `gpupdate`, without a second timestamp or code. JSON worker replies, CLI
query results such as `enabled` or backend names, and output of external tools
or policy scripts are not rewritten as core logs. Standalone helpers initialize
the core message catalog and stderr format at their CLI boundaries; importing
the SDK does not reconfigure a consumer's logging handlers.

## External API (gpoa-lib)

`gpoa-lib` provides a public API for applying policies without the full gpupdate stack.

The `gpoa-lib` RPM also owns the shared applier templates installed under
`/usr/share/gpupdate/templates`. Full-stack installations use the matching
`gpupdate` and `gpoa-lib` versions; template paths are unchanged on upgrade.

### ApplierRunner

High-level facade for running policy appliers:

```python
from gpoa_lib import ApplierRunner

# From a dconf database
runner = ApplierRunner(db_name='mydb')
result = runner.run('control')
if not result:
    print('Error:', result.error)

# From a plain dict (no dconf needed)
runner = ApplierRunner(data={
    'Software/BaseALT/Policies/Control': {
        'sshd-gssapi-auth': '1',
    }
})
runner.run('control')

# Auto-detect applier from key path
runner.run_auto(['Software/BaseALT/Policies/Control/sshd-gssapi-auth'])

# Legacy force hint; source selection is unchanged
runner = ApplierRunner(db_name='policy', force=True)
runner.run('control')

# List available appliers
print(ApplierRunner.list_appliers())

# Resolve applier name from key path
print(ApplierRunner.resolve('Software/BaseALT/Policies/Control/sshd'))
```

`run()` succeeds only for confirmed complete application. On partial, failed,
skipped or unsupported application, `result` is false and `result.error` describes
the failure. The complete `ApplierResult` remains in `result.data`, including
per-item reasons in `items[*].detail`. This replaces the former policy-mode
invocation-success flag; `None` is no longer a successful application report.
`run_auto()` returns a routing name only; use `run()` to inspect the result.

### StorageAdapter

Low-level access to policy data from dconf or dict:

```python
from gpoa_lib import StorageAdapter

# From dconf database
storage = StorageAdapter.from_dconf_db('mydb')

# From dict
storage = StorageAdapter.from_dict({
    'Software/BaseALT/Policies/Control': {
        'sshd-gssapi-auth': '1',
    }
})

# Get raw dict (for passing to plugins)
data = storage.get_dict()

# Query specific entries
entries = storage.filter_hklm_entries('Software/BaseALT/Policies/Control')
value = storage.get_key_value('Software/BaseALT/Policies/Control/sshd-gssapi-auth')
```

### StorageWriter

Write policy data to arbitrary dconf databases:

```python
from gpoa_lib import StorageWriter

writer = StorageWriter('local')
writer.write_keys({
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth': '1',
})
writer.compile()
```

### Standalone Plugin Execution and Compliance

`ApplierPluginRunner` routes selected registry keys to built-in appliers and
installed plugins. The SDK inspects Python branch/factory declarations without
importing plugins; applications need no handler table or registration files.

The packaged `control` and Machine-only `certificates` handlers implement
read-only status. Certificates checks local CA trust and saved management state;
it does not certify repository access or APT index readiness.
See the [SDK support table](API_REFERENCE.md#built-in-application-and-status-support)
for the distinction between application and observation capabilities.

Application and read-only
compliance are separate capabilities:

```python
from gpoa_lib import ApplierPluginRunner

runner = ApplierPluginRunner(db_name='local')
keys = ['Software/BaseALT/Policies/Control/sshd-gssapi-auth']
application = runner.run(keys=keys)  # Actually changes the authorized host.
compliance = runner.status(keys=keys)  # Fresh observations; never repairs it.
print(application.data.to_dict())
print(compliance.to_dict())
```

Inspect available branches, entities and factories without application:

```python
runner = ApplierPluginRunner()
print(runner.list_handlers(detailed=True))
print(runner.discovery_errors())  # Modules whose declarations are unsupported.
```

`check()` validates application routing/capabilities, not OS state. Plugins
implement public `status()` and expose a separate `create_status_checker`
factory. Unsupported checks and missing coverage are not a pass. Explicit
`PluginRegistration` catalogs remain an optional isolated mode. See
[ApplierPluginRunner](API_REFERENCE.md#applierpluginrunner--pluginregistration)
and the [read-only example](EXAMPLES.md#read-only-compliance-with-the-reference-checker)
for identity, authorization, lifecycle and trusted-code boundaries.

SDK application can report per-handler progress with `run(..., progress=callback)`.
The callback is optional and call-scoped; ordinary `gpoa`/`gpupdate`, applier
factories and result contracts are unchanged. See
[SDK progress](API_REFERENCE.md#optional-sdk-progress) for event and failure semantics.

### Running Plugins with Custom Data

```python
import sys
sys.path.insert(0, '/usr/lib/gpoa/plugins')

from gpoa_lib import StorageAdapter
from udev_applier import UdevApplier

# From dict with default registry path
storage = StorageAdapter.from_dict({
    'Software/BaseALT/Policies/Udev': {'BlockUSBAll': '1'}
})
plugin = UdevApplier(storage.get_dict())
plugin.apply()

# With custom registry_path
plugin = UdevApplier(storage.get_dict(), registry_path='My/Custom/Path')
plugin.apply()
```

See [EXAMPLES.md](EXAMPLES.md) for complete examples.
See [API_REFERENCE.md](API_REFERENCE.md) for the full API reference.
See [API_REFERENCE_RU.md](API_REFERENCE_RU.md) for the Russian API reference.

## Plugin Development

Certificates is a packaged Machine-only plugin in `gpoa-lib`, running before
Packages. Ordinary GPO execution uses the common plugin settings: `Plugins=1`
enables it when `PluginsList` is absent or not a list. A list restricts execution
to the names it contains, so include `CertificatesApplier` if you use one;
`[]` and `--noplugins` disable execution. There is no separate CA activation
requirement. Installing/upgrading the RPM alone does not apply policy, but an
existing `Plugins=1` configuration without a list now runs Certificates on the
next Machine pass. Review CA assignments before refreshing policy, or restrict
`PluginsList` if this is not intended. Its templates are in `admx-basealt`.
See [CA policy and migration](doc/certificates.md)
([Русский](doc/certificates.ru.md)).

GPOA features a comprehensive plugin system. See documentation for detailed information:

- [PLUGIN_DEVELOPMENT_GUIDE.md](PLUGIN_DEVELOPMENT_GUIDE.md) - English version
- [PLUGIN_DEVELOPMENT_GUIDE_RU.md](PLUGIN_DEVELOPMENT_GUIDE_RU.md) - Russian version

Documentation covers:
- Plugin architecture and API
- Creating custom plugins
- Logging and message codes
- Translation support
- Best practices

### Quick Plugin Example
```python
from gpoa_lib import ApplierResult, FrontendPlugin


class MyPlugin(FrontendPlugin):
    registry_branches = ('Software/MyOrg/Policies/MyPlugin',)
    domain = 'my_plugin'

    def __init__(self, dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
        super().__init__(dict_dconf_db, username, fs_file_cache, registry_path)
        self._init_plugin_log(message_dict={
            'i': {1: "Plugin initialized"},
            'e': {1: "Plugin failed"}
        }, domain="my_plugin")
        self.config = self.get_dict_registry(
            self._registry_path or self.registry_branches[0])

    def run(self, **kwargs):
        self.log("I1")
        # Replace this skeleton with validated application and honest results.
        return ApplierResult.not_implemented(self.plugin_name)


def create_machine_applier(dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
    return MyPlugin(dict_dconf_db, username, fs_file_cache, registry_path)
```

The skeleton deliberately reports `not_implemented`: logging initialization
does not apply a policy. `ApplierPluginRunner.run()` requires an `ApplierResult`
and confirms success only for complete, error-free `applied` results. Legacy
direct calls still return their plugin's value, but `True`/`None` are not
structured application reports.

## Project Structure

```
gpupdate/
├── gpoa/                       # Entry points and thin wrappers → gpoa_lib
│   ├── backend/                # Samba, FreeIPA, nodomain backends
│   ├── frontend/               # Thin wrappers for appliers
│   │   └── appliers/           # Individual applier wrappers
│   ├── frontend_plugins/       # Built-in frontend plugins
│   ├── gpt/                    # GPT parsing and filter processing
│   ├── locale/                 # Russian translations
│   ├── messages/               # Message code definitions
│   ├── plugin/                 # Plugin manager wrapper
│   ├── storage/                # Storage wrapper
│   ├── templates/              # Jinja2 templates (autofs, dconf)
│   ├── util/                   # Utility wrappers
│   ├── gpoa                    # Main GPOA entry point
│   ├── gpupdate                # gpupdate CLI entry point
│   └── gpupdate-setup          # Enable/disable configuration tool
│
├── gpoa_lib/
│   └── gpoa_lib/               # Standalone library (gpoa-lib RPM)
│       ├── frontend/           # Policy applier implementations
│       │   └── appliers/       # Individual applier implementations
│       ├── frontend_plugins/   # Built-in plugin implementations
│       ├── plugin/             # Plugin framework (base, manager, logging)
│       ├── storage/            # Dconf registry, GPP state, StorageAdapter
│       ├── util/               # Utilities, filters, logging, paths
│       ├── messages/           # Localized message definitions
│       ├── test/               # Regression tests (not shipped in RPMs)
│       ├── __init__.py         # Public API exports
│       ├── applier_runner.py   # ApplierRunner facade
│       └── result.py           # Result type (ok/fail pattern)
│
├── dist/                       # systemd units, polkit, PAM rules
├── doc/                        # Man pages and feature guides
├── completions/                # Bash completion scripts
├── tools/                      # Auxiliary scripts
├── gpupdate.spec               # RPM spec (gpupdate + gpoa-lib subpackage)
├── API_REFERENCE.md            # API reference (English)
├── API_REFERENCE_RU.md         # API reference (Russian)
├── PLUGIN_DEVELOPMENT_GUIDE.md # Plugin development guide (English)
├── PLUGIN_DEVELOPMENT_GUIDE_RU.md # Plugin development guide (Russian)
└── EXAMPLES.md                 # External API usage examples
```

## Operational behaviour

### Samba domain controller selection

Configure preferred controllers in `/etc/gpupdate/gpupdate.ini`:

```ini
[samba]
dc-list =
    dc01.example.org
    dc02.example.org
dc-fallback = auto
```

The list is tried in order. A working controller is reused for subsequent GPO
lists in the same backend instance; site detection does not replace it. LDAP
or SYSVOL acquisition failures advance to the next controller and retrieve its
GPO list again, before any settings are applied.

`dc-fallback=auto` is the default. After the list fails, Samba discovery and the
existing AD-site preference are used. Without a list, discovery starts
immediately. Set `dc-fallback=none` to prohibit automatic selection outside the
configured list. Exhaustion is an error, not a successful empty policy; previous
policy state is not published as removed.

Use fully qualified DNS host names separated by whitespace or commas (up to
32 entries). Matching is case-insensitive; duplicates and a trailing DNS root
dot are normalized. An explicitly empty or invalid list is an error. The old
`dc=hostname` setting remains supported as a single preferred controller; do
not combine it with `dc-list`. `dc-fallback=none` requires a configured server.

DNS/CLDAP discovery runs in a separate process group: up to 7 seconds per
specified host and a shared 60-second discovery budget, including automatic
fallback. Exhausting that budget can prevent fallback from starting. These are
discovery limits, **not** a deadline for LDAP authentication, SYSVOL transfer,
Kerberos, or the complete policy update; those operations retain their own
timeouts. Debug logs show the selection source, controller, attempt time and
failure type, without credentials.

Automatic site detection still requires a bootstrap DC. `ScrollSysvolDC`
retains its role in enabling retries across other sites; there is no strict
`site-only` setting in this change. The list controls GPO-source selection in
the machine's domain, not all network destinations: trusted-domain policy,
KDC selection and SMB/DFS referrals are separate mechanisms.

Local Windows path macros and domain targeting filters no longer discover a
DC. `%DOMAINNAME%` uses the current credential realm rather than parsing a DC
hostname. SMB file transfers use bounded 64-KiB reads instead of 4-KiB reads,
while retaining staged publication and the checked-transfer error contract.

[Описание настройки на русском](doc/domain-controller-selection_RU.md).

### Qualified user names

Samba policy retrieval keeps the original NSS username for UID/home lookup and
user execution. Names such as `DOMAIN\user` and `user@domain` are resolved to a
SID, then the account's `sAMAccountName` is read from AD on the appropriate
controller. The domain is not added twice, and a successful SID lookup fallback
does not imply a trusted-domain account. A missing or inconsistent identity is
an error, not a reason to use a same-named account in another domain.
See [подробности и проверку полных имён](doc/qualified-user-names_RU.md).

### Execution and cached-policy results

For root, no `--user` means Machine-only unless `--target USER` was explicitly
requested: that request requires a valid `--user` and otherwise exits with code
1 without applying Machine policy. An ordinary user can request only their own
User target and the authorized Machine target.

The D-Bus client allows 600 seconds per target, including discovery and reply.
`ALL` attempts the available Machine/User targets sequentially even if the first
fails. A timeout does not resend the request or cancel the server's `gpoa`;
`--system` has no such client deadline. See [gpupdate(1)](doc/gpupdate.1).

`gpupdate` maps failed direct child executions and nonzero oddjob replies to a
nonzero exit status. Requested machine and user updates are attempted
independently. Existing transport failure codes are retained; reported execution
failures use code 4 (computer) or 5 (user). End-to-end oddjob reporting depends on
the installed helper forwarding the child status: helpers that discard it can
return success even when `gpoa` failed. A zero D-Bus reply alone therefore does
not prove successful application. Administrative checks can use direct
`gpupdate --system` execution, but this still applies policies and is not a
harmless smoke test.

`gpoa --noupdate` applies the selected target's cached policy without contacting
the backend or saving a refreshed database. An unprivileged invocation applies
only its own user-context settings. Existing apply-once markers are honoured;
new markers are not persisted. This does not make the whole invocation
read-only: in `profile` or `policy`, root can still capture originals, persist
domain ownership and acknowledge restorations in private state. Profile mode can
also create or update a recognized standard UID profile. Appliers can rewrite
generated outputs and locks; plugins also write their own state.
Shortcut caches created before user-context metadata was recorded require a
normal refresh.

Privileged invocations hold one Machine/UID lock across retrieval, capture,
both policy publications, appliers and late plugins. A second invocation for
the same target fails after a five-second lock wait; different targets have
separate locks. A timed-out client does not release a running server's lock.

FreeIPA downloads are validated in separate immutable snapshot directories.
A failed retrieval leaves the last accepted policy in place. Old snapshots are
retained; this release does not automatically garbage-collect them. Legacy cache
metadata without a source identity is refreshed rather than matched by display
name. Backend initialization errors are propagated, not treated as a successful
local-only update.

`gpupdate-setup update` preserves configured policy sources unless explicitly
overridden. `disable` stops periodic timers, including those in existing user
managers, and reports managers it could not contact. It does not terminate an
update already running or stop the script services.

### FreeIPA setup and upgrades

For an enabled installation using the `freeipa` backend, even
`gpupdate-setup update` (including the RPM post-install invocation) first checks
server policy readiness, before running setup commands or changing local state:

1. `/etc/krb5.keytab` must provide usable `host/<machine FQDN>@<REALM>` keys.
   An isolated `kinit -k` must succeed.
2. A separate `python -m gpoa.util.freeipa_probe` process must authenticate to
   FreeIPA RPC, find `gpmaster_show_pdc`, and obtain a nonempty configured Policy
   Master. A server without the GPO API needs server-side `ipa-gpo-install`;
   an unconfigured master must be configured by the domain administrator.
3. Each host-authentication/probe command has a 15-second timeout. Its private
   temporary credential cache is removed on success and failure; caller
   credentials are not replaced.

Only after that preflight does setup run `ipa-client-samba --unattended` and
verify the machine CIFS credentials. An
"already configured" response alone is not enough: `/etc/samba/samba.keytab`
must contain usable `cifs/<machine FQDN>@<REALM>` keys and the Kerberos KDC must
be reachable. Verification uses `kinit -k` with a 15-second timeout and a private
temporary credential cache; it does not replace the caller's existing cache.

Setup errors are printed and return exit status 1. A failed `update` preserves
the previous gpupdate policy-source configuration and does not run the
`gpoa --nodomain` bootstrap or disable existing policies as failure cleanup.
Explicit backend/template overrides are published only after setup checks
succeed. This is not a complete rollback of changes made by `ipa-client-samba`
or commands already executed. A fresh `enable` has different bootstrap/cleanup
semantics and should not be substituted for retrying an existing installation's
`update`. Restore KDC/keytab availability and retry the administrative update;
offline FreeIPA setup verification cannot succeed.
If the server preflight fails, CIFS verification and all setup commands are
skipped, and failure cleanup does not disable existing policies. This applies
both to an implicit configured FreeIPA backend and an explicit `--backend freeipa`.

### Authentication prerequisites

Installing these packages does not provision a missing SSSD AD provider or
choose a new domain authentication scheme. Policies using SSSD-specific
`control` facilities require a configured provider; an uninitialized provider
is a real application failure. In particular, selecting `system-auth=sss` on
a winbind-based client does not configure or start SSSD. Keep the intended
PAM/NSS scheme and provider configuration consistent before applying such a
policy; gpupdate reports failures rather than silently skipping them.

### Script execution results

`scripts_runner` reports each failed script and continues running subsequent
scripts. Use `--fail-on-error` to return exit status 1 if any script or runner
operation fails. Without this option the historical exit behaviour is retained.
The shipped systemd units retain that default: their successful oneshot startup
is needed for the matching shutdown/logoff `ExecStop` action to run.

## Contributing

The main communication channel for GPOA is [Samba@ALT Linux mailing lists](https://lists.altlinux.org/mailman/listinfo/samba). The mailing list is in Russian but you may also send e-mail in English or German.


## License

GPOA - GPO Applier for Linux

Copyright (C) 2019-2026 BaseALT Ltd.

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program.  If not, see <http://www.gnu.org/licenses/>.
