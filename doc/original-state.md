# Managed resources and private original state

[Русская документация](original-state_RU.md).

## Three separate responsibilities

1. The current accepted GPO snapshot determines **which resources are managed**.
2. The selected dconf profile determines their **effective values**, with native
   priorities, repetitions and locks. A profile-only key does not acquire GPO
   ownership just because it exists in a distribution or administrator layer.
3. Private `state` stores the **original OS state for this management period**.
   It is neither a policy source nor an active dconf fallback.

This lifecycle is explicitly coordinated by CLI `profile` (the default) and
`policy` invocations. `policy` obtains values from policy/policyUID layers only,
but uses the same private restoration lifecycle. Explicit `legacy` does not
capture originals. Standalone SDK execution and status do not implicitly enable
capture or GPO scoping; the SDK's explicitly selected inputs remain unchanged.
Outstanding private records or pending captures must be handled in a modern
mode before switching the CLI back to `legacy`.

For current resources `C` and recorded resources `S`:

| Set | Action |
| --- | --- |
| `C` | Apply the effective current assignment |
| `C − S` | Observe and durably save the original **before any handler writes** |
| `S − C` | Explicitly restore the recorded original |

An assignment value change does not replace its original. A successful restoration
removes the record; later manual changes are not overwritten on subsequent passes.
Reassignment starts a new period and captures a new original. Failed, skipped or
unconfirmed restorations retain state for retry, even if `Previous` has already
disappeared. An acknowledgement includes the capture identity so that an older
pass cannot delete a newer period's original.

## Accepted snapshots, cache and failure

Strict retrieval must finish before policy publication or application. An
unreadable assigned GPO, partial domain response, corrupt cache, failed compiler
or invalid branch stamp is an error, not evidence of policy withdrawal. Samba
strict retrieval stages fresh downloads, checks `GPT.INI` against the GPO list
and validates same-version caches against their recorded file inventory/content.

The publisher saves `GPUpdate/ManagedAssignments` alongside policy, containing
version, assignment paths, source and completeness. Cache-only `--noupdate`
requires this manifest; caches without it need a refresh. Arbitrary fragments in
`policy.d`, `local`, `distr`, `default` or a user database cannot introduce targets
absent from the accepted assignment list. Client-generated metadata is not passed
to plugins as registry assignments.
Machine dependencies of a scoped User view require their own valid Machine
manifest. A missing Machine binary is not a completed empty publication and
cannot authorize dependent cleanup. A legacy publication invalidates the manifest,
including an older manifest retained by append: strict compilation of a branch stamp does not
retroactively make legacy retrieval complete.

Membership, authority and history come from one trusted policy publication.
Fresh compilation returns the exact binary receipt; cached hydration and scoped
inputs decode the same bytes, including native types in unrelated fragments.
Cached GPP hydration retains published `Previous` withdrawal work after an
interrupted fresh pass; it substitutes current history only when none was published.
Current successful `applyOnce` receipts still prevent completed actions from
running again. Merged Machine shortcuts use the frozen complete Machine input,
not a live reread; invalid dependencies are errors rather than withdrawals.
Cleanup of an old shortcut identity does not delete a currently assigned destination.
Replacement before or during profile capture is an error. Machine dependencies
are captured once for a User pass; Packages rechecks publication identity before
dispatch and rejects stale prerequisite observations. This is not a transaction with external
writers or the package helper.

Explicit `--nodomain` with a domain backend establishes only local-policy absence,
not domain-policy withdrawal. Its partial authority is preserved in the cache.
A complete normal snapshot (including a configured `local` backend) can establish
absence for the full target. A resource used by a full domain pass cannot later be
released merely by a local-only snapshot. Machine and each validated UID have
separate state and policy-update locks.

Full accepted domain membership promotes an existing local capture to domain
ownership even when its handler is disabled, without rereading the OS or changing
the original/capture ID. Before a partial local refresh replaces the cache, the
CLI finishes any such transition recorded in the last complete domain manifest.
With local captures outstanding, an unreadable or invalid prior manifest requires
a complete refresh; foreign cache fragments cannot establish domain ownership.
A read-only cached User pass must wait for administrative promotion rather than
apply a domain assignment with a still-local ownership record.

