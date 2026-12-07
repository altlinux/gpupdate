# Protection of sensitive paths

`gpupdate` has fixed security rules in
`gpoa_lib/gpoa_lib/util/secure_paths.py`. These rules are not arbitrary chmod
settings supplied by Group Policy.

Administrators can add rules in `/etc/gpupdate/secure-paths.conf`. The complete
built-in lookup always precedes additions: a local exact file cannot override
a built-in file pattern or protected directory. No built-in tables are mutated.

File rules have precedence in this order:

1. An exact sensitive-file path.
2. A sensitive-file pattern.
3. The nearest explicitly protected ancestor directory.

Directory rules specify separate modes for files and directories, plus their
ownership. They cover managed descendants at any depth, regardless of the
file extension. Directory lookups never use file patterns or infer protection
from an individual file's parent.

The built-in protected roots are:

| Directory | File mode | Directory mode | Owner and group |
| --- | --- | --- | --- |
| `/etc/sudoers.d` | `0440` | `0755` | `root:root` |
| `/etc/cron.d` | `0600` | `0700` | `root:root` |
| `/var/spool/cron/crontabs` | `0600` | `0700` | `root:root` |
| `/etc/sssd/conf.d` | `0600` | `0700` | `root:root` |
| `/etc/ssl/private` | `0600` | `0710` | `root:ssl-cert` |
| `/etc/pki/tls/private` | `0600` | `0710` | `root:root` |
| `/etc/pki/CA/private` | `0600` | `0710` | `root:root` |

## SSSD compatibility

ALT's unprivileged SSSD uses `0640 root:_sssd` configuration files and
`0750 root:_sssd` directories. This fixed alternative profile is selected
when `/etc/sssd/sssd.conf` is a regular, root-owned file with group `_sssd`
and mode `0600` or `0640`. Symlinks and other ownership or permission
combinations are not used as a metadata template. The presence of `_sssd`
alone does not select this profile.

The selected profile applies to both the main configuration and the
`conf.d` tree. It is captured before a managed file is overwritten or
replaced, so replacement cannot accidentally reset the main config's group.

## Cron jobs deployed through Files

Cron tables and executable periodic jobs have different built-in rules. These
rules protect objects reached by policy; they do not restore package metadata,
scan installed jobs, restart cron or execute a job during policy application.
The directory modes and name diagnostics below follow ALT's cron/run-parts.

- `/etc/crontab` and managed `/etc/cron.d/` files remain `0600 root:root`, even
  if a Files element requests execution. `/etc/cron.d` uses `0700 root:root`.
- `/etc/cron.hourly`, `/etc/cron.daily`, `/etc/cron.weekly` and
  `/etc/cron.monthly` use `0750 root:root` for the named directories only.
  Their direct regular-file children are protected periodic jobs. This is not
  recursive executable-directory inheritance: nested trees and sibling names
  do not become cron jobs.
- Local additions under those periodic roots are rejected conservatively.
  Remove any such older additions before deploying this version and validate
  the candidate with the new `gpoa --check-secure-paths`. No executable profile
  needs to be added to `secure-paths.conf`.

For periodic Files jobs, the existing XML `executable` attribute selects a
bounded mode, not arbitrary chmod bits:

| Execution | Normal | `readOnly=1` | Ownership |
| --- | --- | --- | --- |
| `executable=1` | `0750` | `0550` | `root:root` |
| `executable=0` | `0640` | `0440` | `root:root` |

An explicit `0` overrides machine `ExtensionMarker`/`MarkerUsagePath` matching.
If the attribute is absent, a matching machine marker can still request
execution. Otherwise a new file is nonexecutable, and a replacement preserves
only the execution state of a single-linked `root:root` file without special
bits or group/world write. Unsafe existing metadata requires an explicit
execution choice and full Files replacement; an executable bit by itself is
not proof that local content is trusted. The filename or directory alone does
not grant execution, including for `000anacron`.

Files `Create` never overwrites existing content and cannot activate it by
adding execution or repairing untrusted ownership. Existing periodic files must
already have trusted metadata; only permission removal is allowed. Existing
cron tables must already meet ALT cron's owner/read/nonexecution requirements
before their permissions can be tightened. An incompatible target, including a
concurrent creator's target, fails without changing its contents or metadata;
use explicit Files `Replace` to publish the intended policy content instead.
Apply-once receipts are not advanced on failure. `Update` and `Replace` publish
new content through the private descriptor-anchored writer, never by truncating
the old inode. A source acquisition failure retains the old file.

The same system ownership applies to privileged User Files operations; a
system cron job is not transferred to the target user. Folders do not repair
or enable sibling jobs. INI has no execution switch and cannot turn an
existing nonexecutable periodic file into an executable one; use Files, not
an INI editor, for shell scripts and crontab syntax.

