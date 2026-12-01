# Copyright (C) 2026 BaseALT Ltd.
# SPDX-License-Identifier: GPL-3.0-or-later

"""One trusted policy publication, including its authority and history."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PolicySnapshot:
    path: Path
    content: object
    data: dict

    @classmethod
    def read(cls, uid=None):
        from .registry_profile import _read_file

        path = Path('/etc/dconf/db/policy' + ('' if uid is None else str(uid)))
        content = _read_file(path, 64 * 1024 * 1024) if path.exists() or path.is_symlink() else None
        return cls.from_content(path, content)

    @classmethod
    def from_content(cls, path, content):
        from .original_state import _table_values
        from .registry_aliases import _table

        values = {} if content is None else _table_values(_table(content))
        data = {}
        for name, value in values.items():
            section, _, key = name.rpartition('/')
            data.setdefault(section, {})[key] = value.unpack()
        return cls(Path(path), content, data)

    def validate(self):
        from .registry_profile import _read_file

        current = (_read_file(self.path, 64 * 1024 * 1024)
                   if self.path.exists() or self.path.is_symlink() else None)
        if current != self.content:
            raise ValueError('Accepted policy changed during application; retry policy')

    def with_gsettings_locks(self, content):
        """Accept only the non-registry locks produced by our own publisher."""
        from .original_state import _table_values
        from .registry_aliases import _table

        def registry_input(binary):
            table = None if binary is None else _table(binary)
            values = {} if table is None else _table_values(table)
            locks = None if table is None else table.get_table('.locks')
            registry_locks = (() if locks is None else tuple(sorted(
                path for path in locks.get_names()
                if path.strip('/').casefold() == 'software' or
                path.strip('/').casefold().startswith('software/'))))
            return {key: value.print_(True) for key, value in values.items()}, registry_locks
        if registry_input(content) != registry_input(self.content):
            raise ValueError('GSettings publication would replace accepted policy inputs')
        return PolicySnapshot(self.path, content, self.data)
