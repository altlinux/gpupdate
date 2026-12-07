# GPOA - GPO Applier for Linux

GPOA retrieves and applies machine and user policies from Active Directory,
FreeIPA or local policy. The project includes the `gpupdate` command-line tools
and the standalone `gpoa-lib` Python library, developed by the ALT Linux team.

## Features

- Samba, FreeIPA and local policy backends.
- System, desktop and browser settings, including Control, systemd, GSettings,
  KDE, Polkit and Windows LAPS.
- Files, folders, INI settings, environment variables, scripts and network shares.
- Effective dconf profiles, policy-only inputs and original-setting restoration
  for supported Control, GSettings and browser policies.
- Configurable protection of sensitive files and directories.
- APT repository integration through the external Source plugin, with package
  actions blocked until prerequisites are ready.
- Machine certificate trust through the packaged Certificates plugin.
- Preferred Samba controllers, failover and qualified user names.
- Targeting filters and ALT branch filtering.
- Extensible plugins and a standalone Python API with structured results.

## Packages

| Package | Purpose |
| --- | --- |
| `gpupdate` | CLI tools, policy backends and GPT processing; requires `gpoa-lib`. |
| `gpoa-lib` | Shared appliers, storage and plugin framework; usable independently. |

## Installation

Install matching versions of `gpupdate` and `gpoa-lib` from ALT repositories.
Install only `gpoa-lib` for standalone SDK use. Current sources require Python
3.9 or later; RPM dependencies are defined in
[gpupdate.spec](https://github.com/altlinux/gpupdate/blob/master/gpupdate.spec).
Domain use requires a configured Samba or FreeIPA client: installing gpupdate
does not join a domain or configure the authentication provider.

To build RPMs, install the ALT gear/RPM tools and build dependencies, then run:

```bash
git clone https://github.com/altlinux/gpupdate.git
cd gpupdate
gear-rpm -ba
```

Gear archives the selected Git tree using
[.gear/rules](https://github.com/altlinux/gpupdate/blob/master/.gear/rules).
Ordinary builds exclude uncommitted changes. Use matching spec and SDK versions.
Certificates also needs the system `ca-trust` helper, not just pip dependencies.

## Usage

**These commands apply policies and can change system or user settings.**

```bash
# Apply machine policy as root
sudo gpoa

# Apply policy for the selected user as root
sudo gpoa username

# Request a forced refresh through the authorized gpupdate service
gpupdate --force
```

`gpoa --noupdate` still applies cached settings; it is **not a dry-run**.
Use `gpoa --help`, [gpoa(1)](doc/gpoa.1) and [gpupdate(1)](doc/gpupdate.1)
for options, authorization and exit-status behaviour.

## Configuration

- `/etc/gpupdate/gpupdate.ini` selects the backend, local-policy template,
  registry view and optional Samba controller preferences.
  See [gpupdate.ini(5)](doc/gpupdate.ini.5).
- `/etc/gpupdate/secure-paths.conf` adds trusted sensitive-path rules with fixed
  permission profiles and ownership. See
  [secure-paths.conf(5)](doc/secure-paths.conf.5) and the
  [secure-path guide](doc/secure-paths.md).

The shipped main configuration selects local policy:

```ini
[gpoa]
backend = local
local-policy = default
registry-view = profile
```

Use `backend = samba` for Active Directory or `backend = freeipa` for FreeIPA.
Editing a configuration file does not run policy application. Validate the
secure-path file without applying policy with `gpoa --check-secure-paths`;
this does not validate `gpupdate.ini` or resolve account names.
Read active INI files with a text pager, not `man /etc/gpupdate/...`.
Preview manual sources from this checkout with, for example,
`man -l ./doc/secure-paths.conf.5`.

### dconf Registry Views and Original Settings

`profile` is the default registry view; `policy` reads policy layers only.
`legacy` retains older inputs but is blocked while the target has private
original records or pending captures. Restoration covers supported handlers,
not the whole system. See [gpoa(1)](doc/gpoa.1),
[original-state semantics](doc/original-state.md) and
[registry-profile setup (RU)](doc/registry-profile_RU.md).

### Certificates and Plugins

Certificates uses the common plugin settings: `Plugins=1` without `PluginsList`
enables it; an explicit list must include `CertificatesApplier`.
Review CA assignments before upgrading an enabled installation.
See [CA configuration and migration](doc/certificates.md)
([RU](doc/certificates.ru.md)). Source is a separate plugin; its package and
templates must be installed separately.

## External API (gpoa-lib)

`gpoa-lib` can read and write policy data, run appliers and plugins, and observe
supported policies through separate read-only status checks. Application calls
can change the host; routing checks are not proof of compliance.

- API reference: [English](API_REFERENCE.md) / [Русский](API_REFERENCE_RU.md).
- [Usage examples](EXAMPLES.md).
- Plugin development: [English](PLUGIN_DEVELOPMENT_GUIDE.md) /
  [Русский](PLUGIN_DEVELOPMENT_GUIDE_RU.md).

## Operational behaviour

See the [operations guide](doc/operations.md) for SSH updates, logging, cached
execution, FreeIPA setup, authentication prerequisites and script results.

Further guides:

- [Samba controller selection (RU)](doc/domain-controller-selection_RU.md).
- [Qualified user names (RU)](doc/qualified-user-names_RU.md).
- [ALT branch filtering](doc/gpo-branch-filter.md)
  ([RU](doc/gpo-branch-filter_RU.md)).

## Contributing

Contact the [Samba@ALT Linux mailing list](https://lists.altlinux.org/mailman/listinfo/samba).
The list is primarily Russian; English and German messages are also welcome.
CLI and backend sources live in `gpoa/`; shared implementations are in
`gpoa_lib/`. Corresponding applier, storage and utility modules under `gpoa/`
are compatibility wrappers.

## License

Copyright (C) 2019-2026 BaseALT Ltd.
Licensed under the [GNU GPL version 3 or later](LICENSE.md), without warranty.