`Previous` is retained for existing GPP/CIFS consumers; it is not a prerequisite
for the new planner and is never an original-state source. New pending-capture
diagnostics distinguish disabled/unavailable inputs from completed observations.
The old unpublished default/dirty design is replaced, with no format migration.
No existing distribution `default` database, INI fragment or lock is rewritten
to store originals, and no `default<UID>` layer is automatically injected.

Capture/preparation failure blocks construction of the affected handler, not
independent handlers or independent late plugins. The invocation reports failure
with a bounded diagnostic, excluding original values and arbitrary backend text.
A zero failed-item count on a blocked handler is not a successful capture.
Failure to restore or acknowledge a resource is also an invocation failure.

## Private storage and confirmation

```
/var/lib/gpupdate/original-state/machine/state.gvdb
/var/lib/gpupdate/original-state/users/<UID>/state.gvdb
```

Each database has a version/checksum and typed GVariant literals, logical resource
identities, aliases, known absence and capture IDs. False, zero, empty strings,
empty containers and boxed types are values, not absence. No saved value enters
the dconf profile. Machine files are root-private. Per-UID files are root-owned
with a read-only POSIX ACL for that UID; other UIDs have no access. First capture,
state acknowledgement and restoration of CLI private state require an
administrator. A user can apply a cached assignment whose original is already
recorded, but cannot modify the baseline. Missing ACL support fails closed.
Service parents provide search access independently of the process umask. Writes
also repair missing search bits on known service parents left by earlier
initialization, without relaxing the private Machine/UID leaves or changing
arbitrary existing ancestors.

Initialization and updates use private staging, compiler checks, fsync and atomic
replacement under a bounded per-context file lock. Reading does not create state.
A corrupt or missing database in an initialized scope is not treated as empty.
Privileged CLI passes additionally serialize retrieval, policy publications,
capture, appliers and late plugins, with a five-second wait per target. A D-Bus
client timeout does not cancel the server or release its lock.

Handlers return confirmation for actual restored resources, not merely a child
exit status. User GSettings reads back the own user values/resets in a separate
fresh process for both current writes and restorations, and returns the resource
results to the privileged parent together with existing GPP markers.
Control reads the symbolic state back after restoration; exit zero alone is not
confirmation that the original was restored.
Plugins receive the detached current-GPO snapshot, never the restore projection.

There is **no transaction spanning the OS and state** and no exactly-once claim.
If an OS restore succeeds but acknowledgement fails or execution stops, the next
pass may repeat the restore. Keep the state for retries; deleting it loses the
original. Unknown pre-installation history cannot be reconstructed.

## Coverage and shared outputs

| Handler/context | Resource and original |
| --- | --- |
| Control, Machine | Validated symbolic facility state, including literal numeric names |
| GSettings, Machine | One schema/key: presence/value in the managed override and its own lock state |
| GSettings, User | Own user value or known absence, not an effective Machine default |
| Firefox / Thunderbird, Machine | One top-level policy object with exact JSON types |
| Chromium / Yandex Browser, Machine | One top-level policy object; managed and recommended are distinct |
| KDE, Machine | Separate entry-value, per-entry lock and shared group-presence resources |

One handler executes both its current assignments and its explicit restores.
Browser JSON updates retain unrelated objects and later edits to them. Machine
GSettings retains unrelated override keys, independent override files and locks.
Browser JSON and GSettings restoration preserves configuration semantics, not
JSON/INI formatting or the absence of an empty aggregate file. Invalid or
unsupported shared data fails closed rather than being silently discarded.
Machine override publication guards the same bytes used for the merge: a
concurrent administrator edit rejects publication rather than losing that edit.
Restoring an already absent key/section is a no-op, so acknowledgement retries
also work after the last managed override section has disappeared.

Browser resource names preserve the exact emitted JSON key and distinguish the
managed/recommended files. A spelling change restores the old key and captures
the new one before publication. An administrator upgrades older folded identities
using the recorded path, without rereading originals or replacing capture IDs;
conflicting identities fail closed. Profile-only case variants do not become new
browser targets or capture requests. User GSettings schema checks, original reads,
application and confirmation use fresh processes with the target account's default
backend/profile, not administrator environment overrides or inherited Gio caches.
The writer uses the User phase's session bus, after privilege dropping; read-only
inspection does not start a bus. Worker failure retains originals for retry.
Current direct and Windows-alias writes are limited to keys prepared during
capture. Installing a previously missing schema in the Packages phase does not
authorize a write until a later pass captures its original. Native worker
diagnostics invalidate confirmation, including a reset to known absence.

