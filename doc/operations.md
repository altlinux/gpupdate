# Operational behaviour

This guide contains operational details formerly included in the
[project overview](../README.md). Commands that apply policy or change Control
settings are administrative actions, not harmless diagnostics.
For CLI options see [gpoa(1)](gpoa.1) and [gpupdate(1)](gpupdate.1).

## SSH login policy updates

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

## Windows variable expansion

Supported `%NAME%` macros are case-insensitive. `%COMPUTERNAME%` omits the
machine account's terminal `$`. A user SID is resolved only when
`%LDAPUSERSID%` is explicitly requested with a username, not for ordinary path
macros. A matching local passwd/NSS account uses the synthetic local SID
`S-1-5-21-0-0-0-<UID>`; for local root this is `S-1-5-21-0-0-0-0`.
Domain accounts retain the existing SID lookup and error reporting.
See [Windows Variable Expansion](../API_REFERENCE.md#windows-variable-expansion)
for cache, fallback and identity-matching details.

## Diagnostics and log levels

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

## Samba domain controller selection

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

[Описание настройки на русском](domain-controller-selection_RU.md).

## Qualified user names

Samba policy retrieval keeps the original NSS username for UID/home lookup and
user execution. Names such as `DOMAIN\user` and `user@domain` are resolved to a
SID, then the account's `sAMAccountName` is read from AD on the appropriate
controller. The domain is not added twice, and a successful SID lookup fallback
does not imply a trusted-domain account. A missing or inconsistent identity is
an error, not a reason to use a same-named account in another domain.
See [подробности и проверку полных имён](qualified-user-names_RU.md).

## Execution and cached-policy results

For root, no `--user` means Machine-only unless `--target USER` was explicitly
requested: that request requires a valid `--user` and otherwise exits with code
1 without applying Machine policy. An ordinary user can request only their own
User target and the authorized Machine target.

The D-Bus client allows 600 seconds per target, including discovery and reply.
`ALL` attempts the available Machine/User targets sequentially even if the first
fails. A timeout does not resend the request or cancel the server's `gpoa`;
`--system` has no such client deadline. See [gpupdate(1)](gpupdate.1).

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

## FreeIPA setup and upgrades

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

## Authentication prerequisites

Installing these packages does not provision a missing SSSD AD provider or
choose a new domain authentication scheme. Policies using SSSD-specific
`control` facilities require a configured provider; an uninitialized provider
is a real application failure. In particular, selecting `system-auth=sss` on
a winbind-based client does not configure or start SSSD. Keep the intended
PAM/NSS scheme and provider configuration consistent before applying such a
policy; gpupdate reports failures rather than silently skipping them.

## Script execution results

`scripts_runner` reports each failed script and continues running subsequent
scripts. Use `--fail-on-error` to return exit status 1 if any script or runner
operation fails. Without this option the historical exit behaviour is retained.
The shipped systemd units retain that default: their successful oneshot startup
is needed for the matching shutdown/logoff `ExecStop` action to run.
