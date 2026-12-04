# GPOA Plugin Development Guide

## Introduction

GPOA (GPO Applier for Linux) supports a plugin system for extending group policy application functionality.
Plugins allow adding support for new policy types and system settings without modifying the core code.

## Plugin Architecture

### Base Classes

- **`plugin`** - Abstract base class with final methods `apply()` and `apply_user()`
- **`FrontendPlugin`** - Simplified class for plugins with logging support

### Plugin Manager

- **`plugin_manager`** - Loads and executes plugins from:
  - `/usr/lib/gpoa/plugins/` - system plugins

### Execution phases and Packages prerequisites

Existing plugins keep `execution_phase='after_appliers'`. An early plugin
declares literal module attribute `execution_phase='before_packages'`;
phase inspection never executes unrelated late modules. Early apply factories
must return a plugin whose application returns a complete `ApplierResult`.
Failure blocks Packages, not independent built-in handlers.

All enabled early plugins for the current context finish before Packages.
Activation still uses `Plugins` and the class-name list `PluginsList`; the phase
is declared in trusted code, not selected by policy. Missing or disabled plugins
are not mandatory dependencies, including with `--noplugins`. An early applied
result may explicitly set `metadata['packages_ready']=False` to block Packages.
Configuration-only plugins may instead report `configuration_ready`; neither
field exempts Packages from refreshing authenticated APT indexes before actions.

With no `PluginsList`, valid indirect and re-exported apply factories are executed
using their module-level declarations even when inspection cannot identify a
class name. An empty `PluginsList` disables all external early plugins. A nonempty
class-name allowlist requires statically identifiable factory classes: an opaque
factory fails the early phase without importing its module, rather than running a
possibly disabled plugin or silently allowing Packages. Use a directly bound
factory when deployment relies on `PluginsList`.

An early plugin can reject individual rows without blocking Packages:
return `status='partial'`, no `error`, no failed items, at least one skipped item
and literal `metadata['optional_policy_skips']=True`, with no `packages_ready`
field. This exception is for rejected input only, never execution or state
failures.
An applied, error-free result with no failed/skipped items may mark
`configuration_absent=True` together with `configuration_ready=False` (and no
`packages_ready`) for a completed withdrawal. It permits cleanup without blocking
Packages. Do not use it for pending or failed work.
For a user-facing reason, set `policy_diagnostic` to a bounded, sanitized message;
raw exception text, policy values and original settings may contain secrets.

Machine-only plugins are neither applied nor automatically checked in a User
pass. User Packages uses existing system CA trust and repository configuration,
without a Machine-plugin readiness receipt. A separate `create_status_checker`
remains available for explicit read-only SDK observations; the ordinary early
phase does not call it. Configuration compliance alone does not prove index or
package readiness.

### Naming Convention

Use the `gpoa-plugin-<name>` format for the RPM package and repository name.
Name the main Python file `<name>_applier.py`. For names containing multiple
words, use hyphens in the package name and underscores in the Python file name:

```
RPM package/repository: gpoa-plugin-device-control
Main Python file:       device_control_applier.py
```

For example, the `gpoa-plugin-udev` package installs `udev_applier.py`.

### Explicit API execution

`ApplierPluginRunner` is an additional administrative API; it does not change
normal GPO plugin discovery or its enablement switches. It combines packaged
appliers with installed Python plugins, without registration in each caller.
The SDK reads static branches and factory bindings without importing plugins.
Existing literal `__registry_path` / `_registry_branch` declarations work; new
plugins can declare branches directly on their class:

```python
from gpoa_lib import ApplierResult, FrontendPlugin

class ExamplePlugin(FrontendPlugin):
    registry_branches = ('Software/BaseALT/Policies/Example',)

    def run(self):
        return ApplierResult.not_implemented(self.plugin_name)

def create_machine_applier(data, username=None, fs_file_cache=None):
    return ExamplePlugin(data, username, fs_file_cache)
```

```python
from gpoa_lib import ApplierPluginRunner

runner = ApplierPluginRunner(db_name='local')
result = runner.run(keys=['Software/BaseALT/Policies/Example/Setting'])
```