CLI Control capture defers a failed query only when the facility registration is
absent from `/etc/control.d/facilities`. It creates no fictitious original or
absence record, leaves new inputs pending and lets installed facilities proceed.
Installing a facility after preparation cannot bypass its first capture; a later
pass must preserve its original before applying it. Standalone SDK execution
still reports a missing facility as an application failure. A non-executable or
unreadable registration, query failure or timeout remains a capture error and
blocks Control. Query diagnostics identify the validated facility and operation
without publishing original values or backend output. A withdrawn resource whose
facility disappeared keeps its original and reports incomplete restoration until
the facility is available again; independent Control tasks may still proceed.
Dangling registration symlinks are query errors, not proof of uninstallation.
Available and deferred observations share one capture transaction; a hard error
publishes no partial batch. Failed Control/browser application items fail the
modern CLI after independent handlers, even when no restoration was planned.

Uninstalled GSettings schemas/keys are skipped without empty publication or
processing their locks. A pending restoration whose original schema/key is no
longer installed stays recorded and reports failure. Windows/direct GSettings
aliases (when mapping is enabled) and Control aliases share resource identity.
Native dconf projections preserve layer priority and translated locks; direct
GSettings keys win a same-layer Windows alias, equal Control aliases coalesce,
and contradictory Control aliases in the winning layer fail before observation.
Snapshots use frozen layer bytes; concurrent registry changes are errors.

For privileged User inputs, neither ordinary values nor cross-alias selection
may gain authority from user overrides. A mandatory ALT profile that prevents an
isolated view fails instead of silently selecting another source. Root-owned
regular UID profiles directly under ALT's sticky `/run/dconf/user` are supported;
untrusted writable paths and user-owned substitutions are rejected.

No new automatic restore is added for Systemd, NTP, Polkit, CIFS, User KDE, LAPS,
firewall, packages, scripts, GPP actions, arbitrary plugins or direct non-Software
dconf assignments. Except for the fixed-name Polkit cleanup below, empty unrelated
handlers are not constructed just to clean their outputs. Existing Source and
Certificates journals remain independent.
This is not universal reversible policy application.

Polkit's generated-rule cleanup is not an original-settings restore. A complete
CLI pass constructs the enabled Machine/User handler even for empty Polkit input,
so its existing cleanup removes the exact reserved GPO template filenames without
requiring `Previous` or a journal. This includes files from older gpupdate versions
and manual edits made under those reserved names. Other rule files and other
users' outputs are not enumerated for deletion. Modern partial local-only passes,
including cached replay, skip Polkit entirely: a local fragment cannot safely
replace or withdraw a shared domain rule file. A configured `local` backend's
complete refresh still applies and cleans its rules, including with `--nodomain`.
User rule publication and cleanup run in the administrative phase, not in an
unprivileged cached User invocation. Empty cleanup does not require a Machine
assignment manifest. Active User rules require valid complete Machine inputs for
precedence checks; a partial Machine cache must be refreshed first. Disabled
User Polkit does not read those dependencies, and a disabled Machine handler's
input does not suppress enabled User actions. Qualified NSS names are encoded as
JavaScript strings in User rules. Machine Windows input suppresses User input only
when Machine Windows mapping is enabled. A failed render or staged write is
reported as failure without truncating the working rule; separate rule files are
not a multi-file transaction.

SDK runners use separate `49-z-gpupdate-api-<template>.rules` names, after the
ordinary GPO filenames in Polkit's filename order. Policy cleanup never targets
these API names and API cleanup never targets the GPO names. SDK input source and
activation do not select the output namespace. Old API files written under GPO
names cannot be identified automatically: reapply through the updated SDK before
the first complete GPO cleanup. Retired Polkit journal entries are ignored, not
deleted; the shared private state may still be needed by Source or Certificates.

### Machine KDE

The Machine KDE handler edits assigned entries in `/etc/xdg/<file>`. It does not
delete the standard KDE configuration files or rebuild them from the current
GPO alone. Unrelated keys, localized entries, nested groups, comments and empty
groups remain in place. In particular, an empty `[KDE Action Restrictions]`
group is meaningful and must not disappear during another setting's update.

Inputs retain their existing registry layout:

```text
Software/BaseALT/Policies/KDE/<file>/<group>/<key>
Software/BaseALT/Policies/KDELocks/<file>.<group>.<key>
```

