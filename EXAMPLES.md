# gpoa_lib External API Examples

Examples calling `run()`, `apply()` or `StorageWriter` can change the host.
Use authorized disposable fixtures for application examples. Read-only status
has a separate lifecycle and does not apply or repair configuration.
Plugin skeletons below report `not_implemented` until their operation is implemented;
legacy `True`/`None` must not be mistaken for a successful standalone result.

## Mixed appliers and plugins by registry keys

The caller supplies keys, not handler names. This example requires an installed
plugin whose Python code declares the `Software/BaseALT/Policies/Example` route,
as described in the plugin development guide, and values in the selected DB.
Missing routes abort application preflight instead of silently skipping keys.

```python
from gpoa_lib import ApplierPluginRunner

keys = [
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth',
    'Software/BaseALT/Policies/Example/Setting',
]
runner = ApplierPluginRunner(db_name='local')
application = runner.run(keys=keys)  # Real application; no automatic rollback.
print(application.data.to_dict())  # Includes partial/failed handler reports.

# Separate read-only call; success of the previous call proves no compliance.
compliance = runner.status(keys=keys)
print(compliance.to_dict())
```

Whole-branch writers reject incomplete configured input. A plugin with no
checker produces `not_implemented` for its keys, not a successful observation.

## SDK application progress

Progress observes only this SDK call. It does not enable a new `gpoa`/`gpupdate`
mode, change activation or provide per-key application proof. This example still
applies real settings; the profile and selected values must already exist.

```python
from gpoa_lib import ApplierPluginRunner

events = []
runner = ApplierPluginRunner(registry_profile=True)
keys = ['Software/BaseALT/Policies/Control/sshd-gssapi-auth']
result = runner.run(keys=keys, progress=events.append)
for event in events:
    print(event.to_dict())
print(result.data.to_dict())
```

