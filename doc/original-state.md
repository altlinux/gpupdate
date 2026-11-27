# Original settings and the dirty registry

[Русская документация](original-state_RU.md).

## Contract

This is CLI application behavior, not an implicit SDK or status side effect.
`profile` is the CLI default; explicit `policy` reads only policy layers and
explicit `legacy` retains the old path without new capture.

For Machine, clean observations live in `default.d/gpupdate.ini`; each User has
`default<UID>.d/gpupdate.ini`. A key found in existing default fragments is never
replaced. Known previous management lives in `dirty_gpoa.d/gpupdate.ini` or the
corresponding UID database. No dirty database is added to a profile or used as
a restoration fallback. Removing a policy never promotes or forgets dirty data.

The presence test covers both databases and every GVariant type, including
false, zero, empty strings/arrays and structured values. Each resource also has
write-once metadata in the non-policy `gpoa-original-state` section of dirty.
Known absence is recorded there, never as a fabricated Software policy value.

REG_MULTI_SZ policy arrays retain order and replace the complete value under
GPO precedence; they are not merged like legacy ADMX lists. Existing Mozilla
multiline-JSON fields keep their text representation for the browser readers.

The old policy and its available Previous keys are frozen before replacement.
Old keys without clean originals are quarantined even when absent from the new
policy. Previous values are evidence of management, **not OS originals**. Two
different policy aliases of the same supported resource share capture identity.

## Publication and failure

Privileged CLI invocations hold a separate Machine/UID policy-update lock across
retrieval, capture, both policy publications, appliers and late plugins. A second
pass for the same target fails after a five-second lock wait; different targets
use separate locks. A client timeout does not cancel the server or release its
lock. This serialization is not an OS rollback transaction.

A bounded per-context lock covers both databases. Sources and locks are copied
to a private staging tree outside active `*.d` directories, compiled and checked.
Only gpupdate's own INI is edited; foreign fragments/locks remain untouched.
INI publication precedes binary publication; supported handler writes start only afterwards.
After an interrupted publication, existing INI observations are compiled again,
not recaptured from an already changed OS. There is no multi-file/OS transaction.
Writers outside gpupdate do not share its lock; detected source changes abort.

A pre-existing binary without INI sources can receive its first sources only
when it matches a freshly compiled empty database, with no values or locks.
Both empty formats (with or without an empty `.locks` table) are accepted.
Nonempty, locked, corrupt or unverified source-less binaries are never rebuilt.
A change to a verified empty binary before publication also aborts capture.

A failed capture prevents construction/application of the affected handler.
Independent handlers still run, and the invocation reports failure. A regular
user may apply an already recorded original/dirty resource, but first capture
into root-owned databases requires an administrator. Status does not capture.
Blocked handlers report a bounded, safe reason in the result log and CLI error;
their zero failed-item count does not mean that capture succeeded. Original
values and arbitrary backend exception text are not included in that reason.
New assignments are marked pending before capture. A failed or interrupted pass
does not turn them into previous management; a modern retry can still capture
the untouched original. Refresh in `profile` or `policy` to clear a pending
snapshot before using `legacy` with `--noupdate` or `--nodomain`.

Cached application validates the target policy and its branch stamp before
original-state bookkeeping or profile publication. An unavailable or malformed
cache is a preflight failure requiring a refresh, never an empty policy. A User
pass also rejects an unreadable existing Machine policy before these writes.
`--noupdate` skips backend retrieval and the controller's refreshed policy-snapshot
publications, but a privileged `profile` or `policy` pass can publish observations
and dirty history. `profile` can create/migrate a standard UID profile. This is not
a read-only invocation: OS settings, generated outputs/locks and plugin state
can still change.

Per-UID originals are root-owned, not owned by the user. Their compiled databases
grant only that UID read access through a POSIX ACL; the user's INI sources are
private to root. Other UIDs cannot read captured private settings, and the target
user cannot chmod or modify them. Filesystems without the required ACL support
fail capture instead of publishing a world-readable fallback.

## Current reader coverage

| Handler/context | Observation and application |
| --- | --- |
| Control, Machine | Actual validated symbolic control state, not state-list index |
| GSettings, Machine | System default value with native type; existing aggregate override entries and own locks included |
| GSettings, User | Own user value or known absence; supported Windows aliases share identity; absence is reset only when no effective alias remains |
| Firefox / Thunderbird, Machine | Full original policies object, including unrelated top-level policies |
| Chromium / Yandex Browser, Machine | Managed and recommended policy objects independently |
| Source, Machine | Separate opt-in private ResourceStateStore lifecycle; not automatically migrated into default/dirty |

GSettings policy keys with an uninstalled schema or missing key are skipped,
matching the native applier; they cannot change an OS resource. Unsupported
entries already present in the Machine override still fail capture, because
rewriting that aggregate without preserving them would lose original state.

Browser originals use a typed `('gpoa-json-v1', JSON)` value so native bool,
integer, null, strings, arrays and objects do not pass through PReg DWORD/list
conversion. Full aggregate inputs are retained. Browser restoration preserves
configuration semantics, not original JSON formatting or absence of an empty
aggregate file. Non-public files and unsupported JSON layouts fail closed.
Original browser file snapshots in non-Software sections are capture input only;
they are not exposed as registry assignments to appliers.
During upgrade, quarantine a top-level browser object if its own key or a
descendant is in previous management history. Unrelated objects in the same file
are captured independently; managed and recommended objects remain separate.
Previously recorded dirty resources are not promoted to clean originals, and
changes to the file after its first snapshot do not replace that snapshot.

