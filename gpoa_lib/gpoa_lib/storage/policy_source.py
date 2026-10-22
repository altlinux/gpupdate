"""Path rules shared by explicit administrative policy inputs."""


def normalize_path(value):
    if not isinstance(value, str) or any(c in value for c in '\x00\r\n'):
        raise ValueError('Registry paths must be strings without control characters')
    parts = [part for part in value.replace('\\', '/').split('/') if part]
    if not parts or any(part in ('.', '..') for part in parts):
        raise ValueError('Invalid registry path')
    return '/'.join(parts)


def within_branch(path, branch):
    path, branch = path.casefold(), branch.casefold()
    return path == branch or path.startswith(branch + '/')
