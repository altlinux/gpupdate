#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2026 BaseALT Ltd.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import fnmatch
import os
import grp
import pwd
from pathlib import Path
import stat
import errno

from .logging import log


@dataclass(frozen=True)
class SecureDirectory:
    file_mode: int
    dir_mode: int
    ownership: tuple | None


# Only explicitly listed directories protect their descendants. A file entry
# such as /etc/ssh/ssh_host_rsa_key must not protect its whole parent directory.
SECURE_DIRECTORIES = {
    '/etc/sudoers.d': SecureDirectory(0o440, 0o755, ('root', 'root')),
    '/etc/cron.d': SecureDirectory(0o600, 0o700, ('root', 'root')),
    '/var/spool/cron/crontabs': SecureDirectory(0o600, 0o700, ('root', 'root')),
    '/etc/sssd/conf.d': SecureDirectory(0o600, 0o700, ('root', 'root')),
    '/etc/ssl/private': SecureDirectory(0o600, 0o710, ('root', 'ssl-cert')),
    '/etc/pki/tls/private': SecureDirectory(0o600, 0o710, ('root', 'root')),
    '/etc/pki/CA/private': SecureDirectory(0o600, 0o710, ('root', 'root')),
}

# run-parts reads only direct children. These are not recursive executable
# directory profiles: execution is selected when Files publishes new content.
CRON_DIRECTORIES = (
    '/etc/cron.hourly', '/etc/cron.daily', '/etc/cron.weekly', '/etc/cron.monthly',
)
CRON_TABLE_DIRECTORIES = ('/etc/cron.d',)
CRON_TABLE_FILES = ('/etc/crontab',)

_SSSD_ALT_DIRECTORY = SecureDirectory(0o640, 0o750, ('root', '_sssd'))
SECURE_PERMS_KEY = (
    'Software/BaseALT/Policies/GroupPolicies/Files/'
    'SecurePermissionsDisabled'
)

