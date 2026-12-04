# gpoa_lib API Reference

This document describes every public class and function exported by the
`gpoa_lib` package.  For a higher-level overview see `README.md`; for plugin
development instructions see `PLUGIN_DEVELOPMENT_GUIDE.md`.

---

## Table of Contents

1. [Result](#result)
2. [ApplierResult / ItemStatus](#applierresult--itemstatus)
3. [PluginStatusItem / PluginStatusResult / aggregate_status](#pluginstatusitem--pluginstatusresult--aggregate_status)
4. [StorageAdapter](#storageadapter)
5. [StorageWriter](#storagewriter)
6. [ApplierRunner](#applierrunner)
7. [ApplierPluginRunner / PluginRegistration](#applierpluginrunner--pluginregistration)
8. [plugin (abstract base)](#plugin)
9. [FrontendPlugin](#frontendplugin)
10. [applier_frontend](#applier_frontend)
11. [DualContextApplier](#dualcontextapplier)
12. [plugin_manager](#plugin_manager)
13. [Dconf_registry](#dconf_registry)
14. [GppStateManager](#gppstatemanager)
15. [DynamicAttributes / RegistryKeyMetadata](#dynamicattributes--registrykeymetadata)
16. [Data Types](#data-types)
17. [Filters (FilterChecker)](#filters)
18. [TimedExecution](#timedexecution)
19. [Utility Functions](#utility-functions)
20. [Windows Variable Expansion](#windows-variable-expansion)
21. [Path Functions](#path-functions)

---

## Quick Import

```python
from gpoa_lib import (
    Result,
    ApplierResult,
    ItemStatus,
    PluginStatusItem,
    PluginStatusResult,
    aggregate_status,
    StorageAdapter,
    StorageWriter,
    ApplierRunner,
    ExecutionContext,
    ApplierPluginRunner,
    PluginRegistration,
    FrontendPlugin,
    applier_frontend,
    DualContextApplier,
    Dconf_registry,
    GppStateManager,
    DynamicAttributes,
    RegistryKeyMetadata,
)
```

---

## Result

`gpoa_lib.result.Result`

Type-safe return wrapper for gpoa_lib operations.  Follows the same pattern as
`Result` in Rust/Go: successful operations carry `data`, failed ones carry
`error`.

### Constructor

```python
Result(ok, data=None, error=None)
```

| Parameter | Type   | Description |
|----------|--------|-------------|
| `ok`     | `bool` | Whether the operation succeeded. |
| `data`   | any    | Payload on success. |
| `error`  | `str`  | Error description on failure. |

### Class Methods

#### `Result.ok_result(data=None)`

Create a successful result.

**Returns:** `Result`

#### `Result.fail(error)`

Create a failed result.

| Parameter | Type         | Description |
|----------|--------------|-------------|
| `error`  | `str` or `Exception` | Error description. |

**Returns:** `Result`

### Attributes

| Attribute | Type  | Description |
|-----------|-------|-------------|
| `ok`      | `bool` | `True` on success, `False` on failure. |
| `data`    | any    | Payload; application failures also retain their `ApplierResult` here. |
| `error`   | `str`  | Error string (only meaningful when `ok=False`). |

### Usage

```python
result = runner.run('control')
if result:
    print('Applied:', result.data)
else:
    print('Error:', result.error)
```

---

## ApplierResult / ItemStatus

`gpoa_lib.applier_result.ApplierResult`

Execution status returned by appliers and plugins when they finish.
Provides per-item success/failure/skip tracking and overall status.

### ApplierResult

| Attribute | Type   | Description |
|-----------|--------|-------------|
| `name` | `str` | Applier or plugin name (e.g. `'control'`, `'cifs'`). |
| `status` | `str` | Overall status: `'applied'`, `'partial'`, `'failed'`, `'skipped'`, `'not_implemented'`. |
| `items` | `list[ItemStatus]` | Per-item details. |
| `error` | `str` or `None` | Overall error; `skipped()` also mirrors its reason here for compatibility. |
| `metadata` | `dict` | Arbitrary extra data. |

**Properties:**

| Property | Returns | Description |
|-----------|---------|-------------|
| `applied_count` | `int` | Number of successfully applied items. |
| `failed_count` | `int` | Number of failed items. |
| `skipped_count` | `int` | Number of skipped items. |

**Factory Methods:**

| Method | Description |
|--------|-------------|
| `ApplierResult.applied(name, items=None)` | Create a success result. |
| `ApplierResult.skipped(name, reason='')` | Create an intentional skip with an optional reason. |
| `ApplierResult.failed(name, error)` | Create a failure result. |
| `ApplierResult.not_implemented(name)` | Stub for unsupported appliers. |

Counters describe `items`, not the overall result. `failed(name, error)` creates
no items: `status='failed'` with `failed_count=0` is a handler-wide failure, not
success. Inspect `status`, `error` and per-item details together. A skipped result
can have a nonempty `error`; `metadata['skip_reason']` identifies that reason.

Optional metadata used by the CLI and early-plugin barrier:

- `policy_diagnostic`: an explicitly safe reason for display. Do not copy raw
  policy values, original settings or arbitrary backend exception text into it.
- `blocked=True`: the CLI could not construct/apply a handler after original
  capture failed. It does not manufacture failed key items.
- `optional_policy_skips=True`: a partial result contains rejected input rows,
  not failed operations. It may permit Packages under the early-result rules.
  See [early-plugin result rules](PLUGIN_DEVELOPMENT_GUIDE.md#execution-phases-and-packages-prerequisites).

**Serialization:**

```python
result.to_dict()
# Returns: {
#     'name': 'control',
#     'status': 'applied',
#     'error': None,
#     'applied_count': 8,
#     'failed_count': 0,
#     'skipped_count': 2,
#     'items': [{'key': '...', 'action': 'set', 'result': 'success', 'detail': ''}, ...],
#     'metadata': {},
# }
```

### ItemStatus

| Attribute | Type   | Description |
|-----------|--------|-------------|
| `key` | `str`  | Item identifier (registry path, file path, unit name). |
| `action` | `str`  | What was done: `'set'`, `'create'`, `'delete'`, `'skip'`, `'copy'`. |
| `result` | `str`  | Outcome: `'success'`, `'failed'`, `'skipped'`. |
| `detail` | `str`  | Additional info (exit code, error msg). |

### Usage

```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(data=my_dict)
result = runner.run('control')
if not result:
    print('Error:', result.error)
if result.data is not None:
    status = result.data  # ApplierResult
    print(f'{status.name}: {status.status}')
    print(f'  applied: {status.applied_count}')
    for item in status.items:
        if item.result == 'failed':
            print(f'  FAIL: {item.key} — {item.detail}')
```

---

## PluginStatusItem / PluginStatusResult / aggregate_status

`gpoa_lib.plugin_status`, also exported from `gpoa_lib`.
Compliance observations are separate from `ApplierResult`: successful application
does not prove compliance, and checking compliance does not apply a policy.

```text
PluginStatusItem(key, status, detail='', data={})
PluginStatusResult(name, status, items=(), detail='', metadata={}, schema_version=1)
aggregate_status(name, keys, items, *, status=None, detail='', metadata=None)
```

The dictionary defaults above describe fresh containers, not shared objects.
`key` is a full logical registry **value** path. `data` contains checker-selected
facts; `metadata` describes the observation. Non-`compliant` verdicts require a
nonempty text `detail`. The only verdicts are:

| Verdict | Meaning |
|---------|---------|
| `compliant` | Every selected setting was checked and matches. |
| `non_compliant` | Checked settings do not match. |
| `partial` | A fully checked mixture of matching and mismatching objects/settings. **Not** missing coverage. |
| `error` | An observation, input, lifecycle or report-contract failure prevents verification. |
| `not_implemented` | The checker/capability does not support the selection; not success. |

`bool(report)` and `report.is_compliant` are true only for a valid, nonempty
`compliant` report containing only compliant items. They are not transport-success
flags. Models validate representation, not observations or requested-key coverage.

`aggregate_status` enforces a nonempty exact `keys` list/tuple and one typed item
per selected key, matched case-insensitively and returned in selection order.
Missing, duplicate, foreign or invalid items and a contradictory optional `status`
claim produce `error`; foreign/ambiguous facts and report-level extras are dropped.
Error dominates unsupported, which dominates checked mixtures. An empty overall
`error`/`not_implemented` expands to per-key verdicts when the selection is known.
An unrepresentably large report can fall back to an overall error without items.
The function does not read policy/OS state or call a plugin.

Both models have `to_dict()` and `from_dict(payload)`. Serialized reports contain
exactly `schema_version`, `name`, `status`, `items`, `detail`, `metadata`; items
contain exactly `key`, `status`, `detail`, `data`. Unknown/missing fields, invalid
types or schema versions raise `ValueError`. Schema version is integer `1`.
Report items are stored as a tuple; inputs and serialized outputs are recursively
detached. Nested facts remain mutable and are revalidated on serialization.
Only exact built-in JSON types are accepted: string-keyed dicts, lists, strings,
integers, finite floats, booleans and `None`; no coercion, copy hooks or cycles.
The complete compact UTF-8 report is limited to 1 MiB and depth 32 (root depth 0).
Validation is **not secret redaction**: checkers must avoid secrets in facts,
paths, reasons and metadata, and consumers must handle reports accordingly.

See [runner.status](#read-only-compliance-status) for bounded execution and
[EXAMPLES.md](EXAMPLES.md#read-only-compliance-with-the-reference-checker) for a
separate, non-production fixture.

---

## StorageAdapter

`gpoa_lib.storage.storage_adapter.StorageAdapter`

A lightweight, self-contained policy data reader.  It loads registry data from
a dconf binary database or a plain Python dict and exposes the same query
interface that built-in appliers expect (`filter_hklm_entries`, `get_entry`,
etc.).  Unlike `Dconf_registry`, it carries no global state.

### Constructor

```text
StorageAdapter(db_name=None, uid=None, prefix=None, keys=None, data=None,
               *, db_path=None)
```

| Parameter  | Type        | Description |
|-----------|-------------|-------------|
| `db_name`  | `str` or `None` | Database filename under `/etc/dconf/db/`. |
| `uid`      | `int` or `None` | User UID; resolves user-specific dconf path when given. |
| `prefix`   | `str` or `None` | Registry path prefix; only keys under this prefix are kept. |
| `keys`     | `list[str]` or `None` | Exact registry key paths to extract; an empty list disables this filter. |
| `data`     | `dict` or `None`  | Plain dict to use directly (no dconf access). |
| `db_path`  | `str`, `os.PathLike` or `None` | Absolute path to a binary dconf file; used literally, without a UID suffix. |

`db_path` is keyword-only and cannot be combined with `db_name` or `data`.
Without it, legacy `data` precedence over `db_name` is preserved. At most one of
`prefix` or `keys` should be given. Empty filters and dictionary-valued keys have
the [legacy filtering limits](#legacy-storageadapter-filtering-limits) described below.

### Factory Methods

#### `StorageAdapter.from_dict(data)`

Create an adapter from a plain Python dict.

```python
adapter = StorageAdapter.from_dict({
    'Software/BaseALT/Policies/Control': {
        'sshd-gssapi-auth': '1',
    }
})
```

| Parameter | Type  | Description |
|-----------|-------|-------------|
| `data`    | `dict` | Nested dict mapping registry paths to `{name: value}` dicts. |

**Returns:** `StorageAdapter`

---

#### `StorageAdapter.from_dconf_db(db_name, uid=None)`

Load policy data from a dconf binary database.

```python
adapter = StorageAdapter.from_dconf_db('policy')
adapter = StorageAdapter.from_dconf_db('policy', uid=1000)
```

| Parameter  | Type        | Description |
|-----------|-------------|-------------|
| `db_name` | `str`       | Database filename under `/etc/dconf/db/`. |
| `uid`     | `int`       | Optional user UID. Reads `/etc/dconf/db/policy{uid}`. |

**Returns:** `StorageAdapter`

**Requires:** GVdb and GLib GObject introspection packages.

**Path resolution:**
- `from_dconf_db('policy')` → `/etc/dconf/db/policy`
- `from_dconf_db('policy', uid=1000)` → `/etc/dconf/db/policy1000`
- `from_dconf_db('local')` → `/etc/dconf/db/local`

---

#### `StorageAdapter.from_dconf_path(db_path, *, prefix=None, keys=None)`

Read an absolute binary database path, optionally filtering by prefix or exact
keys. Unfiltered reads preserve native GVariant values; the optional legacy
filters have the [dictionary-value limitations below](#legacy-storageadapter-filtering-limits).
A missing, unreadable or corrupt file raises an error; it is never replaced by
empty data or a system database.
Reading does not attach the database to a dconf profile.

```python
adapter = StorageAdapter.from_dconf_path('/absolute/private/policy',
    keys=['Software/Example/count'])
```

**Returns:** `StorageAdapter`

---

#### `StorageAdapter.from_dconf_db_prefix(db_name, prefix, uid=None)`

Load from a dconf database and keep only keys under the given prefix.
See the [legacy filtering limits](#legacy-storageadapter-filtering-limits) for
dictionary-valued keys and empty selections.

```python
adapter = StorageAdapter.from_dconf_db_prefix('policy',
    'Software/BaseALT/Policies/Control')
```

| Parameter | Type        | Description |
|----------|-------------|-------------|
| `db_name` | `str`      | Database filename under `/etc/dconf/db/`. |
| `prefix`  | `str`      | Registry path prefix to filter by. |
| `uid`     | `int`      | Optional user UID. |

**Returns:** `StorageAdapter`

---

#### `StorageAdapter.from_dconf_db_keys(db_name, keys, uid=None)`

Load from a dconf database and keep only the listed keys when the list is
nonempty. **An empty list disables this filter; it does not select nothing.**

```python
adapter = StorageAdapter.from_dconf_db_keys('policy', [
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth',
    'Software/BaseALT/Policies/Control/ldap-tls-check',
])
```

| Parameter | Type        | Description |
|----------|-------------|-------------|
| `db_name` | `str`      | Database filename under `/etc/dconf/db/`. |
| `keys`    | `list[str]` | Exact registry key paths to extract; an empty list leaves the source unfiltered. |
| `uid`     | `int`      | Optional user UID. |

**Returns:** `StorageAdapter`

---

### Legacy StorageAdapter Filtering Limits

These filters are shared by the constructor and the filtered database/path
factories. They are not equivalent to the strict value selection performed by
`ApplierPluginRunner` or explicit-mode `ApplierRunner`.

- Empty or omitted `keys` applies no exact-key filter. With no nonempty `prefix`,
  the entire source is retained. Reject an empty caller selection before using
  this API if it is intended to mean no work.
- Filtering recursively flattens dictionaries. Given
  `{'Software/Example': {'object': {'key': 'value'}}}`, selecting the exact key
  `Software/Example/object` returns `{}`; selecting that prefix produces
  `{'Software/Example/object': {'key': 'value'}}`, not the original object value.
  Use an unfiltered `get_dict()` when the original dictionary-valued keys must be
  retained, or use strict runner selection for supported application routes.

---

### Query Methods

#### `filter_hklm_entries(startswith)`

Return a list of `PregDconf` objects whose keyname starts with `startswith`.
A trailing `%` in `startswith` is stripped before matching.

```python
for entry in adapter.filter_hklm_entries('Software/BaseALT/Policies/Control'):
    print(entry.keyname, entry.valuename, entry.data)
```

| Parameter    | Type   | Description |
|-------------|--------|-------------|
| `startswith` | `str` | Registry path prefix. Trailing `%` is accepted and stripped. |

**Returns:** `list[PregDconf]`

---

#### `filter_hkcu_entries(startswith)`

Alias for `filter_hklm_entries`.  The adapter does not distinguish HKLM / HKCU
hives.

**Returns:** `list[PregDconf]`

---

#### `filter_entries(startswith)`

Alias for `filter_hklm_entries`.

**Returns:** `list[PregDconf]`

---

#### `get_hklm_entry(hive_key)`

Get a single entry as a `PregDconf` object.

| Parameter  | Type  | Description |
|-----------|-------|-------------|
| `hive_key` | `str` | Full registry path, e.g. `Software/BaseALT/Policies/Control/sshd-gssapi-auth`. |

**Returns:** `PregDconf` or `None`

---

#### `get_hkcu_entry(hive_key)`

Alias for `get_hklm_entry`.

**Returns:** `PregDconf` or `None`

---

#### `get_entry(path, preg=True)`

Get a single entry or raw value.

| Parameter | Type   | Description |
|----------|--------|-------------|
| `path`   | `str`  | Full registry path. Backslashes are normalised. |
| `preg`   | `bool` | If `True` (default), return a `PregDconf`. If `False`, return the raw value. |

**Returns:** `PregDconf` | any | `None`

---

#### `get_key_value(key)`

Shorthand for `get_entry(key, preg=False)`.

**Returns:** raw value or `None`

---

#### `get_dict()`

Return a **deep copy** of the internal data dict.  Safe to pass to plugins or
modify without affecting the adapter.

```python
data = adapter.get_dict()
# data is a standalone copy
```

**Returns:** `dict`

---

#### `check_enable_key(key)`

Check whether a registry key is "truthy".  Recognises string values
`True`, `true`, `TRUE`, `yes`, `Yes`, `enabled`, `enable`, `Enabled`,
`Enable`, `1` and non-zero integers.

**Returns:** `bool`

---

## StorageWriter

`gpoa_lib.storage.storage_writer.StorageWriter`

Write policy data to an arbitrary dconf database and compile it.

### Constructor

```text
StorageWriter(db_name=None, uid=None, *, db_path=None)
```

| Parameter | Type   | Description |
|----------|--------|-------------|
| `db_name` | `str`  | Database name under `/etc/dconf/db/`. For example `'local'` writes to `/etc/dconf/db/local.d/local.ini`. |
| `uid`     | `int`  | Optional user UID, appended to `db_name` for all writer operations. Read custom user databases by their resulting literal name, e.g. `StorageAdapter.from_dconf_db('local1007')`. |
| `db_path` | `str`, `os.PathLike` or `None` | Absolute binary output path, without a UID suffix. |

Supply either `db_name` or keyword-only `db_path`, never both. For `db_path`,
the writer uses `<db_path>.d/<basename>.ini` and compiles only that database.
It does not run global `dconf update` or attach the file to an active profile.
See the [temporary database example](EXAMPLES.md#temporary-dconf-database-by-absolute-path).

Each `write()` or `write_keys()` call **merges** new data with the existing INI
file. Duplicate sections are never created. Use `clear()` to start fresh.
`write()`, `write_keys()`, `delete_keys()` and `clear()` return the writer for
method chaining, including when there are no keys to delete.

### Methods

#### `write(data)`

Write a nested dict `{section: {key: value}}` to the database INI file and
create lock entries.

```python
writer = StorageWriter('local')
writer.write({
    'Software/BaseALT/Policies/Control': {
        'sshd-gssapi-auth': '1',
    }
})
writer.compile()
```

| Parameter | Type  | Description |
|----------|-------|-------------|
| `data`   | `dict` | Nested dict of sections and key-value pairs. |

---

#### `write_keys(keys_dict)`

Write a flat dict `{full_path: value}`.  Paths are split at the last `/` into
section and value name.

```python
writer = StorageWriter('local')
writer.write_keys({
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth': '1',
    'Software/BaseALT/Policies/Control/ssh-gssapi-auth': 'enabled',
})
writer.compile()
```

| Parameter   | Type  | Description |
|------------|-------|-------------|
| `keys_dict` | `dict` | Flat dict mapping full registry paths to values. |

---

#### `delete_keys(keys)`

Remove specific keys from the database INI file.  Rewrites the file excluding
the listed keys.

| Parameter | Type        | Description |
|----------|-------------|-------------|
| `keys`   | `list[str]` | Full registry paths to remove. |

---

#### `clear()`

Remove the INI file for this database. The compiled binary database is not
affected; call `compile()` after clearing to regenerate it.

Returns `self` for method chaining.

```python
writer.clear().write({'Section': {'key': 'val'}}).compile()
```

---

#### `compile()`

Compile the database from its INI sources by running `dconf compile`.
Returns `None` on success. Raises `subprocess.CalledProcessError` for a nonzero
exit (including empty stderr), `subprocess.TimeoutExpired` after 30 seconds,
or `OSError` if the compiler cannot be started. Existing direct callers of
`Dconf_registry.dconf_update()` keep log-only error handling unless they pass
`strict=True`.

---

## ApplierRunner

`gpoa_lib.applier_runner.ApplierRunner`

High-level facade for creating and running built-in appliers.  Handles
`StorageAdapter` construction, extra argument injection (username,
file_cache), and error logging.

### Constructor

```text
ApplierRunner(db_name=None, uid=None, data=None, force=False, *,
               activation='policy', db_path=None, registry_profile=False)
```

| Parameter | Type         | Description |
|----------|-------------|-------------|
| `db_name` | `str` or `None` | Dconf database name (passed to `StorageAdapter`). |
| `uid`     | `int` or `None` | User UID. |
| `data`    | `dict` or `None` | Plain dict; when given, no dconf access is performed. |
| `force`   | `bool` | Legacy hint forwarded only to appliers exposing a `force` attribute. Does not select the data source, bypass policy gates or guarantee reapplication. Default `False`. |
| `activation` | `str` | `policy` preserves the legacy enablement gates. `explicit` requires a separately adapted component; it is not authorization or privilege elevation. |
| `db_path` | `str`, `os.PathLike` or `None` | Absolute binary database path for either activation mode; mutually exclusive with `db_name` and `data`. UID never changes this path. |
| `registry_profile` | `bool` | Explicitly read the effective target dconf profile; mutually exclusive with `data`, `db_name` and `db_path`. Read lazily on each creation/run, without changing activation. Default `False`. |

### Policy and explicit activation

`ExecutionContext(activation='policy')` is an immutable caller-supplied value,
not a registry key. Normal `gpoa`/GPO discovery still uses policy mode. Adapted
constructors receive the context **before** computing their enablement; explicit
mode bypasses only the module/GlobalExperimental gate, without manufacturing
GPO flags or changing semantic parameters such as `Enabled=0`. `force` is separate.

The initial built-in pilot supports **machine NTP only**. Other components,
including Firewall and KDE, fail as unsupported before source reads or
construction. Custom prefixes and user NTP execution are not supported yet.

```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(activation='explicit', data={
    'Software/Policies/Microsoft/W32time/Parameters': {'Type': 'NTP'},
    'Software/Policies/Microsoft/W32time/TimeProviders/NtpClient': {'Enabled': 1},
})
checked = runner.check('ntp')  # Routing/capability only; no source or OS writes.
if not checked:
    raise RuntimeError(checked.error)
result = runner.run('ntp')    # Actually starts the already configured client.
if not result:
    raise RuntimeError(result.error)
```

Explicit inputs are read strictly from the supplied dictionary (even `{}`),
named database, `db_path` or explicitly selected `registry_profile`, with native
types, no source fallback, and
only the declared branches/exact keys. Selected keys must include all dependencies.
Creation validates the selected NTP operation and required binaries before any
commands: `Type=NTP`, exactly one client/server `Enabled`, integer/string `0/1`.
Client `0/1` stops/starts the existing client configuration; server `0` selects
the client role, while server `1` also consumes one `NtpServer=host,flags` address.
The existing writer does **not** consume an address in the client operation,
so such assignments, lists of servers, unknown fields and incomplete inputs are
rejected rather than silently ignored. No clock synchronization is certified.

Explicit role operations run `control chrony client/server` and then
`systemctl try-restart chronyd`, rather than relying on a helper's implicit
restart. Disabling server access does not start a stopped daemon. Server enable
adds/activates the requested source **after** the restart; an existing source
(Chrony status `511`, exit 1) is accepted, but other errors fail the operation.
There is no global `chronyc offline`. The address is a runtime setting, not a
persistent edit to `chrony.conf`; a role restart reloads configured sources and
can discard other runtime-only sources. Reapplying restores the selected source.

In both policy and explicit modes, `run()` succeeds only for structured
`applied` without error or any non-success items; negative structured results
remain in `Result.data`.
This validates the handler's report, not every OS command or the resulting OS
state. In particular, legacy policy-mode NTP ignores nonzero command exit codes
and can report `applied` after `systemctl` or `chronyc` fails. Explicit-mode NTP
checks these exit codes (with the documented existing-source exception).
Errors raised during creation/application become failed `run()` results;
the policy-mode `create()` exception boundary is described below.
This changes the former policy-mode invocation-success contract; see the
compatibility note under `run()`. Policy activation gates are unchanged. Legacy
`run_auto()` returns a name rather than an outcome and is deliberately rejected in explicit
mode; use `check()`/`run()` instead. There is no automatic retry, rollback,
resource ownership arbitration, or guarantee of atomic multi-command execution.
The caller must obtain authorization separately (for example via Alterator).

### Polkit output names

`ApplierRunner` and `ApplierPluginRunner` always use separate API Polkit files,
including `create()` results, named calls and supported automatic/key batches.
The three Machine filenames are:

- `49-z-gpupdate-api-49-gpoa_disk_permissions.rules`
- `49-z-gpupdate-api-49-alt_group_policy_permissions.rules`
- `49-z-gpupdate-api-47-alt_group_policy_permissions.rules`

SDK and CLI share the templates; User names are encoded as JavaScript strings.
Output selection is fixed by the SDK
entrypoint, not by `activation`, a registry flag or the selected `data`, `db_name`,
`db_path` or `registry_profile` source. Existing supported execution contexts and
activation gates are unchanged. Calls share the API output set; there is no
separate filename per invocation or per SDK client.

Ordinary `gpoa` keeps the standard GPO filenames. Empty template cleanup removes
only the selected namespace's files, and does not sweep the rules directory.
The API names sort after all five built-in Machine/User GPO template names;
when both return a decision for an action, the earlier GPO rule wins according
to normal Polkit ordering. Other administrators' rules retain native ordering.

**Upgrade:** API files previously written under standard GPO names cannot be
distinguished from old GPO outputs. Reapply them with the updated SDK before the
first complete GPO cleanup. No automatic rename/adoption is attempted. Retired
Polkit journal entries are unused; do not delete the shared resource-state database.

Rendering or staged publication errors produce failed items and a non-successful
`run()` result. A failed write does not truncate the working rule. This is
per-file publication, not an atomic transaction across the three API files.

### Methods

#### `create(applier_name, prefix=None, keys=None)`

Create an applier instance without running it.

```python
runner = ApplierRunner(data=my_dict)
try:
    result = runner.create('control')
except Exception as exc:
    print('Creation failed:', exc)
else:
    if result:
        print('Created:', type(result.data).__name__)
    else:
        print('Could not create:', result.error)
```

| Parameter       | Type        | Description |
|----------------|-------------|-------------|
| `applier_name` | `str`       | Key in the internal applier map (see table below). |
| `prefix`       | `str`       | Policy-mode source filter: appends the literal `applier_name` to the normalized prefix. Does not change the handler's registry branch; rejected in explicit mode. |
| `keys`         | `list[str]` | Policy-mode exact-key filter; `[]` disables key filtering, not application. Explicit mode requires a nonempty selection when supplied. |

**Returns:** `Result` -- `result.data` holds the applier instance on success.

In policy mode an unknown name returns a failed `Result`, but source-read and
constructor errors can escape as exceptions. Explicit-mode `create()` converts
those failures to a failed `Result`. `run()` wraps creation and application errors
in both modes; prefer it when no pre-application inspection is needed. A direct
`result.data.apply()` does not use that runner error-conversion boundary.

Prefix filtering is case-sensitive. For example, `prefix='Software/MyOrg/Policies'`
with handler `'control'` selects `Software/MyOrg/Policies/control`, but Control
still reads `Software/BaseALT/Policies/Control`. This is not a branch-relocation
API and can leave the handler without input. Prefer `keys` in canonical branches
or a `StorageAdapter` filtered to the handler's actual branch.

---

#### `run(applier_name, prefix=None, keys=None)`

Create an applier and call its `apply()` method. In both activation modes,
`result.ok` and `bool(result)` are true only for an `ApplierResult` with status
`applied`, no report-level error, and only successful items. Partial, failed,
skipped, unsupported and unstructured outcomes are not success. Creation and
application errors are returned as a failed `Result`; cancellation still propagates.

In policy mode `keys=[]` means no exact-key filtering, not a no-op. Without a
prefix filter this can apply all of the handler's configured input. Validate
empty selections before calling `run()`.

`result.data` retains the complete `ApplierResult` on failure as well as success.
Read `result.error` for the summary and `result.data.items[*].detail` for every
item-level reason. For control policies, missing facilities, invalid states,
command failures and timeouts retain diagnostics; command failures include the
exit code and up to 4096 bytes of stderr, marked when truncated.
On timeout, the owned control command process group is stopped. This does not
roll back completed changes or stop independently managed services.

**Compatibility change:** policy-mode `run()` no longer reports invocation
success for an incomplete application or a `None` return. Consumers must inspect
`result.data` even when `result` is false to display partial progress and all
failures. Direct applier calls and policy activation switches are unchanged.
`run_auto()` still returns a routing name, not an application-success verdict;
use `run()` when the result is required.

```python
runner = ApplierRunner(data=my_dict)
result = runner.run('control')
if not result:
    print('Error:', result.error)
if result.data is not None:
    status = result.data  # ApplierResult
    print(f'{status.name}: {status.status}, applied={status.applied_count}')
    for item in status.items:
        if item.result != 'success':
            print(item.key, item.result, item.detail)

runner.run('gsettings')  # Reads the handler's canonical branches from my_dict.
```

**Returns:** `Result`

---

#### `resolve(key_or_prefix)`

Determine the applier name from a registry key path or prefix.  Comparison is
case-insensitive and normalises backslashes.

```python
>>> ApplierRunner.resolve('Software/BaseALT/Policies/Control/sshd-gssapi-auth')
'control'
>>> ApplierRunner.resolve('Software/Policies/Mozilla/Firefox')
'firefox'
>>> ApplierRunner.resolve('Software/Unknown/Path')
None
```

| Parameter       | Type  | Description |
|----------------|-------|-------------|
| `key_or_prefix` | `str` | Full registry path or prefix. |

**Returns:** `str` or `None`

---

#### `run_auto(keys)`

Automatically detect the applier from the first key path and run it.

```python
runner = ApplierRunner(data=my_dict)
name = runner.run_auto([
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth',
])
print(name)  # 'control'
```

| Parameter | Type        | Description |
|----------|-------------|-------------|
| `keys`   | `list[str]` | Registry key paths to apply. |

**Returns:** `str` or `None` -- name of the applier that was run.

---

#### `list_appliers() -> list[str]`

Return the list of available applier names.

```python
>>> ApplierRunner.list_appliers()
['control', 'chromium', 'firefox', 'thunderbird', 'yandex_browser',
 'firewall', 'gsettings', 'kde', 'ntp', 'package', 'polkit', 'systemd']
```

### Applier Map

| Name             | Class                 | Registry Branch                                            | Extra Args         |
|-----------------|-----------------------|-----------------------------------------------------------|--------------------|
| `control`        | `control_applier`     | `Software/BaseALT/Policies/Control`                       | -                  |
| `chromium`       | `chromium_applier`    | `Software/Policies/Google/Chrome`                         | `username`         |
| `firefox`        | `firefox_applier`     | `Software/Policies/Mozilla/Firefox`                       | `username`         |
| `thunderbird`    | `thunderbird_applier` | `Software/Policies/Mozilla/Thunderbird`                   | `username`         |
| `yandex_browser` | `yandex_browser_applier` | `Software/Policies/YandexBrowser`                      | `username`         |
| `firewall`       | `firewall_applier`    | `SOFTWARE\Policies\Microsoft\WindowsFirewall\FirewallRules` | -               |
| `gsettings`      | `gsettings_applier`   | `Software\BaseALT\Policies\gsettings`                     | `file_cache`       |
| `kde`            | `kde_applier`         | `Software/BaseALT/Policies/KDE`                           | -                  |
| `ntp`            | `ntp_applier`         | `Software\Policies\Microsoft\W32time\Parameters`          | -                  |
| `package`        | `package_applier`     | `Software\BaseALT\Policies\Packages`                      | -                  |
| `polkit`         | `polkit_applier`      | `Software\BaseALT\Policies\Polkit`                        | -                  |
| `systemd`        | `systemd_applier`     | `Software/BaseALT/Policies/SystemdUnits`                  | -                  |

---

## ApplierPluginRunner / PluginRegistration

`gpoa_lib.applier_plugin_runner`

Explicit administrative execution of built-in appliers and installed plugins.
The default catalog combines packaged routes with trusted installed metadata;
callers need not register handlers. Ordinary `ApplierRunner`, `plugin_manager`
and domain `Plugins`/`PluginsList` behavior remain unchanged.

`registry-view=profile` configures ordinary `gpoa`, not this SDK's source.
The SDK opts in separately with `registry_profile=True`; existing `data`,
`db_name` and `db_path` sources keep their behavior. See
[ordinary gpoa profile mode](README.md#dconf-registry-views-and-original-settings).

### Constructor

```text
ApplierPluginRunner(db_name=None, uid=None, data=None, force=False,
                     registrations=None, *, db_path=None, registry_profile=False)
PluginRegistration(name, module, branches, contexts=('machine',), file_cache=False,
                   activation_contract='independent', status_factory=None,
                   selection_mode='branch', required_keys=(),
                   execution_phase='after_appliers')
```

- `data`: section dictionary; takes precedence over `db_name`, even when empty.
  Each created plugin gets a detached, filtered copy, with nested values intact.
- `db_name`: basename under `/etc/dconf/db`, with strict read errors and native
  GVariant types preserved. There is no fallback to another database or source.
  gpupdate's dconf name escaping is decoded before branch/key selection.
  In user context, `policy` means `policy{uid}`; other names such as `local`
  are literal. Passing a UID binds execution, not ownership of caller-supplied data.
- `db_path`: keyword-only absolute binary database path (`str` or `os.PathLike`),
  mutually exclusive with `db_name` and `data`. It is read literally, without a
  UID suffix, by application, named status and batch status. Read failures never
  select a system database or empty policy.
- `registry_profile=False`: set exactly `True` to select the effective standard
  target profile instead of `data`, `db_name` or `db_path`; combinations, including
  an empty dictionary, are errors. Construction does not capture profile values.
- `uid=None`: machine context using current privileges, without elevation.
  User context requires a positive integer UID, NSS resolution, declared user
  support, and execution as root or that same user. An unsupported user request
  never falls back to the machine factory.
  Real and effective UIDs must match; mixed identities are rejected before
  importing the plugin or calling its factory. This restriction does not apply
  to machine context, which retains the caller's current privileges.
- `registrations=None`: inspect installed Python plugins under
  `/usr/lib/gpoa/plugins` and include packaged built-ins. Explicit registrations
  instead select an isolated plugin-only catalog, including an empty catalog
  for `registrations=[]`. Policy data never supplies executable routes.
- `selection_mode='branch'`: the writer requires its complete configured input;
  discovered handlers reject a truncated selection. Declare `'exact'` only when
  the plugin can safely apply selected values without replacing omitted ones.
  Legacy named calls with explicit registrations retain their filtering rules.
- `required_keys=()`: exact application dependencies within declared branches.
  They must already be selected and present; the SDK never adds them silently.
  Read-only checks do not expand their selection to application dependencies.
- `execution_phase='after_appliers'`: a trusted-code declaration of
  `'after_appliers'` or `'before_packages'`; it is not supplied by policy data
  and does not activate a plugin or grant authorization. See
  [execution phases and Packages prerequisites](PLUGIN_DEVELOPMENT_GUIDE.md#execution-phases-and-packages-prerequisites).
- `module`: a simple entrypoint basename in `/usr/lib/gpoa/plugins`, not an
  arbitrary filesystem path or import expression. Only the selected trusted
  entrypoint is loaded. Application methods cache modules and their Python
  dependencies in the process; restart a long-running application caller after
  updating plugin packages. `status()` instead uses a fresh interpreter each time.
- `branches`: allowed registry subtrees. `contexts` declares `machine` and/or
  `user`. `file_cache=True` explicitly requests a cache for application creation;
  by default factories receive `None`.
- `activation_contract='independent'`: the registered plugin is declared not to
  need GPO enablement adaptation. Legacy factories keep their
  three/four-argument signature. This declaration does not disable internal
  checks in arbitrary plugins. For an adapted gated plugin use `'context'`:
  its factory must accept keyword `execution_context` and pass the exact immutable
  value to the base constructor before any activation decisions. `check()`
  validates the signature; `create()` verifies forwarding before application.
  A signature alone is not proof that a factory constructs a usable plugin.
- `status_factory=None`: no read-only status capability by default. Opt in with
  a simple trusted factory name such as `'create_status_checker'`, not a callable,
  path or import expression. This does not change legacy application factories.

`ApplierPluginRunner.execution_context` always describes explicit caller intent.
Factories accepting `execution_context` receive it; older independent factories
need no change. An independent legacy `**kwargs` factory receives no new context
keyword unless it declares that parameter explicitly. A `'context'` registration
may opt in through `**kwargs`. Normal GPO plugin-manager calls still default to policy mode.

### Effective dconf profile source

After writing its own fragment, the backend compiles its chosen target database.
The write target is an application decision, not inferred from the profile.
Application reads the effective target profile rather than that database in
isolation. Here `local` is only an example target:

```python
from gpoa_lib import ApplierPluginRunner, StorageWriter

target_db = 'local'  # Example only; the backend chooses its write database.
StorageWriter(target_db).compile()  # The backend has already written its fragment.
runner = ApplierPluginRunner(registry_profile=True)
keys = ['Software/BaseALT/Policies/Control/sshd-gssapi-auth']
application = runner.run(keys=keys)  # Applies effective values from the current profile.
compliance = runner.status(keys=keys)  # Compares OS state with the current profile.
```

Machine inputs use `/etc/dconf/profile/system`; User inputs use
`/run/dconf/user/<UID>`. Profiles must already exist. Layer membership and order
come from the current profile and may change. Native dconf resolves priorities
and locks; the SDK runners do not create/rewrite profiles, compile databases or
fall back to an isolated database on errors. The backend must ensure its intended
layer is included. Registry inputs exclude Preferences, GpoPriority, history and
metadata.
Only registry parameters under `/Software/` and `/SOFTWARE/` are captured;
`/usr/bin/dconf` and Gvdb bindings must be available.

Each application call reads fresh values; one exact-key batch shares one detached
snapshot across all handlers. Separate named calls read separate snapshots, even
on the same runner. Complete-branch and required-key validation still uses the
full effective input: omitted sibling keys are not hidden or silently selected.
Capture is not an atomic transaction with unrelated policy writers.

Status passes the source description, not a preloaded profile dictionary, to its
fresh worker. It reads after target identity setup, within the total `timeout`,
with no session bus or compilation. Requests without a checker do not read the
profile. Existing profile trust/output limits apply; application capture has a
30-second limit, while status also obeys its usually shorter total deadline.
Root application rejects effective user-database overrides; User status reads
with the target user's permissions. Checker/User capabilities do not expand.

Successful application of effective values does not prove that an overridden
measure's original value was applied. To check the measure itself, use a separate
`ApplierPluginRunner(data=measure_data).status(keys=keys)`. Neither report identifies
which layer supplied a value. Profile errors are failures, never source fallback.

### Plugin discovery from Python

The SDK inspects `*.py` entrypoints in `/usr/lib/gpoa/plugins`, without importing
them or calling factories/constructors. No extra registration file is required.
It associates factory returns with their classes and reads literal
`registry_branches`; legacy `_registry_branch`, `__registry_path` and related
branch attributes are also recognized. Module-level declarations are supported
for explicit re-exports and factories whose class binding is not static.

Optional class/module attributes describe only implemented capabilities:

```python
registry_branches = ('Software/BaseALT/Policies/Example',)
selection_mode = 'exact'
required_keys = ('Software/BaseALT/Policies/Example/Enabled',)
activation_contract = 'context'
requires_file_cache = False
```

The catalog name is the module basename without a trailing `_applier`.
Machine/User contexts follow nonempty factories; a common `create_plugin`
defaults to Machine unless `contexts` is explicitly declared. A no-op User
factory does not advertise User support. Defining/re-exporting the separate
`create_status_checker` opts into observation; a class's `status()` alone does
not. The optional `status_factory` module attribute can name another declared
read-only factory. Declaring `exact` cannot make an unsafe writer safe.

Inspection accepts up to 256 Python modules, each up to 1 MiB. The directory
and modules must be trusted, owned by root or the caller, not symlinks or
group/world-writable. Broken, non-static or ambiguous descriptions are excluded
with `discovery_errors()` diagnostics. A route conflict raises `ValueError`;
there is no first-match dispatch or hard-coded list of external plugin names.
External `dm_applier` replaces the packaged DM fallback. Create a new runner
after changing installed code; instances retain their catalog snapshot.

`list_handlers(detailed=True)` returns detached descriptions: `name`, `kind`,
`module`, `branches`, `contexts`, `factories`, `entities`, `selection_mode`,
`required_keys`, `application_supported`, `status_factory`, `execution_phase`.
This describes declared entrypoints, not proof that a runtime operation will succeed.

### Methods

| Method | Result |
|--------|--------|
| `list_plugins()` | Registered names; does not check package availability or import code. |
| `list_handlers(detailed=False)` | Names, or detached branch/entity/factory descriptions with `detailed=True`. |
| `discovery_errors()` | Diagnostics for installed modules excluded from automatic routing. |
| `resolve(key_or_prefix)` | Registered name or `None`; raises `ValueError` for ambiguous routes. |
| `check(plugin_name, registry_path=None, keys=None)` | `Result` with routing, context and factory-signature validation. Does not read policy data, construct a plugin, or call its handler. Importing trusted code is still executable activity. |
| `create(plugin_name, registry_path=None, keys=None)` | `Result` containing one `plugin`/`FrontendPlugin`; constructors are executed, so this is not a dry-run. |
| `run(plugin_name=None, registry_path=None, keys=None, *, progress=None)` | Named call: `Result` with `ApplierResult`. Omit the name for an exact-key batch with `BatchApplyResult`. Optional synchronous callback receives `ProgressEvent`. |
| `status(plugin_name=None, registry_path=None, keys=None, *, timeout=5.0)` | Direct `PluginStatusResult`; omit the name to observe every selected key across handlers. |

Registry paths accept a leading slash, backslashes and case-insensitive
matching, with component boundaries. Values themselves are not normalized.
`ApplierPluginRunner.resolve(key)` uses the default installed catalog without
importing handlers. `runner.resolve(key)` uses that runner's catalog snapshot.
Packaged routes currently support Machine execution; unsupported User requests
are rejected rather than invoking a Machine writer. The unified `package` route
is explicitly disabled in the catalog and returns `not_implemented`. The
standalone package applier now consumes supplied storage and dispatches its
resolved plan, but that does not enable this unified route.
`keys` is a nonempty list/tuple of **exact value paths**. Missing, duplicate or
out-of-branch selections fail before construction; `keys=[]` never means all.
Omitting `keys` selects all configured values in the registered branches, not
the entire database. Include every dependency a plugin needs in its registration
and selection; this API cannot recover data omitted by the caller.

`registry_path` overrides the **full branch**, not a prefix to which a plugin
name is appended. Such an override requires factory support for `registry_path`.
Legacy three-argument factories remain supported at their registered branches.
Machine/user factories are selected by context, with `create_plugin` as the
common factory only when the context-specific function is absent. A factory
returning `None` fails; the runner does not try another execution context.

### Built-in application and status support

These are the packaged Machine routes of `ApplierPluginRunner`, not the full
set of modules in ordinary `gpoa`. Application support still requires suitable
input, installed dependencies and sufficient privileges.

The `polkit` route uses the [separate API output names](#polkit-output-names),
including exact-key batches. It does not publish to ordinary GPO rule filenames.

| Handler | Application `run()` | Read-only `status()` |
|---------|---------------------|----------------------|
| `control` | Yes | Yes |
| `systemd` | Yes | No |
| `ntp` | Yes | No |
| `firewall` | Yes | No |
| `chromium` | Yes | No |
| `firefox` | Yes | No |
| `thunderbird` | Yes | No |
| `yandex_browser` | Yes | No |
| `kde` | Yes | No |
| `polkit` | Yes | No |
| `gsettings` | Yes | No |
| `dm` | Yes | No |
| `certificates` | Yes | Yes |
| `package` | No | No |

For a valid status request, a known route without a checker returns
`not_implemented`; an unknown route returns `error`. LAPS and `GPUpdate/Force`
have no packaged SDK routes. LAPS remains available in ordinary `gpoa`;
`Force` is a policy-processing flag, not an independently observed OS setting.
Reading a value through `StorageAdapter` does not confirm its application.

Installed plugins may add capabilities. Use `list_handlers(detailed=True)` to
inspect the current catalog; a declared entrypoint is not proof of runtime success.

The packaged `certificates` route is Machine-only and requires the complete CA
branches. Explicit execution forwards the SDK execution context; ordinary GPO
activation follows the common plugin settings: `Plugins=1` enables it without
a list, while a list-valued `PluginsList` must contain `CertificatesApplier`.
An empty list or `--noplugins` disables it. As with other plugins, a non-list
`PluginsList` does not restrict execution.
See [CA policy and migration](doc/certificates.md). The old external
`certificates_applier` module does not shadow this built-in route.

### Batch application by keys

```python
runner = ApplierPluginRunner(db_name='local')
result = runner.run(keys=selected_keys)
print(result.data.to_dict())  # Also available when bool(result) is False.
```

The SDK resolves every key and validates one detached source snapshot before
constructing handlers. Unknown/ambiguous routes, unsupported contexts, missing
values or required dependencies abort preflight without executing any handler.
Whole-branch writers require all configured keys in their declared branches;
the SDK never silently expands a selection. After preflight each handler runs
once, best-effort, without retries or rollback.

`Result.data` is `BatchApplyResult`: `keys`, `routes`, `errors` and ordered
`results` (`HandlerApplyResult` with `name`, `keys`, original `result`).
Its `status` is `applied`, `partial`, `failed`, `skipped` or `not_implemented`;
only confirmed complete application is truthy. Handler item identifiers may be
files or services, not registry keys. Routes do not fabricate per-key application
proof, and application success is not a fresh compliance observation.

### Optional SDK progress

`runner.run(..., progress=callback)` invokes a synchronous `callback(event)` for
this call only. The keyword is optional; `None` allocates no observer or operation
ID. It does not change source reads, activation, ordering, retries, return types
or result truthiness. It is not available on `status()`, `create()`, legacy
`ApplierRunner` or ordinary `gpoa`/`gpupdate` execution.

`ProgressEvent` is exported from `gpoa_lib`. It is immutable, and `to_dict()`
returns a detached dictionary of simple values:

| Field | Meaning |
|-------|---------|
| `schema_version` | `1`. |
| `operation_id`, `sequence` | One ID per observed call; sequence starts at 1. |
| `kind` | `operation_started`, `plan_ready`, `handler_started`, `handler_finished`, `operation_finished`. |
| `handler` | Canonical catalog name, or `None` for operation-wide events. |
| `completed`, `total`, `unit` | Finished handler attempts, known total or `None`, and `'handlers'`. |
| `ok`, `status` | On completion: the returned `Result.ok` and its standard reported status; otherwise `None`. Unknown report statuses are omitted as `None`. |

For a batch, `plan_ready` follows successful existing preflight and the single
source capture. Each handler then has one start/finish pair; child runners do
not create nested operation events. Batch routing/preflight failure emits only
operation start/finish, without inventing completed handlers.

A named call omits `plan_ready` and uses a total of 1 once processing of a known
supported handler begins. Its start/finish pair includes value selection and
construction, not proof that an OS command ran. A missing selected value therefore
still finishes one failed attempt (`completed=1`) before a constructor runs.
An unknown route or an unsupported built-in handler emits only operation events.

Failed, partial and skipped attempts still advance `completed`. Completion is
not compliance or success: even reported `status='applied'` is not enough without
`ok=True`. The original returned report is authoritative, not the event stream.
Events contain no policy values, item details, exception text or live result
objects. Percentages, localized messages and FD 3/D-Bus transport belong to the
caller; there is no global reporter, environment switch or internal dispatcher.

Callbacks must be fast, nonblocking trusted code and must not mutate the runner
or recursively apply policy. They run in the SDK caller's process/thread, never
in the User privilege worker. Return values do not cancel application. Ordinary
callback errors, including `SystemExit`, disable observation for this call only;
application continues with its real result. Only a generic DEBUG diagnostic is
attempted, without callback/exception text. `KeyboardInterrupt` still propagates;
there is no synthetic successful finish on cancellation or guaranteed delivery
after observer failure/process termination.

Non-callable and asynchronous callbacks raise `TypeError` before execution.
A synchronous wrapper returning asynchronous work is disabled; a returned
coroutine is closed, not awaited. The SDK starts no event loop, thread or queue
and cannot forcibly time-limit a blocked callback. Use a nonblocking transport
adapter. See [the progress example](EXAMPLES.md#sdk-application-progress).

### SecurityService integration boundary

The `resolve(key)` -> `ApplierPluginRunner(db_name='local')` -> `run(name)`
protocol used by [SecurityService dev](https://altlinux.space/alterator/alterator-backend-security/src/branch/dev/backend/security_backend/service/service.py)
is supported for built-ins and plugins. A legacy import can be replaced with:

```python
from gpoa_lib.applier_plugin_runner import ApplierPluginRunner as ApplierRunner
```

This preserves the consumer's calls, not fixes its own logic. The reviewed
`dev` snapshot `dccda0b2` calls `run(name)` without a key selection, so each call
uses the handler's configured branches, including sibling dconf fragments.
Its status methods remain unimplemented. Its early `if not result` also treats
`partial` as an execution error before examining the retained `ApplierResult`.
The SDK does not change truthiness to work around that. Fragment persistence,
compilation exception handling and response-code mapping remain consumer-owned.
New consumers should use `run(keys=...)` and independent `status(keys=...)`,
with desired values supplied through `data=` or the chosen compiled database.

### Read-only compliance status

`runner.status(keys=selected_keys)` routes an exact-key batch without naming
handlers. One fresh worker reads one desired-source snapshot under the target
identity, then calls the declared checkers. The timeout and output/report budgets
cover the entire batch, not each checker separately. A timeout or broken worker
returns an error for the known selection, never an incomplete success.

The result contains every selected key in selection order, plus bounded
`metadata['routes']` and `metadata['handlers']`. Unsupported checks remain
`not_implemented`, unknown routes and missing/invalid observations remain
`error`; neither disappears from the denominator. A known handler can still be
observed when another key has no route. No-capability batches do not read or
serialize the desired source. Application selection limits do not restrict
read-only observation of a subset. OS observations are fresh but not an atomic
snapshot of the entire host.

The packaged `control` route has a read-only checker: it queries the facility's
state list and current state, interpreting numeric expectations by the same
index convention as application. It never sends a setter command. Invalid
assignments, unavailable queries and unknown observed states are `error`, not
compliance. The Machine-only `certificates` route also has a checker: it compares
local system CA trust and saved management state with the selected policy. It
does not certify repository access or APT index readiness. Other packaged routes
without checkers return `not_implemented`; an explicit key selection is retained
as per-key unsupported observations.

Call `runner.status(...)` directly, **not** `check()`/`create()` first: those are
application APIs and may import/construct stateful appliers. Status never routes
through them, application factories, `apply()`, `run()`, or application history.
`force` has no effect. Without `status_factory`, a valid request returns
`not_implemented` before reading/serializing the source, importing the selected
module, running a constructor or creating a cache. No legacy-factory fallback exists.

The opted-in entrypoint implements:

```python
def create_status_checker(data, *, username=None, registry_path=None,
                          execution_context=None):
    ...  # Return plugin/FrontendPlugin with the exact supplied execution_context.
```

The factory must forward that same context to the base constructor and leave
`file_cache=None`, even if the registration requests an application cache.
Imports, factory, constructor and `status()` must be read-only: no managed-file
writes, storage compilation, cache, new session bus or dconf service. This is a
contract for **trusted executable code**, not an OS sandbox or a write filter.
It does not make arbitrary legacy constructors safe. The reference checker in
`gpoa_lib.status_example` is opt-in only and observes filesystem metadata, not
file contents, ACLs, daemon runtime or reboot state. It does not implement every
security measure or add status support to existing production plugins.

Each call uses a fresh Python interpreter (`-I -B`). For User requests, identity
setup is inside the worker before SDK/checker imports, source reads and factory
execution. Root sets the target UID, primary GID and supplementary groups; a
same-user caller retains its groups. Both use the NSS username and HOME. Machine
retains the caller's current identity without elevation. Status does not use
`with_privileges()` or start a D-Bus session.

With `db_path`, User status opens the file only after identity setup, not by
preloading it as root. The target user needs read access to the file and search
access to its parent directories; this also applies to temporary directories.

The default **total** deadline is 5 seconds; `timeout` must be a positive finite
number. It covers source/identity/import/construction/checking/report collection,
not a separate timeout for every phase. Cleanup has a further 0.25-second budget.
Only the owned worker/process group is stopped; the worker is reaped on success,
failure and cancellation. Framed IPC does not wait for pipe EOF held by descendants.
Process control is not a guarantee against uninterruptible kernel I/O or code
that deliberately escapes the process group.

Request, selection-control and report JSON frames are limited independently to
1 MiB, depth 32 and numeric literals of 4300 characters (plus an optional sign).
Policy data must use the exact JSON types described above; unsupported/nonfinite
values are errors, never stringified. Worker stdout/stderr share a 64 KiB budget;
their contents are discarded, not returned as diagnostics. SDK-generated errors
omit arbitrary exception text. Checker-supplied facts still require confidentiality
review; schema validation does not sanitize them.

Selection uses the same explicit source, native dconf types and exact key rules,
with no fallback on read failure or empty caller data. Every selected key must be
accounted for; report name comes from the trusted registration. Failures after
selection retain per-key errors; early source/identity failures may have no items.
`KeyboardInterrupt` propagates after cleanup instead of becoming a verdict.
See the status-model section for aggregation and boolean semantics.

### Outcomes and trust

For named `run(name, ...)`, `Result.data` contains an `ApplierResult`.
`result.ok` is true only for `status == 'applied'`, without an error or
failed/skipped items. `partial`, `failed`, `not_implemented`, `skipped`, and
legacy boolean/None responses do not confirm application. Negative structured
outcomes retain their original report; import/read/construction/execution
exceptions return a failed result.

For `run(keys=...)`, `Result.data` contains a `BatchApplyResult`, including on
preflight failure. Success requires complete key routing and successful reports
from every handler. Inspect its `errors` for preflight failures and `results`
for the original per-handler results, including negative `ApplierResult` reports.
A batch payload is not a single `ApplierResult`; `bool(batch_report)` is true
only when `batch_report.status == 'applied'`.

This validates a plugin's report, not independent OS compliance. Plugins are
trusted code running with the caller's or selected user's privileges, not a
sandbox. There is no automatic retry, transaction, rollback, or fallback to a
different applier after execution; a failed call may already have changed state.

### Example

```python
from gpoa_lib import ApplierPluginRunner, PluginRegistration

branch = 'Software/Example/Settings'
registration = PluginRegistration('example', 'example_applier', (branch,))
key = branch + '/Setting'
runner = ApplierPluginRunner(db_name='local', registrations=[registration])
name = runner.resolve(key)
if name is None:
    raise ValueError('No registered plugin for this key')
checked = runner.check(name, keys=[key])
if not checked:
    raise RuntimeError(checked.error)
result = runner.run(name, keys=[key])
if not result:
    raise RuntimeError(result.error)
```

These names are illustrative; use the installed plugin's actual entrypoint and
input contract. Only the selected setting is passed. The runner does not
implement missing plugin handlers, which may return `not_implemented`.
Backend integrations should resolve and preflight **all** selected measures
before writing/compiling fragments, then pass each plugin its exact measure keys.

---

## plugin

`gpoa_lib.plugin.plugin.plugin`

Abstract base class for all plugins (built-in and external).  Provides
`apply()`, `apply_user()`, optional `status()`, `get_dict_registry()`, and structured logging.

### Constructor

```text
plugin(dict_dconf_db=None, username=None, fs_file_cache=None, registry_path=None,
       *, execution_context=None)
```

| Parameter        | Type   | Description |
|-----------------|--------|-------------|
| `dict_dconf_db` | `dict` | Policy data (usually from `StorageAdapter.get_dict()` or `plugin_manager`). |
| `username`      | `str`  | Target username for user-scoped plugins. |
| `fs_file_cache` | object | File cache instance. |
| `registry_path` | `str`  | Custom registry subkey prefix for this plugin. |

### Methods

#### `apply(**kwargs)` *(final)*

Apply the plugin with current privileges.  Calls `self.run(**kwargs)`.

#### `apply_user(username, **kwargs)` *(final)*

Apply the plugin with user privileges using `with_privileges()`.

| Parameter  | Type  | Description |
|-----------|-------|-------------|
| `username` | `str` | User to run as. |

**Returns:** result of `run()` on success, `False` on failure.

#### `status()` *(optional, overridable)*

Override public `status()` to return `PluginStatusResult` from fresh observations.
The default is `not_implemented`; `run()` remains abstract, so old run-only
subclasses remain valid. Application outcomes and `check()` are not compliance
verdicts.

Report validation, detachment, safe exception handling, user identity, whole-call
deadlines and selection coverage belong to `ApplierPluginRunner.status()`.
Direct calls on an existing object do not provide those guarantees.

#### `get_dict_registry(prefix='')` *(final)*

Get one registry section by its exact dictionary key, not a recursive subtree.

| Parameter | Type  | Description |
|----------|-------|-------------|
| `prefix` | `str` | Exact section name. Default: `''`; returns `{}` unless the input contains that section. |

**Returns:** `dict`

For the complete section dictionary, use `self.dict_dconf_db`. The method does
not normalize case or separators in section names.

#### `run(**kwargs)` *(abstract)*

The main plugin logic.  **Must** be overridden by subclasses.  May return
`ApplierResult` for per-item status tracking, or `bool`/`None` for backward
compatibility.

#### `_init_plugin_log(message_dict=None, locale_dir=None, domain=None)`

Initialise the plugin-specific logger.

| Parameter       | Type   | Description |
|----------------|--------|-------------|
| `message_dict`  | `dict` | Mapping of message codes to format strings. |
| `locale_dir`    | `str`  | Path to locale directory. |
| `domain`        | `str`  | Gettext domain. |

#### `log(message_code, data=None)`

Log a message.  Uses the plugin-specific logger if initialised, otherwise
falls back to the global `log()`.

| Parameter       | Type   | Description |
|----------------|--------|-------------|
| `message_code`  | `str`  | Code like `'W1'`, `'E2'`, `'D134'`. |
| `data`          | `dict` | Context data for the message. |

### Attributes

| Attribute        | Type  | Description |
|-----------------|-------|-------------|
| `dict_dconf_db` | `dict` | Policy data. |
| `file_cache`    | object | File cache. |
| `username`      | `str`  | Target username. |
| `_registry_path` | `str` or `None` | Custom registry path prefix. |
| `plugin_name`   | `str`  | Class name (auto-set). |

---

## FrontendPlugin

`gpoa_lib.plugin.plugin_base.FrontendPlugin`

Base class for external frontend plugins.  Inherits from `plugin`.

Subclass this, implement `run()`, and install the module under
`/usr/lib/gpoa/plugins/`.  The plugin manager discovers and loads it
automatically.

### Constructor

```text
FrontendPlugin(dict_dconf_db=None, username=None, fs_file_cache=None, registry_path=None,
               *, execution_context=None)
```

### Abstract Methods

#### `run(**kwargs)`

The main plugin logic. **Must** be overridden. Return `ApplierResult` to make
the outcome observable to the standalone runner and plugin manager. The
standalone runner does not accept `bool` or `None` as successful application.

### Example

```python
from gpoa_lib import ApplierResult, FrontendPlugin

class MyPlugin(FrontendPlugin):
    registry_branches = ('Software/MyOrg/Policies',)

    def run(self, **kwargs):
        data = self.get_dict_registry(self.registry_branches[0])
        for key, value in data.items():
            self.log('D1', {'key': key, 'value': value})
        # A skeleton that only logs input has not applied a policy.
        return ApplierResult.not_implemented(self.plugin_name)

def create_machine_applier(dict_dconf_db, username, file_cache):
    return MyPlugin(dict_dconf_db, username, file_cache)

def create_user_applier(dict_dconf_db, username, file_cache):
    return MyPlugin(dict_dconf_db, username, file_cache)
```

---

## applier_frontend

`gpoa_lib.frontend.applier_frontend.applier_frontend`

Abstract base class for policy appliers.  Every applier inherits from this
ABC and must implement `apply()`.

```python
class applier_frontend(ABC):
    def __init__(self, regobj):
        pass
    @abstractmethod
    def apply(self, **kwargs):
        '''Apply policies. Optionally return ApplierResult for status reporting.'''
        raise NotImplementedError
```

| Parameter | Type   | Description |
|----------|--------|-------------|
| `regobj` | `Dconf_registry` | Registry storage object. |

### Helper functions (module-level)

```text
check_experimental_enabled(storage)    -> bool
check_windows_mapping_enabled(storage) -> bool
check_module_enabled(storage, module_name)     -> Optional[bool]
check_enabled(storage, module_name, is_experimental, *, execution_context=None) -> bool
```

These helpers check registry flags in `Software/BaseALT/Policies/GPUpdate`
to determine whether an applier module should run. `check_enabled()` bypasses
the module/experimental gates for an explicit execution context; the other
helpers keep reading policy flags. This does not authorize an operation or
validate its input.

---

## DualContextApplier

`gpoa_lib.frontend.applier_frontend.DualContextApplier`

Intermediate base class for appliers that need separate admin-context and
user-context execution phases.  Inherits from `applier_frontend`.

Use this when an applier runs different logic depending on whether it is
called with root privileges (admin context) or dropped user privileges
(user context).

### Methods

| Method | Description |
|--------|-------------|
| `admin_context_apply()` | Override to implement admin-privileged policy application. Default: `pass`. |
| `user_context_apply()` | Override to implement user-context policy application. Default: `pass`. |
| `apply()` | Calls `admin_context_apply()`. Do **not** override in subclasses. |

### Usage Example

```python
from gpoa_lib import DualContextApplier

class my_applier_user(DualContextApplier):
    def __init__(self, storage, username):
        self.storage = storage
        self.username = username

    def admin_context_apply(self):
        # runs as root
        pass

    def user_context_apply(self):
        # runs with user privileges
        pass
```

---

## plugin_manager

`gpoa_lib.plugin.plugin_manager.plugin_manager`

Internal class that discovers, loads, and runs packaged and external plugins
for one execution phase. External plugins normally live in `/usr/lib/gpoa/plugins/`.
Standalone consumers should prefer `ApplierPluginRunner`.

### Constructor

```text
plugin_manager(is_machine, username, *, registry_view=None,
               phase='after_appliers', plugin_dirs=None, plugins_disabled=False)
```

| Parameter    | Type  | Description |
|-------------|-------|-------------|
| `is_machine` | `bool` | `True` for machine context, `False` for user. |
| `username`   | `str`  | Target username. |
| `registry_view` | object or `None` | Selected CLI registry-view snapshot; `None` uses the existing policy database path. |
| `phase` | `str` | Only `'after_appliers'` (default) or `'before_packages'`; loads the matching plugins, not both phases. |
| `plugin_dirs` | iterable of paths or `None` | Trusted external plugin directories; `None` uses `/usr/lib/gpoa/plugins/`. Packaged routes remain separate. |
| `plugins_disabled` | `bool` | Disable plugin execution regardless of policy activation switches. |

The ordinary controller runs a separate `phase='before_packages'` manager
before Packages and an `after_appliers` manager later. The default constructor
alone does not execute early plugins such as Certificates.

Without `PluginsList`, early indirect/re-exported factories use module-level
declarations and run even without a statically identifiable class name. With a
nonempty class allowlist, opaque factories fail the early phase before import;
an empty allowlist disables external early plugins. See the
[early factory contract](PLUGIN_DEVELOPMENT_GUIDE.md#execution-phases-and-packages-prerequisites).

### Methods

#### `run()`

Execute the plugins loaded for this phase. Uses `apply()` for machine context,
`apply_user()` for user context.  Results are collected in
``self.results`` as a ``list[ApplierResult]``.

The early phase requires structured results and is not executed twice by the
same manager. After `run()`, `packages_ready` reports whether the early results
permit Packages for this target. Missing or disabled plugins add no dependency;
Machine-only plugins are not applied or automatically checked in a User pass.
This is configuration readiness, not proof of repository reachability or current
APT indexes.

#### `load_plugins()`

Discover and instantiate enabled packaged/external plugins for the selected phase.

**Returns:** `list[plugin]`

#### `get_plugin(name)`

Retrieve a loaded plugin instance by name.

| Parameter | Type  | Description |
|----------|-------|-------------|
| `name`   | `str` | Plugin class name. |

**Returns:** `plugin` instance or `None`.

---

## Dconf_registry

`gpoa_lib.storage.dconf_registry.Dconf_registry`

Low-level dconf registry access.  Uses **class-level** state (shared across
instances).  This class is used internally by the full gpupdate stack.
External consumers should prefer `StorageAdapter`.

### Key Class Methods

| Method | Description |
|--------|-------------|
| `get_key_value(key)` | Read a single key via `dconf read`, with fallback to `_dconf_db` binary database when D-Bus is unavailable. |
| `get_key_values(keys)` | Read multiple keys. |
| `get_matching_keys(path)` | Recursively list keys under a dconf path. |
| `get_dictionary_from_dconf_file_db(uid=None, path_bin=None, save_dconf_db=False)` | Read a GVdb binary database into a dict. |
| `dconf_update(uid=None, db_name=None, strict=False, *, db_path=None)` | Compile only `db_path` from `<db_path>.d/`, or use the existing named/policy database rules. `db_path` and `db_name` are mutually exclusive. `strict=True` propagates compiler failures. |
| `filter_entries(startswith, registry_dict=None)` | Filter the global registry dict by prefix. |
| `apply_template(uid)` | Write dconf profile for a user. |
| `set_info(key, data)` | Store metadata. |
| `get_info(key)` | Retrieve metadata. |

### Key Class Attributes

| Attribute | Description |
|-----------|-------------|
| `global_registry_dict` | Merged registry from all GPTs. |
| `_dconf_db` | Raw dconf database dict. |
| `_username` | Current username. |
| `_uid` | Current UID. |
| `_envprofile` | Profile environment (`'system'` or user). |

---

## GppStateManager

`gpoa_lib.storage.gpp_state.GppStateManager`

Manages GPP element lifecycle across gpupdate runs: `applyOnce`,
`removePolicy`, and GPO unlink cleanup.

### Constructor

```python
GppStateManager(username=None)
```

| Parameter  | Type  | Description |
|-----------|-------|-------------|
| `username` | `str` or `None` | User name; `None` or `'Machine'` for machine context. |

### Methods

#### `get_previous(element_type)`

Get previously applied elements for a given type.

| Parameter       | Type  | Description |
|----------------|-------|-------------|
| `element_type` | `str` | Element type name (e.g. `'Files'`, `'Shortcuts'`). |

**Returns:** `list[dict]`

---

#### `find_removed(element_type, current)`

Find elements removed since last run.

| Parameter       | Type        | Description |
|----------------|-------------|-------------|
| `element_type` | `str`       | Element type name. |
| `current`      | `list[dict]`| Current element list. |

**Returns:** `list[dict]`

---

#### `should_skip(element, element_type)`

Check if an element with `applyOnce` has already been applied.

| Parameter       | Type  | Description |
|----------------|-------|-------------|
| `element`      | `dict` | Element dictionary (must contain `uid` and `apply_once`). |
| `element_type` | `str`  | Element type name. |

**Returns:** `bool` -- `True` means the element should be skipped.

---

#### `mark_applied(element, element_type, element_obj=None)`

Mark an element as applied (timestamp is stored).

| Parameter      | Type  | Description |
|---------------|-------|-------------|
| `element`     | `dict` | Element dictionary. |
| `element_type`| `str`  | Element type name. |
| `element_obj` | object | Original element object to set `.applied` on. |

---

#### `cleanup_removed(element_type, current, handler, *, allow_bypass_errors=True)`

Find and clean up removed elements using the provided handler.

| Parameter       | Type        | Description |
|----------------|-------------|-------------|
| `element_type` | `str`       | Element type name. |
| `current`      | `list[dict]`| Current element list. |
| `handler`      | `callable`  | `handler(element_dict, username)` performing cleanup. |
| `allow_bypass_errors` | `bool` | Whether an element's `bypass_errors` may suppress cleanup exceptions; defaults to `True`. Files/INI/Folders appliers pass `False` so failures reach frontend reporting. |

### Module-level Functions

| Function | Description |
|----------|-------------|
| `get_previous_elements(element_type, username=None)` | Get previous elements from dconf. |
| `find_removed_elements(current_elements, previous_elements, key_field='uid')` | Diff current vs previous. |
| `find_gpo_removed_elements(current_gpos, previous_elements)` | Find elements from unlinked GPOs. |
| `is_element_applied(element, element_type, username=None)` | Check applyOnce status. |
| `mark_element_applied(element, element_type, username=None, element_obj=None)` | Mark applied. |
| `get_current_gpo_guids()` | Get currently linked GPO GUIDs. |
| `cleanup_file(element, username=None)` | Remove a deployed file. |
| `cleanup_shortcut(element, username=None)` | Remove a .desktop file. |
| `cleanup_folder(element, username=None)` | Remove a deployed folder. |
| `cleanup_envvar(element, username=None)` | Remove an environment variable. |
| `cleanup_inifile(element, username=None)` | Remove an INI setting. |

### Element Type Map

| Class Name      | Storage Name          |
|----------------|----------------------|
| `inifile`       | `Inifiles`           |
| `fileentry`     | `Files`              |
| `folderentry`   | `Folders`            |
| `shortcut`      | `Shortcuts`          |
| `drivemap`      | `Drives`             |
| `envvar`        | `Environmentvariables` |
| `networkshare`  | `Networkshares`      |
| `printer`       | `Printers`           |
| `service`       | `Services`           |

---

## DynamicAttributes / RegistryKeyMetadata

`gpoa_lib.storage.dynamic_attributes`

### DynamicAttributes

A generic attribute container that stores arbitrary key-value pairs and
sanitises string values (replaces quotes with double-prime characters).

```python
attr = DynamicAttributes(name='test', value=42)
attr.items()   # yields (key, value) pairs
dict(attr)     # convert to dict
```

#### Constructor

```python
DynamicAttributes(**kwargs)
```

#### Methods

| Method | Description |
|--------|-------------|
| `items()` | Iterate `(key, value)` pairs; `filters` is always last. |
| `get_original_value(key)` | Get value with quote restoration. |

---

### RegistryKeyMetadata

`DynamicAttributes` subclass storing metadata about a registry key.

```python
meta = RegistryKeyMetadata(
    policy_name='ControlPolicy',
    type='string',
    is_list=False,
    mod_previous_value=None,
)
```

#### Constructor

```python
RegistryKeyMetadata(policy_name, type, is_list=None, mod_previous_value=None)
```

| Parameter             | Type  | Description |
|----------------------|-------|-------------|
| `policy_name`        | `str` | Name of the policy. |
| `type`               | `str` | Value type (`'string'`, `'int'`, etc.). |
| `is_list`            | `bool` or `None` | Whether the value is a list. |
| `mod_previous_value` | any   | Previous value modifier. |

#### Attributes

| Attribute | Description |
|-----------|-------------|
| `policy_name` | Policy name. |
| `type` | Value type. |
| `reloaded_with_policy_key` | Set to `None` initially. |
| `is_list` | List flag. |
| `mod_previous_value` | Modifier. |

---

## Data Types

### PregDconf

`gpoa_lib.storage.dconf_registry.PregDconf`

Represents a single registry entry as extracted from dconf.

```python
PregDconf(keyname, valuename, type_preg, data)
```

| Attribute  | Type  | Description |
|-----------|-------|-------------|
| `keyname`  | `str` | Registry key path (without value name). |
| `valuename` | `str` | Value name. |
| `hive_key` | `str` | `keyname + '/' + valuename` (auto-generated). |
| `type`     | `int` | PREG type constant. |
| `data`     | any   | The actual value. |

### gplist

`gpoa_lib.storage.dconf_registry.gplist`

A `list` subclass with two convenience methods:

| Method | Description |
|--------|-------------|
| `first()` | Return the first element or `None`. |
| `count()` | Return `len(self)`. |

---

## Filters

`gpoa_lib.util.check_filters`

The `FilterChecker` class evaluates GPO targeting filters.  All check methods
are `@staticmethod` or `@classmethod` and accept `(filter_obj, username=None)`.

### FilterChecker

```python
from gpoa_lib.util.check_filters import FilterChecker
```

#### Static Check Methods

Each returns `bool` (`True` = filter passes).

| Method | Filter Class | Description | Key Attributes |
|--------|-------------|-------------|----------------|
| `check_computer` | `FilterComputer` | Match computer name | `name`, `type` (`'NETBIOS'` or `'DNS'`) |
| `check_domain` | `FilterDomain` | Match domain | `name`, `userContext` |
| `check_date` | `FilterDate` | Date matching | `period` (`'WEEKLY'`/`'MONTHLY'`/`'YEARLY'`), `dow`, `day`, `month`, `year` |
| `check_user` | `FilterUser` | Match username or SID | `name`, `sid` |
| `check_group` | `FilterGroup` | Match group membership | `name`, `sid`, `userContext` |
| `check_variable` | `FilterVariable` | Match environment variable | `variableName`, `value` |
| `check_time` | `FilterTime` | Time-of-day range | `begin`, `end` (ISO format) |
| `check_cpu` | `FilterCpu` | Minimum CPU speed | `speedMHz` |
| `check_battery` | `FilterBattery` | Check battery presence | (none) |
| `check_disk` | `FilterDisk` | Minimum free disk space | `drive` (`'%SystemDrive%'`), `freeSpace` (GB) |
| `check_language` | `FilterLanguage` | System/user locale | `language` (LCID), `default`, `system` |
| `check_ram` | `FilterRam` | Minimum RAM | `totalMB` |
| `check_file` | `FilterFile` | File/folder existence | `path`, `type` (`'EXISTS'`), `folder` (`'0'`/`'1'`) |
| `check_iprange` | `FilterIpRange` | IP address in range | `min`, `max`, `useIPv6` |
| `check_macrange` | `FilterMacRange` | MAC address in range | `min`, `max` |

#### Class Methods

| Method | Description |
|--------|-------------|
| `reset_cache()` | Clear all internal caches (call between GPO processing sessions). |

#### Domain Names

`check_domain()` obtains domain information from the current Kerberos context
(or the target user's context for a User filter). An expected name containing
a dot is matched against the FQDN; other names are matched against NetBIOS.
There is no public resolver-injection hook.

---

## TimedExecution

`gpoa_lib.util.timing.TimedExecution`

Context manager for measuring elapsed time using `time.monotonic()`.

| Attribute | Type   | Description |
|-----------|--------|-------------|
| `name`    | `str`  | Label for the timed block. |
| `elapsed` | `float` | Seconds elapsed (available after the block exits). |

```python
from gpoa_lib.util.timing import TimedExecution

with TimedExecution('my_operation') as t:
    do_work()
print(f'{t.name}: {t.elapsed:.3f}s')
```

---

## Utility Functions

`gpoa_lib.util.util`

| Function | Signature | Description |
|----------|-----------|-------------|
| `get_machine_name()` | `() -> str` | Get the machine NetBIOS name (e.g. `DC0$`). |
| `is_machine_name(name)` | `(str) -> bool` | Check if a name is the machine name. |
| `get_homedir(username)` | `(str) -> str` | Get user's home directory path. |
| `get_user_info(username)` | `(str) -> pwd.struct_passwd` | Get passwd entry (cached). |
| `homedir_exists(username)` | `(str) -> bool` | Check home directory exists. |
| `mk_homedir_path(username, homedir_path)` | `(str, str) -> None` | Create the complete relative path below an existing user's home. New directories get the user's UID/GID; existing ownership and permissions are preserved. Absolute paths, `..`, and symlinks below the home are rejected. |
| `string_to_literal_eval(string)` | `(str) -> any` | Safely evaluate a string literal. |
| `get_uid_by_username(username)` | `(str) -> Optional[int]` | Resolve username to UID; return `None` when the account is unknown. Other lookup errors can propagate. |
| `runcmd(command_name)` | `(list) -> Optional[tuple[int, str]]` | Return (rc, stdout), including nonzero exits; return `None` on a caught launch/read/wait exception. Check before unpacking. |
| `traverse_dir(root_dir)` | `(str) -> list[str]` | Recursively list files. |
| `utc_to_local(utc_str)` | `(str) -> str` | Convert UTC timestamp to local time. |

---

## Windows Variable Expansion

`gpoa_lib.util.windows_vars`

| Function / method | Description |
|-------------------|-------------|
| `expand_windows_var(text, username=None)` | Expand supported `%NAME%` macros in one pass; names are case-insensitive and unknown macros remain unchanged. |
| `WindowsVarExpander.expand(text, username=None)` | Class entrypoint with the same expansion contract. |
| `WindowsVarExpander.clear_cache()` | Clear cached macro maps and XDG desktop-directory results. |

Path-valued macros receive a trailing `/`. Identity values such as
`%USERNAME%`, `%LOGONUSER%`, `%COMPUTERNAME%`, `%DOMAINNAME%`, `%LDAPUSERSID%`
and `%CURRENTPROCESSID%` do not. `%COMPUTERNAME%` removes only the terminal machine
account `$`; `get_machine_name()` itself still returns the account name.

`%LDAPUSERSID%` is looked up only when that complete macro is requested and
`username` is supplied. Expanding `%HOME%` or other ordinary macros does not
request a user SID. This is not a promise that expansion performs no other
NSS or domain discovery. Without `username`, `%USERNAME%`, `%LOGONUSER%` and
`%LDAPUSERSID%` remain unexpanded; path macros use their machine defaults.

For a user whose name and UID match both `/etc/passwd` and the resolved NSS
identity, the macro uses the existing synthetic local namespace:
`S-1-5-21-0-0-0-<UID>`. A matching local root account therefore expands to
`S-1-5-21-0-0-0-0`, without a domain SID lookup. This is not an AD-issued SID
and must not be treated as proof of domain membership or authorization.

UID ranges are not used to distinguish local and domain accounts. A matching
name with a different NSS UID, or an unreadable local passwd database, retains
the discovered domain context instead of forcing a local SID. When a domain is
available, SID resolution still uses the existing
SSSD/winbind logic and reports failures; its `local-<username>` fallback is
not an AD SID. If no SID value can be added, the original macro is retained.
SID-bearing and ordinary macro maps are cached separately per user.

```python
from gpoa_lib.util.windows_vars import WindowsVarExpander, expand_windows_var

# On a host where root resolves to the matching local passwd entry:
sid = expand_windows_var('%LDAPUSERSID%', 'root')
assert sid == 'S-1-5-21-0-0-0-0'
WindowsVarExpander.clear_cache()
```

---

## Path Functions

`gpoa_lib.util.paths`

| Function | Returns | Description |
|----------|---------|-------------|
| `get_custom_policy_dir()` | `str` | `/etc/local-policy` |
| `local_policy_path(default_template_name='default')` | `Path` | Local policy template directory. |
| `cache_dir()` | `Path` | `/var/cache/gpupdate` |
| `file_cache_dir()` | `Path` | `/var/cache/gpupdate_file_cache` |
| `file_cache_path_home(username)` | `str` | `~user/.cache/gpupdate` |
| `local_policy_cache()` | `Path` | Cache directory for local policy. |
| `get_dconf_config_path(uid=None)` | `str` | dconf INI directory (`/etc/dconf/db/policy.d/` or `policy{uid}.d/`). |
| `get_dconf_config_file(uid=None)` | `str` | dconf INI file path. |
| `get_dconf_db_path(db_name)` | `str` | Path to INI directory for an arbitrary database (`/etc/dconf/db/{db_name}.d/`). |
| `get_dconf_db_file(db_name)` | `str` | Path to INI file for an arbitrary database (`/etc/dconf/db/{db_name}.d/{db_name}.ini`). |
| `gpupdate_plugins_path()` | `str` | Path to bundled frontend plugins. Unused by `plugin_manager`: external plugins use `/usr/lib/gpoa/plugins/` by default (or explicit `plugin_dirs`), while packaged Certificates/DM are imported separately from `gpoa_lib`. |
| `get_desktop_files_directory()` | `str` | `/usr/share/applications` |

### UNCPath

`gpoa_lib.util.paths.UNCPath`

Parses UNC (`\\server\share`) or URI (`smb://server/share`) paths.

| Method | Returns | Description |
|--------|---------|-------------|
| `get_uri()` | `str` | Convert to `smb://` URI. |
| `get_unc()` | `str` | Convert to `\\` UNC path. |
| `get_domain()` | `str` | Extract domain/server name. |
| `get_path()` | `str` | Extract path component. |