Nested groups use `)(` between components; for example,
`Greeter)(Wallpaper)(org.kde.image)(General`. KConfig file/group/key spelling is
case-sensitive. Filenames must be simple basenames, not paths. Ambiguous dotted
lock targets, unsupported syntax and untrusted files fail without truncating
the configuration. A lock-only assignment requires one identifiable existing
entry; it does not invent a value for a missing key.
Repeated entries with conflicting lock markers are rejected rather than
silently removing an existing lock during a value-only update.

`KdeApplier` remains experimental. Its existing switch is
`Software/BaseALT/Policies/GPUpdate/KdeApplier`; when unset, the existing
`GlobalExperimental` gate applies. This change does not enable KDE handling.

The private store tracks values, per-entry locks and group presence separately:

- a lock-only policy changes/restores its own `[$i]` marker, not the value;
- existing file/group immutability is not removed to unlock an entry;
- removing a value restores its original entry or removes the newly assigned key;
- a newly created group is removed only after its last managed entry is released,
  and only if no unrelated content now requires the group;
- originally present empty groups are retained.

Restoration is confirmed per resource only after its file has been published
successfully. Successful files can be acknowledged independently; originals for
files that failed remain pending.

Each changed file is prepared privately and atomically replaced, preserving its
owner, group, permissions and extended attributes. A concurrent content or
metadata change detected by the final revalidation rejects publication. The lock
serializes gpupdate writers; it is not a lock respected by all other editors.
Unchanged files are not rewritten. Symlinks, shared inodes, writable/untrusted
inputs and oversized files are rejected. Separate files are not an atomic
multi-file transaction.

Non-destructive editing also applies to standalone SDK and `legacy` Machine
calls; it does not extend private-state capture/restoration to them or to User KDE.

#### Existing installations

This fix cannot reconstruct configuration that an older gpupdate already deleted
or overwritten. The first capture observes the actual current file, not a proven
pre-upgrade or factory original. Neither `Previous` nor the desired GPO value is
used to manufacture an original.

Before relying on restoration for an affected installation, establish a known
baseline: identify the owning RPM and version, compare its configuration with
the current file and approved backups, and recover the affected entries/files
as a separate administrator-approved operation. Preserve local changes and
current policy intent. Do not reinstall packages, replace all XDG files or
delete the private state automatically.

#### Verification

Local tests exercise the real Machine handler and the dconf/private-state
lifecycle in isolated filesystems. They cover empty input, preservation,
reapplication, changed/withdrawn assignments, group ownership, locks, partial
snapshots and failed-publication retries. The optional KConfig reader test uses
only a temporary file and private HOME/XDG directories; missing native tools
produce an explicit skip, not native compatibility evidence.

Release acceptance also needs a disposable ALT Workstation K client with the
intended package versions. Compare clean-system behavior with empty, assigned,
changed and withdrawn KDE GPOs. Check file contents/metadata and native KConfig
reads. For authorization-dependent notification behavior, compare the actual
`KAuthorized` decision in the same locale and use a fresh user profile: absence
of a popup alone may merely reflect the yearly suppression flag. Do not change
the development host's configuration or clock to run this check.

## Source release gate

Early plugins are statically assigned to `before_packages` or `after_appliers`.
Enabled plugins for the current context finish before Packages; their failures
or explicit not-ready results block Packages, not independent handlers. Missing
or disabled plugins do not add mandatory dependencies. A plugin can explicitly
reject input rows without blocking Packages only when no operation failed.
A stale Packages snapshot does not cancel the independent User worker.

Source remains a mandatory release acceptance item. Core/plugin tests do not
replace a real editor → GPO → HTTPS APT → Packages round trip on each intended
ALT branch with compatible installed apt_source/APT, plugin packages and trusted
signed test repositories. The working tree is not release-ready without it.

Machine-only plugins are neither applied nor automatically checked in a User
pass. User Packages uses existing system CA trust and repository configuration,
without checking that Machine Source or Certificates matches current policy.
An administrator can still explicitly call the Source SDK checker to inspect
current readback and completed persisted configuration markers for the exact
source list, not networks or indexes. Packages sends the selected
Install/Remove plan to the helper; legacy captures trusted policy/policyUID.
The helper does not reopen policy and refreshes APT indexes before actions.
Nonzero exit, stderr or timeout blocks actions; asynchronous launch is not
completion. Zero exit alone does not prove a warm ALT APT cache was revalidated
against the current vendor key. That remains a separate release check.