### Examples

Deploy a periodic script from a trusted policy source, explicitly enabling it:

```xml
<Files>
  <File uid="cron-maintenance">
    <Properties action="R"
                fromPath="\\files.example.org\SYSVOL\example.org\scripts\maintenance"
                targetPath="/etc/cron.monthly/company-maintenance"
                executable="1" />
  </File>
</Files>
```

Deploy a system table, not an executable script. Its source contains crontab
lines with the user field, for example
`15 3 * * * root /usr/local/sbin/company-maintenance`:

```xml
<Files>
  <File uid="cron-table">
    <Properties action="R"
                fromPath="\\files.example.org\SYSVOL\example.org\config\company-job"
                targetPath="/etc/cron.d/company-job"
                executable="0" />
  </File>
</Files>
```

Explicitly deploy a disabled version of a periodic script without deleting it:

```xml
<Files>
  <File uid="cron-maintenance">
    <Properties action="U"
                fromPath="\\files.example.org\SYSVOL\example.org\scripts\maintenance"
                targetPath="/etc/cron.monthly/company-maintenance"
                executable="0" />
  </File>
</Files>
```

ALT cron ignores `/etc/cron.d` basenames containing a dot or ending in `~`.
ALT run-parts permits `job.sh` in periodic directories but ignores dotfiles,
names containing `.rpm` and names ending in `~`. A `.disabled` suffix does
**not** disable an executable periodic job. Files logs warning `W64` for
ignored names without renaming them; successful copying does not prove that
the scheduler will run the job. A visible executable job may run as soon as
the scheduler reaches it, so publication must happen only after the complete
content and final metadata are ready.

No new rules manage ALT's user spool, at queue, sockets, PID/lock files,
control modes, or anacron timestamps. Public sensitive-data profiles remain
nonexecutable and do not gain special bits.

## Application boundaries

Files, INI files and folder preferences use the same protection. Existing
protected data files reached by Files `Create` can have permissions corrected
without replacing content; cron has the stricter activation checks above.
An INI value that already matches does not
prevent correcting its file permissions. Newly created intermediate directories
also receive their directory rule.

There is no recursive filesystem scan or chmod of unrelated files. Only
objects reached by active preference operations are processed. Sibling names
such as `/etc/ssl/private-backup` do not match. Parent components (`..`)
are not resolved or matched as protected descendants.

Protected metadata changes reject symlinks in the destination path and shared
regular-file inodes. Ownership and modes are changed through the opened object
descriptor, so replacing a path cannot redirect the operation to another file.

Disabled preferences and lifecycle `applyOnce` skips retain their existing
semantics; a skipped preference is not a request to repair a whole tree.
Removing a preference does not trigger a metadata rollback.

The existing machine setting
`Software/BaseALT/Policies/GroupPolicies/Files/SecurePermissionsDisabled`
disables this protection for Files, INI files and folder preferences. It does
not disable SSSD's own configuration validation. Failure to assign protected
ownership or permissions is reported as an application failure.

## Administrative configuration

The optional UTF-8 configuration is a regular, unshared, root-owned file in
root-owned, non-group/world-writable parent directories. The package installs
an inactive example as `0644 root:root`, preserved on upgrades. Readers reject
symlinks, writable sources and additional hard links. An absent or empty file
means built-ins only; an invalid existing file is an error, not ordinary `0644`
application. Limits are 1 MiB and 1024 sections.

```ini
[file:/etc/zabbix/custom-secrets.conf]
profile = private
owner = zabbix
group = zabbix

[directory:/etc/myservice/private]
profile = group-readable
owner = root
group = myservice

[file:~/.config/myapp/token]
profile = private

[directory:~/.config/myapp/shared]
profile = group-readable
group = myapp-readers
```

System additions must be descendants of `/etc/` and require both `owner` and
`group`. Home additions use only `~/`, the target account's NSS home, never
the invoking process's `$HOME`. No target user means no home-rule expansion;
there is no implicit `/root` expansion for additions. Home rules cannot specify
`owner`. Private home rules use the target's numeric UID and primary GID from
NSS, without requiring the group to have a reverse-resolvable name. Other
home profiles granting group access require an explicit `group` to avoid
unintended sharing with a broad domain primary group. Group names may be
domain-qualified; use quotes for names containing commas or comment markers.
Names are resolved when the applicable rule is used. Missing identities fail
before content changes; neither a guessed home nor an identically named group
is substituted. User-context execution does not gain privileges to assign an
otherwise unavailable UID or GID.

Both section names and values written with the INI applier's automatic quotes
are accepted. Interpolation, nested sections, duplicate or unknown keys,
unknown profiles, lists and incomplete rules are rejected. Only `profile`,
`owner` and `group` are accepted.