`branch` writers require all configured input values in their branches. Declare
`selection_mode="exact"` only for genuinely safe selected-key application;
dependencies must be explicitly selected, never silently added. A separate
`PluginRegistration` catalog remains available for isolated trusted consumers.
Optional `selection_mode`, `required_keys`, `activation_contract`, `contexts`
and `requires_file_cache` are static class/module attributes. This skeleton
does not implement application and therefore does not claim success.
`list_handlers(detailed=True)` exposes branches, entities and factories;
`discovery_errors()` explains excluded dynamic or invalid declarations.

Provide `create_machine_applier` and/or `create_user_applier` returning a
`FrontendPlugin` (or the original `plugin` base), or a common `create_plugin`. Three-argument factories keep
working. An optional fourth `registry_path` argument enables full-branch
overrides; use that path instead of ignoring it. A missing user factory or
`None` result must not be worked around with a machine-context fallback.

Declare all required branches and contexts; the instance receives only the
caller's selected values, not the whole database. File cache creation is opt-in.
Return an honest `ApplierResult`: the explicit API accepts only `applied` without
errors or failed/skipped items as success. Other structured outcomes remain
available in `Result.data`; bool/None do not confirm application. See
`API_REFERENCE.md` for source selection, preflight and trust boundaries.

For plugins with an automatic activation gate, declare class attribute
`activation_contract='context'` and accept keyword `execution_context` in the
factory **and** constructor. Forward it before computing enablement:

```python
from gpoa_lib import FrontendPlugin, StorageAdapter, ApplierResult
from gpoa_lib.frontend.applier_frontend import check_enabled

class AdaptedPlugin(FrontendPlugin):
    registry_branches = ('Software/BaseALT/Policies/Example',)
    activation_contract = 'context'

    def __init__(self, data, username=None, fs_file_cache=None, registry_path=None,
                 *, execution_context=None):
        super().__init__(data, username, fs_file_cache, registry_path,
                         execution_context=execution_context)
        self.enabled = check_enabled(StorageAdapter.from_dict(data), 'ExampleApplier', True,
                                     execution_context=self.execution_context)

    def run(self):
        if not self.enabled:
            return ApplierResult.skipped('example')
        # Replace with validated application; do not claim success for a stub.
        return ApplierResult.not_implemented('example')

def create_machine_applier(data, username=None, fs_file_cache=None, registry_path=None,
                           *, execution_context=None):
    return AdaptedPlugin(data, username, fs_file_cache, registry_path,
                         execution_context=execution_context)
```

The skeleton does not implement the operation and honestly reports that fact.
Without a supplied context the base defaults to policy mode, so
normal GPO factories keep their existing gates. Do not flip private enablement
fields after construction, invent registry flags, or interpret `force` as
activation. `activation_contract='independent'` remains the default for plugins
that already work without domain enablement. It is a declaration
by trusted registration code, not proof that arbitrary plugin code is independent.
Explicit activation grants no privileges and does not replace value validation,
dependencies, context support or external authorization.

### Optional read-only compliance

Compliance is separate from application: `check()` validates application
availability, not OS state. Existing run-only plugins remain valid and default
to `not_implemented`. Override public `status()` to return `PluginStatusResult`,
not `ApplierResult` or bool. The SDK validates reports and handles exceptions
when called through `ApplierPluginRunner.status()`.
Use fresh observations, never `enabled`, `force` or previous apply history as
evidence. Account for every selected key with `aggregate_status`; `partial`
means a fully checked mixture, not missing coverage.

Opt in by defining or explicitly re-exporting `create_status_checker` in the
Python entrypoint that declares the branches. A public `status()` method alone
does not authorize use of an application constructor for observation.
The separate factory protocol is
`create_status_checker(data, *, username=None, registry_path=None, execution_context=None)`.
Return `plugin`/`FrontendPlugin`, forward the exact context to the base constructor
and attach no file cache. Imports, factory, constructor and method must all be
read-only, without storage compilation, managed writes or bus/service startup.
Do not reuse a stateful application factory merely because its handler is not called.
The SDK calls no legacy factory when the capability is absent.