The callback runs during execution; collecting events here only illustrates
their shape. A UI/backend should use a fast nonblocking adapter, not print to its
API stdout or infer progress from logs. `completed == total` counts finished
attempts, including failures, not successfully applied measures. Use `event.ok`
and the original report, not the status label alone, to determine success.
Observer errors disable further notifications without changing application.
No background dispatcher or callback deadline is provided. See the
[progress contract](API_REFERENCE.md#optional-sdk-progress).

## Effective profile after compiling a target layer

The backend chooses its write database according to the application's purpose,
not by inferring a write target from the profile. Here `local` is only an example.
The backend has already written its fragment to that database's INI sources,
and the target profile must already include the intended layer. Compilation
publishes that layer; application reads the current profile's effective values
with priorities and locks resolved by dconf. The layer stack can change between
calls. This example applies real settings, not a dry-run.

```python
from gpoa_lib import ApplierPluginRunner, StorageWriter

target_db = 'local'  # Example only; the backend chooses its write database.
StorageWriter(target_db).compile()
keys = ['Software/BaseALT/Policies/Control/sshd-gssapi-auth']
runner = ApplierPluginRunner(registry_profile=True)
result = runner.run(keys=keys)
print(result.data.to_dict())
print(runner.status(keys=keys).to_dict())
```

Each call reads a fresh profile; a batch shares one snapshot across handlers.
The final status compares OS state with effective policy, not necessarily the
backend's original measure. To verify the measure's own values, use a separate
`ApplierPluginRunner(data=measure_data).status(keys=keys)`. Unknown routes, whole
branches and required application keys retain their normal preflight rules.
See [the profile source contract](API_REFERENCE.md#effective-dconf-profile-source).

## Temporary dconf database by absolute path

This example creates only private input files and performs read-only status
calls. It does not connect the database to an active dconf profile or apply the
requested setting. Status needs the existing built-in control query tool.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from gpoa_lib import ApplierPluginRunner, ApplierRunner, StorageAdapter, StorageWriter

key = 'Software/BaseALT/Policies/Control/sshd-gssapi-auth'
with TemporaryDirectory(prefix='gpoa-policy-') as directory:
    db_path = Path(directory).resolve() / 'policy'
    writer = StorageWriter(db_path=db_path)
    writer.write_keys({key: '1'}).compile()

    storage = StorageAdapter.from_dconf_path(db_path, keys=[key])
    print(storage.get_dict())
    runner = ApplierPluginRunner(db_path=db_path)
    print(runner.status('control', keys=[key]).to_dict())
    print(runner.status(keys=[key]).to_dict())  # Batch uses the same path.
    legacy_runner = ApplierRunner(db_path=db_path)
    # runner.run(keys=[key])  # Applies to the real host; not a sandbox.
```

All writer inputs (`policy.d/`) and the compiled file stay in this directory.
Keep it alive until all SDK calls finish. `db_path` accepts an absolute string
or `os.PathLike`, conflicts with `db_name`/constructor `data`, and never gains a
UID suffix. For User status, the selected user must be able to traverse the
directory and read the file; a root-owned private directory will not suffice.
Missing, unreadable or corrupt input is an error, never a system-DB fallback.
The temporary database isolates policy input, **not application effects**.

## Control Applier Examples

### Method 1: ApplierRunner from dconf database
```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(db_name='mydb')
result = runner.create('control')
if result:
    result.data.apply()
```

### Method 2: ApplierRunner with a filtered canonical branch
```python
from gpoa_lib import ApplierRunner, StorageAdapter

storage = StorageAdapter.from_dconf_db_prefix(
    'mydb', prefix='Software/BaseALT/Policies/Control',
)
runner = ApplierRunner(data=storage.get_dict())
runner.run('control')
```

Filtering preserves original section names; it does not relocate them.
Control reads `Software/BaseALT/Policies/Control`, not a custom `MyOrg` branch.
The legacy runner's `prefix` argument appends the literal lowercase handler name
and filters case-sensitively; it does not change the handler's registry branch.
Prefer canonical branch filtering as above, or exact `keys` as below.

### Method 3: ApplierRunner from dconf database + specific keys
```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(db_name='mydb')
runner.run('control', keys=[
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth',
    'Software/BaseALT/Policies/Control/writeable',
])
```

### Method 4: ApplierRunner from dict (no dconf needed)
```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(data={
    'Software/BaseALT/Policies/Control': {
        'sshd-gssapi-auth': '1',
        'writeable': '0',
    }
})
runner.run('control')
```

### Method 5: Direct via StorageAdapter + applier class
```python
from gpoa_lib import StorageAdapter
from gpoa_lib.frontend import control_applier

storage = StorageAdapter.from_dict({
    'Software/BaseALT/Policies/Control': {
        'sshd-gssapi-auth': '1',
    }
})
ctrl = control_applier(storage)
ctrl.apply()
```

### Method 6: StorageAdapter from dconf database
```python
from gpoa_lib import StorageAdapter
from gpoa_lib.frontend import control_applier

storage = StorageAdapter.from_dconf_db('mydb')
ctrl = control_applier(storage)
ctrl.apply()
```

### Method 7: Inspect a custom subtree without applying it
```python
from gpoa_lib import StorageAdapter

storage = StorageAdapter.from_dconf_db_prefix(
    'mydb',
    prefix='Software/MyOrg/Policies/Control',
)
print(storage.get_dict())
```

These custom sections are not inputs to the built-in Control handler.
Use a plugin that declares and consumes that branch, or explicitly translate
your authorized input into the canonical Control section before application.

## List Available Appliers

```python
from gpoa_lib import ApplierRunner

print(ApplierRunner.list_appliers())
# ['control', 'chromium', 'firefox', 'thunderbird', 'yandex_browser',
#  'firewall', 'gsettings', 'kde', 'ntp', 'package', 'polkit', 'systemd']
```

## Plugin Examples

### Minimal plugin (machine-only)

Create a file `/usr/lib/gpoa/plugins/my_plugin_applier.py`:

```python
from gpoa_lib import ApplierResult, FrontendPlugin


class MyPlugin(FrontendPlugin):
    registry_branches = ('Software/MyOrg/Policies/MyPlugin',)

    def __init__(self, dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
        super().__init__(dict_dconf_db, username, fs_file_cache, registry_path)
        self._init_plugin_log(
            message_dict={
                'i': {1: "MyPlugin started"},
                'w': {1: "No configuration found"},
            },
            domain="my_plugin",
        )
        self.config = self.get_dict_registry(
            self._registry_path or self.registry_branches[0])

    def run(self, **kwargs):
        self.log("I1")
        if not self.config:
            self.log("W1")
            return ApplierResult.skipped(self.plugin_name, 'No configuration found')
        # Implement and verify application before returning applied.
        return ApplierResult.not_implemented(self.plugin_name)


def create_machine_applier(dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
    return MyPlugin(dict_dconf_db, username, fs_file_cache, registry_path)
```

### Plugin with machine + user contexts

```python
from gpoa_lib import ApplierResult, FrontendPlugin


class DualPlugin(FrontendPlugin):
    registry_branches = ('Software/MyOrg/Policies/Dual',)

    def __init__(self, dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
        super().__init__(dict_dconf_db, username, fs_file_cache, registry_path)
        self._init_plugin_log(
            message_dict={
                'i': {1: "DualPlugin running for {who}"},
            },
            domain="dual_plugin",
        )
        self.config = self.get_dict_registry(
            self._registry_path or self.registry_branches[0])

    def run(self, **kwargs):
        who = self.username or 'machine'
        self.log("I1", {"who": who})
        return ApplierResult.not_implemented(self.plugin_name)


def create_machine_applier(dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
    return DualPlugin(dict_dconf_db, username, fs_file_cache, registry_path)


def create_user_applier(dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
    return DualPlugin(dict_dconf_db, username, fs_file_cache, registry_path)
```

### Run plugins programmatically via plugin_manager

```python
from gpoa_lib.plugin.plugin_manager import plugin_manager

# Machine context
pm = plugin_manager(is_machine=True, username=None)
pm.run()

# User context
pm = plugin_manager(is_machine=False, username='someuser')
pm.run()

# Get a specific loaded plugin by name
plugin = pm.get_plugin('MyPlugin')
if plugin:
    result = plugin.apply()
    print(result)
```

## Read-only compliance with the reference checker

This example observes **filesystem metadata only**, not contents, ACLs, daemon
runtime or boot state. It is not a production security plugin; the trusted
wrapper below is a deliberate opt-in. No application or dconf write is needed.

As a separate administrative/package-install step, install a new trusted regular
file `/usr/lib/gpoa/plugins/file_metadata_status.py` (root-owned, mode `0644`, in
a trusted non-group/world-writable directory). Do not overwrite an existing
entrypoint. Its entire content is:

```python
from gpoa_lib.status_example import create_status_checker

registry_branches = ('Software/Example/FileMetadata',)
contexts = ('machine', 'user')
```

The consumer below runs with its current Machine privileges; it does not require
root. Fixture preparation, intentional drift and cleanup are **outside** each
status call. Use only the disposable fixture, not a managed production path.

```python
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from gpoa_lib import ApplierPluginRunner, PluginStatusResult

branch = 'Software/Example/FileMetadata'
key = branch + '/RequiredFiles'
with TemporaryDirectory(prefix='gpoa-status-example-') as directory:
    # Fixture setup, not checker work.
    path = Path(directory) / 'fixture'
    path.write_text('disposable fixture; contents are not checked')
    path.chmod(0o600)
    runner = ApplierPluginRunner(
        data={branch: {'RequiredFiles': [
            {'path': str(path), 'mode': 0o600, 'uid': os.getuid(), 'gid': os.getgid()},
        ]}},
    )

    # The read-only lifecycle: no check(), create(), apply() or run().
    report = runner.status(keys=[key], timeout=5.0)
    assert isinstance(report, PluginStatusResult)
    assert report.is_compliant, report.detail
    print(json.dumps(report.to_dict(), ensure_ascii=False, allow_nan=False))

    path.chmod(0o640)  # Deliberate fixture drift, outside status.
    drift = runner.status(keys=[key])
    assert drift.status == 'non_compliant' and not drift
    assert path.stat().st_mode & 0o777 == 0o640  # Status did not repair it.
# TemporaryDirectory cleanup is separate from the checker lifecycle.
```

Each selected value is a nonempty list of `{path, mode, optional uid/gid}` rules:
absolute paths and integer modes (`0o600`, not `'0600'`). Missing/nonregular files
and final symlinks are noncompliant; access failures are errors, not absence.
The checker reports complete counts and at most eight samples per key with
`details_truncated`; a sample is not a claim that only eight objects were checked.

For User checking, construct the runner with `uid=target_uid` and prepare a
fixture/source accessible to that user **before** status. The caller must be root
or that same user; an arbitrary caller cannot impersonate another UID. Do not
change production ownership to make a check pass. Identity is established before
imports/factory/observations. Without opt-in, `not_implemented` is not a pass.
See [API_REFERENCE.md](API_REFERENCE.md#read-only-compliance-status) for coverage,
limits, cancellation and the trusted-code (not OS-sandbox) boundary. Review report
confidentiality before logging it; paths and checker facts can be sensitive.

## StorageWriter Examples

### Write to local database
```python
from gpoa_lib import StorageWriter

writer = StorageWriter('local')
writer.write_keys({
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth': '1',
    'Software/BaseALT/Policies/Control/ssh-gssapi-auth': 'enabled',
})
writer.compile()
```

### Write nested dict and compile
```python
from gpoa_lib import StorageWriter

writer = StorageWriter('mydb')
writer.write({
    'Software/BaseALT/Policies/Control': {
        'sshd-gssapi-auth': '1',
    }
})
writer.compile()
```

### Delete keys from database
```python
from gpoa_lib import StorageWriter

writer = StorageWriter('local')
writer.delete_keys([
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth',
])
writer.compile()
```

## Result Examples

### Handle run result
```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(data={
    'Software/BaseALT/Policies/Control': {'sshd-gssapi-auth': '1'},
})
result = runner.run('control')
if result:
    print('Applied successfully')
else:
    print('Error:', result.error)
```

### Check create result
```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(data={})
try:
    result = runner.create('control')
except Exception as exc:
    print(f'Creation raised: {exc}')
else:
    if result:
        print('Created:', type(result.data).__name__)
    else:
        print(f'Could not create: {result.error}')
```

Policy-mode `create()` can raise source-read or constructor exceptions; explicit
creation returns those errors in a failed `Result`. The example does not call
`apply()`. Use `runner.run('control')` to apply through the runner's error-conversion
boundary when no pre-application inspection is needed. Construction itself can
execute trusted code and is not an OS dry-run.

## Auto-resolve Examples

### Resolve applier name from key path
```python
from gpoa_lib import ApplierRunner

name = ApplierRunner.resolve('Software/BaseALT/Policies/Control/sshd-gssapi-auth')
print(name)  # 'control'

name = ApplierRunner.resolve('Software/Policies/Mozilla/Firefox')
print(name)  # 'firefox'
```

### Run with auto-detection
```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(data={
    'Software/BaseALT/Policies/Control': {'sshd-gssapi-auth': '1'},
})
name = runner.run_auto([
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth',
])
print(name)  # 'control'
```

## Force Application Examples

`force=True` is a legacy hint forwarded only to appliers with a `force` attribute.
It does not change the data source, bypass policy enablement or guarantee
reapplication. It is separate from `activation='explicit'`.

### Legacy force flag with a specific database
```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(db_name='policy', force=True)
result = runner.run('control')
```

### Legacy force flag with dictionary input
```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(data={
    'Software/BaseALT/Policies/KDE': {'kwinrc': '1'},
}, force=True)
result = runner.run('kde')
```

### Standalone plugin without plugin_manager

```python
from gpoa_lib import ApplierResult, FrontendPlugin, StorageAdapter

# Define a custom plugin inline
class HelloPlugin(FrontendPlugin):

    def __init__(self, dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
        super().__init__(dict_dconf_db, username, fs_file_cache, registry_path)

    def run(self, **kwargs):
        greeting = self.get_dict_registry(self._registry_path or 'Software/MyOrg/Hello')
        msg = greeting.get('Message', 'Hello World')
        print(msg)
        return ApplierResult.applied(self.plugin_name)  # This example only prints a greeting.

# Use with StorageAdapter
storage = StorageAdapter.from_dict({
    'Software/MyOrg/Hello': {
        'Message': 'Hello from gpoa_lib!',
    }
})
plugin = HelloPlugin(storage.get_dict())
plugin.apply()
# Output: Hello from gpoa_lib!
```

### Plugin with locale/translations

For a manually installed plugin, create
`/usr/lib/gpoa/plugins/localized_applier.py` and the shared
`/usr/lib/gpoa/plugins/locale/` directory with the standard gettext layout
(`ru/LC_MESSAGES/localized_plugin.po` / `.mo`). For an RPM package, install
the same catalog under `/usr/share/locale/` instead. Do not use a nested path
such as `/usr/lib/gpoa/plugins/localized_plugin/locale/`, because nested plugin
directories are not scanned.

```python
from gpoa_lib import ApplierResult, FrontendPlugin


class LocalizedPlugin(FrontendPlugin):
    registry_branches = ('Software/MyOrg/Localized',)

    def __init__(self, dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
        super().__init__(dict_dconf_db, username, fs_file_cache, registry_path)
        self._init_plugin_log(
            message_dict={
                'i': {1: "Localized greeting: {text}"},
                'w': {1: "Missing key {key}"},
            },
            domain="localized_plugin",
        )
        self.config = self.get_dict_registry(
            self._registry_path or self.registry_branches[0])

    def run(self, **kwargs):
        text = self.config.get('Greeting', '')
        if text:
            self.log("I1", {"text": text})
            return ApplierResult.not_implemented(self.plugin_name)
        else:
            self.log("W1", {"key": "Greeting"})
            return ApplierResult.skipped(self.plugin_name, 'Greeting is missing')


def create_machine_applier(dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
    return LocalizedPlugin(dict_dconf_db, username, fs_file_cache, registry_path)
```

## Run Existing Plugin with Custom Data

Use `StorageAdapter.get_dict()` to feed arbitrary data into any existing plugin.

> **Note:** External plugins are installed in `/usr/lib/gpoa/plugins/` which
> is not on Python's `sys.path`. You need to add it before importing:
> ```python
> import sys
> sys.path.insert(0, '/usr/lib/gpoa/plugins')
> ```

### From a specific dconf database

```python
import sys
sys.path.insert(0, '/usr/lib/gpoa/plugins')

from gpoa_lib import StorageAdapter
from udev_applier import UdevApplier

storage = StorageAdapter.from_dconf_db('my_custom_db')
plugin = UdevApplier(storage.get_dict())
plugin.apply()
```

### From a dconf database with prefix filter

```python
import sys
sys.path.insert(0, '/usr/lib/gpoa/plugins')

from gpoa_lib import StorageAdapter
from udev_applier import UdevApplier

storage = StorageAdapter.from_dconf_db_prefix(
    'my_custom_db',
    prefix='Software/BaseALT/Policies/Udev',
)
plugin = UdevApplier(storage.get_dict())
plugin.apply()
```

### From specific keys in a dconf database

```python
import sys
sys.path.insert(0, '/usr/lib/gpoa/plugins')

from gpoa_lib import StorageAdapter
from udev_applier import UdevApplier

storage = StorageAdapter.from_dconf_db_keys('my_custom_db', [
    'Software/BaseALT/Policies/Udev/BlockUSBAll',
    'Software/BaseALT/Policies/Udev/USBAllowList',
])
plugin = UdevApplier(storage.get_dict())
plugin.apply()
```

### From plain dict (no dconf needed)

```python
import sys
sys.path.insert(0, '/usr/lib/gpoa/plugins')

from gpoa_lib import StorageAdapter
from udev_applier import UdevApplier

storage = StorageAdapter.from_dict({
    'Software/BaseALT/Policies/Udev': {
        'BlockUSBAll': '1',
        'USBAllowList': '1234:5678;abcd:ef01',
    }
})
plugin = UdevApplier(storage.get_dict())
plugin.apply()
```

### Override registry_path

Pass `registry_path` to use a different registry key than the plugin's default:

```python
import sys
sys.path.insert(0, '/usr/lib/gpoa/plugins')

from gpoa_lib import StorageAdapter
from udev_applier import UdevApplier

storage = StorageAdapter.from_dict({
    'MyOrg/Custom/Udev': {
        'BlockUSBAll': '1',
    }
})
plugin = UdevApplier(storage.get_dict(), registry_path='MyOrg/Custom/Udev')
plugin.apply()
```

### From dconf database with custom registry_path

```python
import sys
sys.path.insert(0, '/usr/lib/gpoa/plugins')

from gpoa_lib import StorageAdapter
from udev_applier import UdevApplier

storage = StorageAdapter.from_dconf_db('mydb')
plugin = UdevApplier(
    storage.get_dict(),
    registry_path='Software/MyOrg/Policies/DeviceRules',
)
plugin.apply()
```

## Status Reporting

### Read status from ApplierRunner.run()

```python
from gpoa_lib import ApplierRunner, ApplierResult

runner = ApplierRunner(data={
    'Software/BaseALT/Policies/Control': {'sshd-gssapi-auth': '1'},
})
result = runner.run('control')
if not result:
    print('Error:', result.error)
if isinstance(result.data, ApplierResult):
    status = result.data
    print(f'{status.name}: {status.status}')
    print(f'  applied: {status.applied_count}')
    print(f'  failed:  {status.failed_count}')
    print(f'  skipped: {status.skipped_count}')
    for item in status.items:
        print(f'  [{item.result}] {item.key}: {item.action} — {item.detail}')
```

### Collect status from plugin_manager

```python
from gpoa_lib.plugin.plugin_manager import plugin_manager

pm = plugin_manager(is_machine=True, username=None)
pm.run()
for result in pm.results:
    print(f'{result.name}: {result.status} ({result.applied_count} applied)')
```

### Serialize status to dict

```python
result = runner.run('control')
if result.data is not None:
    import json
    print(json.dumps(result.data.to_dict(), indent=2))
```

## Timing Execution

Measure how long an applier or any block of code takes:

```python
from gpoa_lib import ApplierRunner
from gpoa_lib.util.timing import TimedExecution

runner = ApplierRunner(data=my_dict)

with TimedExecution('control') as t:
    result = runner.run('control')

print(f'{t.name}: {t.elapsed:.3f}s')
```