SECURE_OWNERSHIP = {
    '/etc/sudoers': ('root', 'root'),
    '/etc/sudoers.d/*': ('root', 'root'),
    '/etc/crontab': ('root', 'root'),
    '/etc/cron.d/*': ('root', 'root'),
    '/var/spool/cron/crontabs/*': ('root', 'root'),
    '/etc/crypttab': ('root', 'root'),
    '/etc/ipsec.secrets': ('root', 'root'),
    '/etc/sssd/sssd.conf': ('root', 'root'),
    '/etc/krb5.keytab': ('root', 'root'),
    '/var/kerberos/krb5kdc/kdc.conf': ('root', 'root'),
    '/var/kerberos/krb5kdc/kadm5.acl': ('root', 'root'),
    '/var/kerberos/krb5kdc/kadm5.keytab': ('root', 'root'),
    '/etc/ssh/ssh_host_rsa_key': ('root', 'root'),
    '/etc/ssh/ssh_host_ed25519_key': ('root', 'root'),
    '/etc/ssh/ssh_host_ecdsa_key': ('root', 'root'),
    '/etc/ssh/ssh_host_dsa_key': ('root', 'root'),
    '/etc/ssh/ssh_host_*_key': ('root', 'root'),
    '/etc/ssl/private/*.key': ('root', 'ssl-cert'),
    '/etc/pki/tls/private/*.key': ('root', 'root'),
    '/etc/pki/CA/private/*.key': ('root', 'root'),
    '/etc/security/opasswd': ('root', 'root'),
    '/etc/pam_ldap.conf': ('root', 'root'),
    '/etc/nss_ldap.conf': ('root', 'root'),
    '/var/lib/samba/private/secrets.tdb': ('root', 'root'),
    '/var/lib/samba/private/krb5.conf': ('root', 'root'),
    '/var/lib/samba/private/*.keytab': ('root', 'root'),
    '/etc/openldap/slapd.conf': ('root', 'ldap'),
    '/etc/openvpn/auth.txt': ('root', 'root'),
    '/etc/openvpn/*.key': ('root', 'root'),
    '/etc/wireguard/wg0.conf': ('root', 'root'),
    '~/.ssh/id_rsa': None,
    '~/.ssh/id_ed25519': None,
    '~/.ssh/id_ecdsa': None,
    '~/.ssh/id_dsa': None,
    '~/.ssh/config': None,
    '~/.ssh/known_hosts': None,
    '~/.netrc': None,
    '~/.pgpass': None,
    '~/.my.cnf': None,
    '~/.aws/credentials': None,
    '~/.aws/config': None,
    '~/.gnupg/private-keys-v1.d/*.key': None,
    '~/.google_authenticator': None,
    '~/.git-credentials': None,
    '~/.kube/config': None,
    '~/.vault-token': None,
    '~/.docker/config.json': None,
    '~/.config/containers/auth.json': None,
    '~/.config/gcloud/credentials.db': None,
    '~/.config/gcloud/application_default_credentials.json': None,
    '~/.azure/accessTokens.json': None,
    '~/.azure/msal_token_cache.json': None,
    '~/.oci/config': None,
    '~/.terraform.d/credentials.tfrc.json': None,
    '/etc/kubernetes/pki/*.key': ('root', 'root'),
    '/etc/ansible/vault_pass': ('root', 'root'),
    '/etc/containerd/config.toml': ('root', 'root'),
    '/etc/docker/daemon.json': ('root', 'root'),
    '/etc/postfix/sasl_passwd': ('root', 'root'),
    '/etc/postfix/sasl_passwd.db': ('root', 'root'),
    '/etc/dovecot/private/*.pem': ('root', 'root'),
    '/etc/exim4/passwd.client': ('root', 'root'),
    '/etc/chrony.keys': ('root', 'chrony'),
    '/etc/ntp/keys': ('root', 'root'),
    '/etc/mysql/mysql.conf.d/mysqld.cnf': ('root', 'root'),
    '/etc/raddb/clients.conf': ('root', 'root'),
    '/etc/raddb/users': ('root', 'root'),
    '/etc/raddb/radiusd.conf': ('root', 'root'),
    '/etc/vault.d/vault.hcl': ('root', 'root'),
    '/etc/letsencrypt/live/*/privkey.pem': ('root', 'root'),
    '/etc/letsencrypt/archive/*/privkey.pem': ('root', 'root'),
    '/etc/nginx/ssl/*.key': ('root', 'root'),
    '/etc/apache2/ssl/*.key': ('root', 'root'),
    '/opt/vault/tls/*.key': ('root', 'root'),
    '/etc/grafana/grafana.ini': ('root', 'grafana'),
    '/etc/zabbix/zabbix_agentd.conf': ('zabbix', 'zabbix'),
    '/etc/zabbix/zabbix_server.conf': ('zabbix', 'zabbix'),
    '/etc/telegraf/telegraf.conf': ('root', 'telegraf'),
    '/etc/gshadow': ('root', 'root'),
}


def get_secure_ownership(filepath, username=None, *, policy=None):
    '''Return explicit or inherited ownership, including protected roots.'''
    settings = get_secure_settings(filepath, username, policy=policy)
    if settings is None:
        settings = get_secure_settings(filepath, username, directory=True, policy=policy)
    return settings[1] if settings is not None else None


def get_secure_dir_ownership(dirpath, username=None, *, policy=None):
    '''Return ownership from the nearest protected directory, never a file.'''
    settings = get_secure_settings(dirpath, username, directory=True, policy=policy)
    return settings[1] if settings is not None else None


def _resolve_user_group(username):
    '''Resolve None ownership to (username, primary_group).

    Args:
        username: Username for resolution. Falls back to 'root' if None.

    Returns:
        Tuple (user, group name), or the numeric primary GID when its name
        cannot be resolved. Missing users are errors, never guessed groups.
    '''
    if username is None:
        return ('root', 'root')
    pwent = pwd.getpwnam(username)
    try:
        grent = grp.getgrgid(pwent.pw_gid)
        return (username, grent.gr_name)
    except (KeyError, OSError):
        return (username, pwent.pw_gid)


