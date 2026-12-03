# Built-in protection of sensitive paths

`gpupdate` has fixed security rules in
`gpoa_lib/gpoa_lib/util/secure_paths.py`. These rules are not arbitrary chmod
settings supplied by Group Policy.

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
| `/etc/cron.d` | `0600` | `0755` | `root:root` |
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

## Application boundaries

Files, INI files and folder preferences use the same rules. Existing protected
files reached by a Files `Create` action have their permissions corrected
without replacing their content. An INI value that already matches does not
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