There are no new automatic original-state readers for Systemd, NTP, Polkit,
CIFS, KDE, LAPS, firewall or GPP file/INI/folder/printer/script/package actions.
Their existing behavior/lifecycle remains in place. These are explicit coverage
limits, not a claim of universal reversible policy application.
Direct non-Software dconf assignments/locks published by a policy are outside
this handler-reader coverage; this is not a capture hook for every possible
dconf/OS mutation.
Contextual CLI views resolve supported Windows/GSettings and Control aliases as
one OS resource using temporary native dconf projections. Opaque origin markers
retain layer order, repetitions and translated key locks; original values
stay in memory. Active profiles, database sources and locks are not rewritten.
Appliers receive only the winning assignment and its native value; plugin inputs
retain the original detached registry snapshot. Registry changes during snapshot
capture are errors, not a reason to guess precedence. Unrelated non-Software
desktop changes in the user database do not invalidate this registry snapshot.

Within one layer, a direct GSettings key retains its legacy precedence over a
Windows alias. Equal Control aliases coalesce. Contradictory Control values in
the winning layer are an error; contradictions hidden below the winning layer
do not block it. Numeric symbolic Control originals use a literal-state encoding,
not an index in a possibly reordered state list. Policy-only resolution uses
only its policy layers and never injects a saved default fallback.

User database snapshots are opened with the target identity. For a privileged
User pass, neither individual registry values nor cross-alias resource selection
may be overridden by the user database; user-supplied locks never gain system
authority. If an ALT mandatory profile prevents the isolated projection probe,
the affected handler fails and requires administrative execution. There is no
elevation or silent source fallback. Alias snapshots are bounded to 64 distinct
layers and 128 MiB in total, with the existing 64 MiB per-database limit.

ALT's root-owned per-UID profile is accepted directly under the root-owned sticky
`/run/dconf/user` directory. User-owned files, symlinks in that shared directory,
non-sticky writable directories and writable ancestors remain untrusted.

## Upgrade limits and active defaults

Absence from Previous is not proof that a setting was never managed. Policies
removed before the new mechanism was installed, deleted caches and unknown
outside writers cannot be reconstructed. An unreadable/corrupt existing policy
is an error, not a clean installation. No automatic dirty-to-default migration
or historical-baseline invention is performed.

Clean defaults are recurring profile fallback inputs, not passive backups.
After an upper-layer value disappears they can replace later manual changes.
Policy-only application does not apply them, and an error never selects another
view silently. Keep both clean and dirty sources when rolling back code.
Modern profile/policy invocations publish the complete accepted policy snapshot,
including local-only updates: removed keys cannot remain in an appended policy
INI above the originals. Explicit legacy retains its former append behavior for
the --nodomain path. Local GPO output remains in policy, not a new local layer.
Samba/local policy merging is strict in modern views: an unreadable assigned
GPO is an update failure, never an apparent policy removal. No partial policy
snapshot is published and no handler/Source restoration runs after that failure.
Strict Samba retrieval downloads into fresh directories and checks `GPT.INI`
against the GPO list. A same-version directory is reused only if its inventory
and file contents still match the record made after download.

Explicit `--nodomain` is not proof that domain Windows root CAs were withdrawn.
It does not publish an authoritative Windows CA snapshot. A normal Machine
refresh (including a configured `local` backend) can publish one.

## Source release gate

Early plugins are statically assigned to before_packages or after_appliers.
RequiredPluginsBeforePackages is separate from PluginsList. Missing, disabled,
failed or incomplete required plugins block Packages but not independent
handlers. An unrelated late plugin must not block the early barrier.
An optional early plugin can explicitly report rejected policy rows as a
partial result without blocking Packages, provided no operation failed. This
does not satisfy a required plugin or suppress configuration and state errors.

Source is a mandatory release acceptance item. Passing core/plugin tests is not
release acceptance: each intended ALT branch needs supported installed
apt_source and HTTPS APT packages, plugin packaging, trusted signed test
repositories and a real editor → GPO → APT → Packages round trip. The working
tree must not be described as release-ready until these checks succeed.

A Machine-only prerequisite is never applied in a User pass. An explicitly
required module with a declared read-only checker is observed in a bounded
Machine status worker using the distinct Machine snapshot and Machine activation
switches. The User switches must also permit the plugin. The checker must return
both whole-selection compliance and literal `configuration_ready=True` (or
legacy `packages_ready=True`, which takes precedence); ordinary
compliance, missing metadata, disabled plugins, pending publication and unreadable
private state fail closed. No elevation, Machine apply factory, capture, refresh
or fallback to User data is involved. Source confirms completed, persisted
configuration markers for the exact source list as well as current readback.
It performs no network or index work. Packages sends a validated Install/Remove
plan from the selected profile or policy snapshot to the helper. In explicit
legacy mode it captures the trusted `policy` or `policy<UID>` database instead.
The helper does not reopen policy. It refreshes APT indexes, blocking actions on
nonzero exit, stderr diagnostics or timeout. Async launch is not completion;
synchronous helper failure makes the CLI fail after independent handlers run.
An exit of zero alone does not prove that ALT APT revalidated a warm cache
against the current vendor key. Treat that as a separate release check.