SECURE_PERMISSIONS = {
    '/etc/sudoers': 0o440,
    '/etc/crontab': 0o600,
    '/etc/crypttab': 0o600,
    '/etc/ipsec.secrets': 0o600,
    '/etc/sssd/sssd.conf': 0o600,
    '/etc/krb5.keytab': 0o600,
    '/var/kerberos/krb5kdc/kdc.conf': 0o600,
    '/var/kerberos/krb5kdc/kadm5.acl': 0o600,
    '/var/kerberos/krb5kdc/kadm5.keytab': 0o600,
    '/etc/ssh/ssh_host_rsa_key': 0o600,
    '/etc/ssh/ssh_host_ed25519_key': 0o600,
    '/etc/ssh/ssh_host_ecdsa_key': 0o600,
    '/etc/ssh/ssh_host_dsa_key': 0o600,
    '/etc/security/opasswd': 0o600,
    '/etc/pam_ldap.conf': 0o600,
    '/etc/nss_ldap.conf': 0o600,
    '/var/lib/samba/private/secrets.tdb': 0o600,
    '/etc/openldap/slapd.conf': 0o600,
    '/etc/openvpn/auth.txt': 0o600,
    '/etc/openvpn/*.key': 0o600,
    '/etc/wireguard/wg0.conf': 0o600,
    '~/.ssh/id_rsa': 0o600,
    '~/.ssh/id_ed25519': 0o600,
    '~/.ssh/id_ecdsa': 0o600,
    '~/.ssh/id_dsa': 0o600,
    '~/.ssh/config': 0o600,
    '~/.ssh/known_hosts': 0o600,
    '~/.netrc': 0o600,
    '~/.pgpass': 0o600,
    '~/.my.cnf': 0o600,
    '~/.aws/credentials': 0o600,
    '~/.aws/config': 0o600,
    '~/.gnupg/private-keys-v1.d/*.key': 0o600,
    '~/.google_authenticator': 0o400,
    '~/.git-credentials': 0o600,
    '~/.kube/config': 0o600,
    '~/.vault-token': 0o600,
    '~/.docker/config.json': 0o600,
    '~/.config/containers/auth.json': 0o600,
    '~/.config/gcloud/credentials.db': 0o600,
    '~/.config/gcloud/application_default_credentials.json': 0o600,
    '~/.azure/accessTokens.json': 0o600,
    '~/.azure/msal_token_cache.json': 0o600,
    '~/.oci/config': 0o600,
    '~/.terraform.d/credentials.tfrc.json': 0o600,
    '/etc/kubernetes/pki/*.key': 0o600,
    '/etc/ansible/vault_pass': 0o600,
    '/etc/containerd/config.toml': 0o600,
    '/etc/docker/daemon.json': 0o600,
    '/etc/postfix/sasl_passwd': 0o600,
    '/etc/postfix/sasl_passwd.db': 0o600,
    '/etc/dovecot/private/*.pem': 0o600,
    '/etc/exim4/passwd.client': 0o640,
    '/etc/chrony.keys': 0o640,
    '/etc/ntp/keys': 0o600,
    '/etc/sudoers.d/*': 0o440,
    '/var/spool/cron/crontabs/*': 0o600,
    '/etc/cron.d/*': 0o600,
    '/etc/mysql/mysql.conf.d/mysqld.cnf': 0o600,
    '/etc/raddb/clients.conf': 0o640,
    '/etc/raddb/users': 0o640,
    '/etc/raddb/radiusd.conf': 0o640,
    '/etc/vault.d/vault.hcl': 0o640,
    '/etc/letsencrypt/live/*/privkey.pem': 0o600,
    '/etc/letsencrypt/archive/*/privkey.pem': 0o600,
    '/etc/nginx/ssl/*.key': 0o600,
    '/etc/apache2/ssl/*.key': 0o600,
    '/etc/ssl/private/*.key': 0o600,
    '/etc/pki/tls/private/*.key': 0o600,
    '/etc/pki/CA/private/*.key': 0o600,
    '/opt/vault/tls/*.key': 0o600,
    '/etc/ssh/ssh_host_*_key': 0o600,
    '/var/lib/samba/private/krb5.conf': 0o600,
    '/var/lib/samba/private/*.keytab': 0o600,
    '/etc/grafana/grafana.ini': 0o640,
    '/etc/zabbix/zabbix_agentd.conf': 0o600,
    '/etc/zabbix/zabbix_server.conf': 0o600,
    '/etc/telegraf/telegraf.conf': 0o600,
    '/etc/gshadow': 0o600,
}

GLOB_PATTERNS = {k: v for k, v in SECURE_PERMISSIONS.items() if '*' in k}
EXACT_PATHS = {k: v for k, v in SECURE_PERMISSIONS.items() if '*' not in k}


def get_secure_permission(filepath, username=None, *, policy=None):
    '''Return the explicit file mode or the nearest directory's file mode.'''
    settings = get_secure_settings(filepath, username, policy=policy)
    return settings[0] if settings is not None else None