Paths must not contain `.`, `..`, wildcards, environment variables, control
characters, backslashes or `~otheruser`. Redundant `/` separators are normalized
before duplicate checks. The whole `/etc` and whole home are not rule targets.
The configuration and its lock file cannot protect or change themselves. System
directory additions containing built-in sensitive paths are conservatively
rejected to prevent transferring control of their parent directory to a service.
Built-in `/var/` and `/opt/` rules remain available but these prefixes cannot be
extended through configuration.

### Profiles

| Profile | File mode | Directory mode |
| --- | --- | --- |
| `private` | `0600` | `0700` |
| `group-readable` | `0640` | `0750` |
| `private-readonly` | `0400` | `0700` |
| `group-readonly` | `0440` | `0750` |
| `private-traverse` | `0600` | `0710` |
| `group-readable-traverse` | `0640` | `0710` |
| `private-readonly-traverse` | `0400` | `0710` |
| `group-readonly-traverse` | `0440` | `0710` |
| `private-public-dir` | `0600` | `0755` |
| `group-readable-public-dir` | `0640` | `0755` |
| `private-readonly-public-dir` | `0400` | `0755` |
| `group-readonly-public-dir` | `0440` | `0755` |
| `public-readable` | `0644` | `0755` |
| `public-readonly` | `0444` | `0755` |

A file rule uses only the file mode and never changes its parents. A directory
rule governs managed descendants and selects the nearest added directory, with
an added exact file taking precedence. A file/directory type mismatch fails.
`readonly` is a file-mode restriction, not immutability: an owner can chmod the
file or replace it through a writable parent. `public-dir` makes names visible,
not the contents of files whose modes remain private. Public file profiles are
for non-secret data only. Profiles do not grant directory group write, executable
file permissions or special bits.

### Group Policy updates

Use Computer Files or INI preferences to manage the fixed configuration path.
For INI preferences, enter a section such as `file:~/.config/myapp/token` without
the surrounding brackets. User preferences cannot modify this administrative
input, including the User Files handler's root phase. Direct low-level writes
to the control file are rejected; the CLI frontend owns its preparation.
Folders cannot remove or replace the administrative control tree.
Local destination checks treat redundant leading separators (including `//`)
and normalized `.`/`..` spellings as the same control path. This comparison does
not follow symlinks or change how UNC/SMB source addresses are interpreted.

Before other preference operations, the frontend collects configuration
withdrawals and active Files/INI edits, preserving Files-before-INI order.
It builds the candidate in memory, validates the entire document, then publishes
it atomically as `0644 root:root` under an exclusive control-file lock. Partial
INI sections are never activated. Invalid candidates leave the prior file and
new apply-once receipts unchanged. An explicit Computer Files Replace can repair
a syntactically invalid but trusted source. Root must repair untrusted ownership
or unsafe ancestors separately.

The resulting detached policy is shared by Files, INI and Folders, including the
forked user phase. New rules therefore protect files deployed in the same pass.
The ordinary handlers do not apply the control edits a second time. Configuration
failure blocks these three handlers, including their cleanup, while independent
handlers may finish; the CLI reports failure. An ERROR diagnostic (`E98`) names
the skipped handlers and records the configuration path, computer/user context
and exception type without logging configuration contents or raw exception text.
Protection failures are also errors in legacy registry mode, and `bypassErrors`
does not convert them to success.
Files, INI and Folders also propagate withdrawal errors instead of suppressing
them through `bypassErrors`; an absent target remains a normal no-op. Other
preference families retain their existing cleanup error policy.
New otherwise-unprotected home intermediates created by the privileged User
Files phase receive the target user's numeric ownership. Existing parents and
the home directory itself are not transferred or chmodded by that operation.

Validate trust and syntax without applying policy:

```sh
gpoa --check-secure-paths
```

### Content safety and limitations

Protected Files and INI content is checked and written through descriptor-anchored
operations, not just chmodded after an ordinary write. New data is staged at
`0600`, receives final UID/GID and permissions, then is published. SMB sources
stream directly into that private descriptor instead of passing through a
world-readable destination. Create never overwrites existing content or a
concurrent creator. Symlinks and shared regular-file inodes are rejected before
content changes. INI withdrawals use the same protected writer.

Extended POSIX access/default ACLs on protected objects are explicitly unsupported
and rejected rather than silently retaining extra grants. Existing SELinux labels
are preserved on file replacement; profiles do not configure new SELinux labels,
AppArmor policy or filesystem immutability. Parent access is not automatically
opened for a service. Rules do not validate the application-specific contents,
restart services, scan unmanaged files or make arbitrary Group Policy execution
a sandbox. Removing a local rule does not roll back metadata; later operations
without that rule resume ordinary preference behavior.