Use `ApplierPluginRunner.status()` for identity-before-import, fresh execution,
whole-call limits and coverage validation; calling an existing object's method
does not provide that lifecycle. Facts must be bounded, JSON-only and chosen
without secrets. Trusted code and process isolation are **not an OS sandbox**.
See [API_REFERENCE.md](API_REFERENCE.md#read-only-compliance-status) and the
[reference consumer](EXAMPLES.md#read-only-compliance-with-the-reference-checker).
The reference checks file metadata only; production measures need their own
explicit observation contract and checker, not an implicit claim of support.

## Creating a Simple Plugin

### Example: Basic Plugin with Logging

```python
#!/usr/bin/env python3
#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2025 BaseALT Ltd.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

from gpoa_lib import ApplierResult, FrontendPlugin


def N_(message):
    """Mark a message for extraction without translating it yet."""
    return message


class ExampleApplier(FrontendPlugin):
    """
    Example simple plugin with logging and registry access.
    """

    registry_branches = ('Software/BaseALT/Policies/Example',)

    # Domain for translations
    domain = 'example_applier'

    def __init__(self, dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
        """
        Initialize the plugin.

        Args:
            dict_dconf_db (dict): Dictionary with registry data
            username (str): Username
            fs_file_cache: File system cache
            registry_path (str): Override registry path for data lookup
        """
        super().__init__(dict_dconf_db, username, fs_file_cache, registry_path)

        # Initialize logging system
        self._init_plugin_log(
            message_dict={
                'i': {  # Informational messages
                    1: N_("Example Applier initialized"),
                    2: N_("Configuration loaded")
                },
                'w': {  # Warnings
                    10: N_("No configuration found in registry")
                },
                'e': {  # Errors
                    20: N_("Failed to apply configuration")
                }
            },
            domain="example_applier"
        )

    def run(self, **kwargs):
        """
        Main plugin execution method.

        Returns:
            ApplierResult: skipped, not_implemented, or failed in this skeleton
        """
        try:
            self.log("I1")  # Plugin initialized

            # Get data from registry
            self.config = self.get_dict_registry(
                self._registry_path or self.registry_branches[0])

            if not self.config:
                self.log("W10")  # No configuration found in registry
                return ApplierResult.skipped(self.plugin_name, 'No configuration found')

            self.log("I2")  # Configuration loaded, not yet applied

            # Implement and verify the operation before returning applied.
            return ApplierResult.not_implemented(self.plugin_name)

        except Exception as e:
            self.log("E20", {"error": str(e)})
            return ApplierResult.failed(self.plugin_name, str(e))


def create_machine_applier(dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
    """
    Factory function for creating plugin instance for machine context.

    Args:
        dict_dconf_db (dict): Dictionary with registry data
        username (str): Username
        fs_file_cache: File system cache
        registry_path (str): Override registry path

    Returns:
        ExampleApplier: Plugin instance
    """
    return ExampleApplier(dict_dconf_db, username, fs_file_cache, registry_path)


def create_user_applier(dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
    """
    Factory function for creating plugin instance for user context.

    Args:
        dict_dconf_db (dict): Dictionary with registry data
        username (str): Username
        fs_file_cache: File system cache
        registry_path (str): Override registry path

    Returns:
        ExampleApplier: Plugin instance
    """
    return ExampleApplier(dict_dconf_db, username, fs_file_cache, registry_path)
```

This is a logging/registry-access skeleton, not an implemented policy writer.
It intentionally returns `not_implemented` when input is present. Replace that
branch with validated application and a truthful structured result.

## Key Plugin Elements

### 1. Log Registration

Plugins use a logging system with message codes. `N_()` is the module-local
identity marker defined above: it preserves the original message ID for later
translation by the logger and lets `xgettext --keyword=N_` extract it.

```python
self._init_plugin_log(
    message_dict={
        'i': {  # Informational messages
            1: N_("Example Applier initialized"),
            2: N_("Configuration loaded")
        },
        'w': {  # Warnings
            10: N_("No configuration found in registry")
        },
        'e': {  # Errors
            20: N_("Failed to apply configuration")
        }
    },
    domain="example_applier"
)
```

### 2. Registry Access

Access registry data through `get_dict_registry()` method:

```python
self.config = self.get_dict_registry('Software/BaseALT/Policies/Example')
```

### 3. Logging in run Method

Using registered message codes:

```python
self.log("I1")  # Simple message
self.log("E20", {"error": str(e)})  # Message with data
```

### 4. Factory Functions

Plugins must provide factory functions:

- `create_machine_applier()` - for machine context
- `create_user_applier()` - for user context

## Translation System

### Localization Support

GPOA supports automatic localization of plugin messages. The system uses standard GNU gettext.

### Translation File Structure

Choose one of the following installation layouts. They are alternatives; a
plugin does not need both catalogs.

For a manually installed plugin, place the shared translation directory next
to the plugin file:

```
/usr/lib/gpoa/plugins/
├── my_plugin_applier.py
└── locale/
    ├── ru/
    │   └── LC_MESSAGES/
    │       └── my_plugin.mo
    └── en/
        └── LC_MESSAGES/
            └── my_plugin.mo
```

The plugin manager discovers only Python files directly under
`/usr/lib/gpoa/plugins/`; it does not discover plugins in nested directories.
Therefore, do not use `/usr/lib/gpoa/plugins/my_plugin/locale/` or place the
Python plugin in `/usr/lib/gpoa/plugins/my_plugin/`.

An RPM package should install the plugin directly in
`/usr/lib/gpoa/plugins/` and its translations in the standard system gettext
directory instead:

```
/usr/share/locale/
├── ru/LC_MESSAGES/my_plugin.mo
└── en/LC_MESSAGES/my_plugin.mo
```

The `.mo` file name must match the translation domain. Source `.po` files do
not need to be installed.

### Setting Up Translations in Plugin

1. **Define translation domain**:
```python
class MyPlugin(FrontendPlugin):
    domain = 'my_plugin'  # Domain for translation files
```

2. **Initialize logger with translation support**:
```python
def N_(message):
    """Mark a message for extraction; the logger translates it at runtime."""
    return message


self._init_plugin_log(
    message_dict={
        'i': {
            1: N_("Plugin initialized"),
            2: N_("Configuration loaded")
        },
        'e': {
            10: N_("Configuration error")
        }
    },
    domain="my_plugin"  # Domain for translation file lookup
)
```

3. **Usage in code**:
```python
# Messages are automatically translated when logged
self.log("I1")  # Will be displayed in system language
```

### Creating Translation Files

Keep the `N_()` definition and marked templates in the plugin module. Plain
dictionary literals are not extracted by default, and the logger's later
`gettext(template)` call cannot expose those message IDs to `xgettext`.
Do not translate templates inside `N_()`; the logger selects the translation
when a message is emitted.

1. **Extract strings for translation**:
```bash
# Extract marked templates without importing or running the plugin
xgettext --language=Python --from-code=UTF-8 --keyword=N_ \
    -d my_plugin -o my_plugin.po my_plugin_applier.py
```

2. **Fill in `msgstr` values in the generated catalog** (fragment for Russian):
```po
# my_plugin.po
msgid "Plugin initialized"
msgstr "Плагин инициализирован"

msgid "Configuration loaded"
msgstr "Конфигурация прочитана"

msgid "Configuration error"
msgstr "Ошибка конфигурации"
```

3. **Compile translations**:
```bash
# Compile .po to .mo
msgfmt my_plugin.po -o my_plugin.mo

# Choose this layout for an RPM package:
mkdir -p /usr/share/locale/ru/LC_MESSAGES/
cp my_plugin.mo /usr/share/locale/ru/LC_MESSAGES/my_plugin.mo

# Or choose this layout for a manually installed plugin:
mkdir -p /usr/lib/gpoa/plugins/locale/ru/LC_MESSAGES/
cp my_plugin.mo /usr/lib/gpoa/plugins/locale/ru/LC_MESSAGES/my_plugin.mo
```

### Best Practices for Translations

1. **Use complete sentences** - don't split strings into parts
2. **Avoid string concatenation** - this complicates translation
3. **Provide context** - add comments for translators
4. **Test translations** - verify display in different languages
5. **Update translations** - update .po files when messages change

### Example Plugin Structure with Translations

```
/usr/lib/gpoa/plugins/
├── my_plugin_applier.py   # Main plugin code
└── locale/
    ├── ru/
    │   └── LC_MESSAGES/
    │       └── my_plugin.mo
    └── en/
        └── LC_MESSAGES/
            └── my_plugin.mo
```

## Plugin API

### Core Methods

- **`__init__(dict_dconf_db=None, username=None, fs_file_cache=None, registry_path=None, *, execution_context=None)`** - base initialization; subclasses may require input data
- **`run()`** - main execution method (abstract)
- **`apply()`** - execute with current privileges (final)
- **`apply_user(username)`** - execute with user privileges (final)
- **`status()`** - optional, overridable read-only check; returns
  `not_implemented` by default. Report validation belongs to
  `ApplierPluginRunner.status()`, not a direct call on the plugin object.
- **`get_dict_registry(prefix='')`** - get registry data
- **`_init_plugin_log(message_dict=None, locale_dir=None, domain=None)`** - initialize logger
- **`log(message_code, data=None)`** - logging with message codes

The `registry_path` parameter allows overriding the default registry path when
using the plugin directly (not through `plugin_manager`):

```python
from gpoa_lib import StorageAdapter
from my_plugin_applier import MyPlugin

storage = StorageAdapter.from_dict({'Custom/Path': {'key': 'value'}})
plugin = MyPlugin(storage.get_dict(), registry_path='Custom/Path')
plugin.apply()
```

### Logging System

Message codes:
- **I** - Informational messages
- **W** - Warnings
- **E** - Errors
- **D** - Debug messages
- **F** - Fatal errors

### Data Access

- **`dict_dconf_db`** - dictionary with registry data
- **`username`** - username (for user context)
- **`file_cache`** - file system cache for file operations (constructor argument: `fs_file_cache`)

## Execution Contexts

### Machine Context

- Normal GPO execution uses root; standalone execution retains the caller's privileges
- Applies system-wide settings
- Uses factory function `create_machine_applier()`

### User Context

- Executed with specified user privileges
- Applies user-specific settings
- Uses factory function `create_user_applier()`

## Returning Execution Status

Return an `ApplierResult` from `run()` for per-item status tracking and for
standalone execution. The following fragment shows result construction; replace
the application comment with the actual validated operation:

```python
from gpoa_lib import ApplierResult, FrontendPlugin, ItemStatus

class MyPlugin(FrontendPlugin):
    def run(self, **kwargs):
        items = []
        try:
            # Perform and verify the plugin-specific operation here.
            items.append(ItemStatus(key='ssh', action='set', result='success'))
        except Exception as exc:
            items.append(ItemStatus(key='ssh', action='set', result='failed', detail=str(exc)))
        status = 'failed' if any(item.result == 'failed' for item in items) else 'applied'
        return ApplierResult('my_plugin', status, items)
```

Direct `apply()`/`apply_user()` calls retain legacy `bool`/`None` results for
compatibility, but those values are not structured application reports.
`plugin_manager.results` collects `ApplierResult` objects, including detected
user-worker failures. `ApplierPluginRunner.run()` requires `ApplierResult` and
accepts only complete, error-free `applied` results with successful items.
For multi-item operations, distinguish `partial` from total failure and retain
the detail of every failed or skipped item; do not label incomplete work as applied.

## Best Practices

1. **Security**: Always validate input data
2. **Idempotence**: Repeated execution should produce the same result
3. **Logging**: Use message codes for all operations
4. **Error Handling**: Plugin should not crash on errors
5. **Transactional**: Changes should be atomic
6. **Translations**: Support message localization