def get_secure_dir_permission(dirpath, username=None, *, policy=None):
    '''Return the nearest directory mode, without consulting file patterns.'''
    settings = get_secure_settings(dirpath, username, directory=True, policy=policy)
    return settings[0] if settings is not None else None


def is_cron_job(path):
    '''Match only direct periodic jobs, without resolving filesystem links.'''
    path = _expand_user_path(str(path), None)
    return (not any(part in ('.', '..') for part in path.split('/')) and
            os.path.dirname(path) in CRON_DIRECTORIES)


def is_cron_table(path):
    '''Include the existing protected cron.d descendants, not user spools.'''
    path = _expand_user_path(str(path), None)
    return (not any(part in ('.', '..') for part in path.split('/')) and
            (path in CRON_TABLE_FILES or any(path.startswith(root + '/')
                                            for root in CRON_TABLE_DIRECTORIES)))


def cron_ignores_name(path):
    '''Reflect ALT cron/run-parts name filters without renaming policy targets.'''
    path = _expand_user_path(str(path), None)
    name = os.path.basename(path)
    if os.path.dirname(path) in CRON_TABLE_DIRECTORIES:
        return '.' in name or name.endswith('~')
    if is_cron_job(path):
        return name.startswith('.') or '.rpm' in name or name.endswith('~')
    return False


def _cron_file_settings(info, settings, *, executable=None, read_only=False, create=False):
    '''Select execution from policy or trusted metadata, never from content names.

    Create and metadata-only repairs cannot bless local content by transferring
    ownership or granting access. A full content replacement may explicitly
    select execution without inheriting the old inode's trust.
    '''
    if executable is not None and type(executable) is not bool:
        raise ValueError('Cron execution intent must be a boolean or None')
    _, ownership = resolve_secure_settings(settings)
    if info is not None and (create or executable is None):
        if ((info.st_uid, info.st_gid) != ownership or
                info.st_mode & 0o7022):
            raise ValueError('Untrusted cron job metadata; use explicit Files Replace '
                             'with executable=0 or executable=1')
    was_executable = info is not None and bool(info.st_mode & 0o111)
    if executable is None:
        executable = was_executable
    mode = 0o750 if executable else 0o640
    if read_only:
        mode &= ~0o200
    if create and info is not None:
        if executable and not was_executable:
            raise ValueError('Files Create cannot enable existing cron contents; '
                             'use Files Replace with executable=1')
        mode &= stat.S_IMODE(info.st_mode)
    return mode, ownership


def _cron_table_existing_settings(info, settings):
    '''Do not activate an invalid local table by repairing its owner or mode.'''
    mode, ownership = resolve_secure_settings(settings)
    if ((info.st_uid, info.st_gid) != ownership or
            (info.st_mode & 0o7533) != 0o400):
        raise ValueError('Files Create cannot activate untrusted or invalid cron table contents; '
                         'use Files Replace')
    return mode & stat.S_IMODE(info.st_mode), ownership


def _check_cron_parent(fd, settings):
    '''Publishing a root job requires a private, correctly owned parent.'''
    _, ownership = resolve_secure_settings(settings)
    info = os.fstat(fd)
    reject_extended_acl(fd)
    if (info.st_uid, info.st_gid) != ownership or info.st_mode & 0o022:
        raise ValueError('Cron job parent must have protected ownership and no group/world write')


def _sssd_directory_rule():
    # ALT's unprivileged SSSD uses root:_sssd and 0640/0750. Recognize only
    # that safe main-config profile; do not copy arbitrary local permissions
    # or infer the service's mode merely from the presence of the group.
    default = SECURE_DIRECTORIES['/etc/sssd/conf.d']
    try:
        info = os.stat('/etc/sssd/sssd.conf', follow_symlinks=False)
        group = grp.getgrnam('_sssd')
    except (OSError, KeyError):
        return default
    if (stat.S_ISREG(info.st_mode) and info.st_uid == 0 and
            info.st_gid == group.gr_gid and
            stat.S_IMODE(info.st_mode) in (0o600, 0o640)):
        return _SSSD_ALT_DIRECTORY
    return default


