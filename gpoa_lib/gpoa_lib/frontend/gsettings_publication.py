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

"""Validate both Machine GSettings outputs before replacing live files."""

from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..storage.policy_publication import _read, prepare_policy_fragment
from ..util.atomic_files import publish_files


class GSettingsPublicationError(RuntimeError):
    """Keep backend details separate from a safe, stage-specific diagnostic."""

    def __init__(self, error, diagnostic):
        super().__init__(str(error))
        self.diagnostic = diagnostic


def _compile_schemas(override, old_override, content, expected, *, preserve_legacy_override=False):
    with TemporaryDirectory(prefix='gpupdate-schemas-') as temporary:
        stage = Path(temporary)
        has_schemas = False
        for source in override.parent.iterdir():
            if (source == override or source == old_override and not preserve_legacy_override or
                    not source.name.endswith(('.gschema.xml', '.gschema.override'))):
                continue
            data = _read(source)
            if data is None:
                raise RuntimeError('GSettings schema source disappeared during compilation')
            expected[source] = data
            (stage / source.name).write_bytes(data)
            has_schemas |= source.name.endswith('.gschema.xml')
        if not has_schemas and not content:
            return None  # A headless installation may have no schemas at all.
        (stage / override.name).write_bytes(content)
        result = subprocess.run(['/usr/bin/glib-compile-schemas', '--strict', str(stage)],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        if result.returncode or result.stderr:
            raise RuntimeError('GSettings schema compilation failed or reported diagnostics')
        return (stage / 'gschemas.compiled').read_bytes()


def _validate_locks(content):
    # dconf compile silently ignores malformed lock paths.
    for line in content.decode('utf-8').split('\n'):
        if not line or line.startswith('#'):
            continue
        if not line.startswith('/') or '//' in line or any(ord(char) < 32 for char in line):
            raise ValueError('Invalid Machine GSettings lock path')


def publish_gsettings(override, old_override, locks, files, expected, *, preserve_legacy_override=False,
                      policy_snapshot=None):
    expected = dict(expected)
    changes = {path: data for path, data in files.items() if expected[path] != data}
    database_files = {}
    if locks in changes:
        try:
            _validate_locks(files[locks])
            database_files, sources = prepare_policy_fragment(locks, files[locks], expected[locks])
        except Exception as exc:
            raise GSettingsPublicationError(exc, 'Machine GSettings lock compilation failed; '
                                                'live files were not changed') from exc
        expected.update(sources)
        changes.pop(locks)

    compiled = override.with_name('gschemas.compiled')
    expected[old_override] = _read(old_override)
    expected[compiled] = _read(compiled)
    if (override in changes or expected[old_override] is not None or expected[compiled] is None or
            compiled.stat().st_mtime_ns < override.stat().st_mtime_ns):
        try:
            binary = _compile_schemas(override, old_override, files[override], expected,
                                      preserve_legacy_override=preserve_legacy_override)
        except Exception as exc:
            raise GSettingsPublicationError(exc, 'Machine GSettings schema compilation failed; '
                                                'live files were not changed') from exc
        if expected[old_override] is not None and not preserve_legacy_override:
            changes[old_override] = None
        if binary is not None:
            database_files[compiled] = binary

    # The dconf publisher uses the same lock, even though the schema directory
    # itself is on a different subtree. Both compilers ran before any write.
    try:
        updated = policy_snapshot
        if policy_snapshot is not None:
            policy_snapshot.validate()
            if policy_snapshot.path in database_files:
                if expected[policy_snapshot.path] != policy_snapshot.content:
                    raise ValueError('Accepted policy changed before GSettings compilation')
                updated = policy_snapshot.with_gsettings_locks(database_files[policy_snapshot.path])
        publish_files(changes | database_files, expected=expected, preserve_times=False,
                      lock_directory=locks.parents[2])
        return updated
    except Exception as exc:
        raise GSettingsPublicationError(exc, 'Machine GSettings publication failed') from exc