def _directory_rule(path, username):
    directories = {_expand_user_path(root, username): rule
                   for root, rule in SECURE_DIRECTORIES.items()}
    while path not in ('', '/'):
        if path in directories:
            return (
                _sssd_directory_rule()
                if path == '/etc/sssd/conf.d' else directories[path]
            )
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    return None


def get_secure_settings(path, username=None, *, directory=False, policy=None):
    '''Prefer every built-in rule over administrative additions.'''
    settings = _get_builtin_settings(path, username, directory=directory)
    if settings is not None or policy is None or not path:
        return settings
    return policy.resolve(path, username, directory=directory)


def _get_builtin_settings(path, username=None, *, directory=False):
    '''Resolve mode and ownership together, without inspecting descendants.

    File precedence is exact path, file pattern, then nearest protected
    ancestor. Directories only use directory rules. No cwd, symlink or '..'
    resolution is performed while matching local destination paths.
    '''
    if not path:
        return None
    expanded = _expand_user_path(str(path), username)
    if not expanded.startswith('/') or any(
        part in ('.', '..') for part in expanded.split('/')
    ):
        return None

    if not directory:
        if is_cron_job(expanded):
            # The protected writer selects x from the Files operation, not a
            # global profile. Other callers cannot implicitly enable a job.
            return 0o640, ('root', 'root')
        if expanded == '/etc/sssd/sssd.conf':
            rule = _sssd_directory_rule()
            return rule.file_mode, rule.ownership
        for paths, glob in ((EXACT_PATHS, False), (GLOB_PATTERNS, True)):
            for pattern, mode in paths.items():
                key = _expand_user_path(pattern, username)
                if (
                    fnmatch.fnmatchcase(expanded, key)
                    if glob else expanded == key
                ):
                    owner = SECURE_OWNERSHIP[pattern]
                    return mode, (
                        _resolve_user_group(username)
                        if owner is None else owner
                    )
    elif expanded in CRON_DIRECTORIES:
        return 0o750, ('root', 'root')

    rule = _directory_rule(
        expanded if directory else os.path.dirname(expanded), username
    )
    if rule is None:
        return None
    owner = (
        rule.ownership if rule.ownership is not None
        else _resolve_user_group(username)
    )
    return (rule.dir_mode if directory else rule.file_mode), owner


def apply_secure_permissions(
    path, username=None, *, directory=False, settings=None, policy=None
):
    '''Apply one built-in rule to one managed object; return whether it changed.

    Callers can snapshot settings before replacing a file, notably sssd.conf,
    whose existing ownership identifies its installed service profile.
    Errors propagate to the applier instead of reporting successful protection.
    '''
    if settings is None:
        settings = get_secure_settings(path, username, directory=directory, policy=policy)
    if settings is None:
        return False
    path = _protected_path(path, username)
    if directory:
        with _directory_descriptor(path) as fd:
            return _protect_descriptor(fd, path, settings, directory=True)
    with _directory_descriptor(path.parent) as parent:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        fd = os.open(path.name, flags, dir_fd=parent)
        try:
            if is_cron_job(path):
                _check_cron_parent(parent, settings)
                settings = _cron_file_settings(os.fstat(fd), settings, create=True)
            elif is_cron_table(path):
                _check_cron_parent(parent, settings)
                settings = _cron_table_existing_settings(os.fstat(fd), settings)
            return _protect_descriptor(fd, path, settings)
        finally:
            os.close(fd)


def _protect_descriptor(fd, path, settings, *, directory=False):
    mode, (user, group) = settings
    info = os.fstat(fd)
    if not (
        stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    ) or (not directory and info.st_nlink != 1):
        raise ValueError(
            'Protected path must be an unshared regular file or directory: {}'.format(path)
        )
    reject_extended_acl(fd)
    mode, (uid, gid) = resolve_secure_settings(settings)
    changed = False
    if info.st_uid != uid or info.st_gid != gid:
        os.fchown(fd, uid, gid)
        log('D262', {'path': str(path), 'user': user, 'group': group})
        changed = True
    if stat.S_IMODE(info.st_mode) != mode:
        os.fchmod(fd, mode)
        log('D260', {'path': str(path), 'mode': oct(mode)})
        changed = True
    return changed


def resolve_secure_settings(settings):
    '''Resolve identity before writing; numeric NSS primary GIDs need no name.'''
    mode, (user, group) = settings
    uid = user if type(user) is int else pwd.getpwnam(user).pw_uid
    gid = group if type(group) is int else grp.getgrnam(group).gr_gid
    if (type(mode) is not int or not 0 <= mode <= 0o777 or
            type(uid) is not int or uid < 0 or type(gid) is not int or gid < 0):
        raise ValueError('Protected metadata requires ordinary modes and valid UID/GID')
    if os.geteuid() != 0 and (uid != os.geteuid() or
            gid not in set(os.getgroups()) | {os.getegid()}):
        raise PermissionError('Current user cannot assign protected ownership')
    return mode, (uid, gid)


def reject_extended_acl(fd):
    '''DAC profiles do not silently retain named ACL grants or default ACLs.'''
    try:
        attributes = os.listxattr(fd)
    except OSError as exc:
        if exc.errno in (errno.ENOTSUP, errno.EOPNOTSUPP):
            return
        raise
    if any(name in attributes for name in ('system.posix_acl_access', 'system.posix_acl_default')):
        raise ValueError('Extended POSIX ACLs are not supported by secure-path profiles')


def _protected_path(path, username=None):
    path = Path(_expand_user_path(str(path), username))
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Protected path must be absolute without parent traversal')
    return path


@contextmanager
def _directory_descriptor(path, username=None, *, create=False, policy=None):
    path = _protected_path(path, username)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(path.anchor, flags)
    current = Path(path.anchor)
    try:
        for component in path.parts[1:]:
            current = current / component
            created = False
            settings = None
            try:
                child = os.open(component, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                settings = get_secure_settings(current, username, directory=True, policy=policy)
                try:
                    os.mkdir(component, settings[0] if settings else 0o777,
                             dir_fd=fd)
                    created = True
                except FileExistsError:
                    pass
                child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            if create and created and settings is None and username and os.geteuid() == 0:
                # The privileged User Files phase may create an unprotected
                # intermediate .config-like directory before the protected
                # root. Give only that new home descendant to the target user;
                # never chown existing ancestors or the home itself.
                account = policy.account(username) if policy is not None else pwd.getpwnam(username)
                home = Path(account.pw_dir)
                if home.is_absolute():
                    home = Path('/' + '/'.join(part for part in account.pw_dir.split('/') if part))
                if home.is_absolute() and home != Path('/') and home in current.parents:
                    os.fchown(fd, account.pw_uid, account.pw_gid)
            if create and (created or current == path):
                settings = settings or get_secure_settings(
                    current, username, directory=True, policy=policy)
                if settings is not None:
                    _protect_descriptor(fd, current, settings, directory=True)
        yield fd
    finally:
        os.close(fd)


def ensure_secure_directory(path, username=None, *, enabled=True, policy=None):
    '''Create parents and protect only new directories and the target itself.'''
    if not enabled:
        Path(path).mkdir(parents=True, exist_ok=True)
        return
    with _directory_descriptor(path, username, create=True, policy=policy):
        pass


def is_secure_permissions_enabled(storage):
    machine_reader = getattr(type(storage), 'get_machine_key_value', None)
    if machine_reader is not None:
        value = storage.get_machine_key_value(SECURE_PERMS_KEY)
    else:
        # Explicit SDK dictionaries retain their own selected configuration.
        entries = storage.filter_hklm_entries(SECURE_PERMS_KEY)
        entry = next(iter(entries), None) if entries else None
        value = entry.data if entry else None
    if value is not None:
        disabled = (
            bool(value) if isinstance(value, (bool, int))
            else (
                isinstance(value, str)
                and value.lower() in ('true', 'yes', '1')
            )
        )
        if disabled:
            log('D261', {})
            return False
    return True


def _expand_user_path(path, username=None):
    '''Expand ~ and normalize separators for local Linux path matching.

    Args:
        path: Path that may contain ~
        username: Optional username for expansion

    Returns:
        Expanded path. Relative paths stay relative; symlinks and parent
        components are not resolved.
    '''
    if path == '~' or path.startswith('~/'):
        if username:
            pwent = pwd.getpwnam(username)
            home = pwent.pw_dir
        else:
            home = '/root'
        path = home + path[1:]

    # normpath preserves a leading //, whose dirname is itself. These are
    # local paths, not SMB source URIs; compare all redundant slashes as /.
    if path.startswith('/'):
        return '/' + '/'.join(part for part in path.split('/') if part)
    return path
