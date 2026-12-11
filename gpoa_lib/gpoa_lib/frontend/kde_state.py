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
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.

"""Machine KDE resource identities and non-destructive file publication."""

from dataclasses import dataclass
import json
import re

from ..applier_result import ItemStatus, RESULT_SUCCESS, RESULT_FAILED
from ..util.kconfig import KConfigDocument, KConfigFile, policy_groups


KDE = 'Software/BaseALT/Policies/KDE'
KDE_LOCKS = 'Software/BaseALT/Policies/KDELocks'


@dataclass(frozen=True)
class KdeTarget:
    filename: str
    section: str
    key: str

    def __post_init__(self):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.\-]*', self.filename):
            raise ValueError('Invalid KDE filename')
        if any(char in self.key for char in '\0\n\r/'):
            raise ValueError('Invalid KDE key')
        KConfigDocument().original(self.groups, self.key)

    @property
    def groups(self):
        return policy_groups(self.section)

    @property
    def lock_name(self):
        return self.filename + '.' + self.section + '.' + self.key

    @property
    def resource(self):
        return 'kde:key:' + json.dumps([self.filename, self.groups, self.key],
                                      ensure_ascii=True, separators=(',', ':'))

    @property
    def lock_resource(self):
        return 'kde:lock:' + self.lock_name

    @property
    def path(self):
        return KDE + '/' + self.filename + '/' + self.section + '/' + self.key

    @property
    def aliases(self):
        return ()

    @property
    def lock_path(self):
        return KDE_LOCKS + '/' + self.lock_name

    @property
    def group_targets(self):
        return tuple(KdeGroup(self.filename, self.groups[:length])
                     for length in range(1, len(self.groups) + 1))

    @classmethod
    def from_path(cls, path):
        path = path.replace('\\', '/').strip('/')
        if not path.casefold().startswith(KDE.casefold() + '/'):
            raise ValueError('Not a KDE value path')
        parts = path[len(KDE) + 1:].split('/')
        if len(parts) != 3:
            raise ValueError('Invalid KDE value path')
        return cls(*parts)


@dataclass(frozen=True)
class KdeGroup:
    filename: str
    groups: tuple

    @property
    def resource(self):
        return 'kde:group:' + json.dumps([self.filename, self.groups], ensure_ascii=True, separators=(',', ':'))


def key_resource(path):
    path = path.replace('\\', '/').strip('/')
    if path.casefold().startswith(KDE_LOCKS.casefold() + '/'):
        label = path[len(KDE_LOCKS) + 1:]
        if not label or '/' in label:
            raise ValueError('Invalid KDE lock path')
        return 'kde:lock:' + label
    return KdeTarget.from_path(path).resource


def assignments(storage, records=None):
    locks = {entry.valuename: entry.data for entry in storage.filter_hklm_entries(KDE_LOCKS + '/%')}
    if any(type(value) not in (int, bool) or value not in (0, 1) for value in locks.values()):
        raise ValueError('KDE locks must be 0 or 1')
    targets = {}
    for entry in storage.filter_hklm_entries(KDE + '/%'):
        path = entry.keyname.rstrip('/') + '/' + entry.valuename
        if path.casefold() == (KDE + '/Plasma/Update').casefold():
            continue  # User wallpaper refresh control, not a Machine file/key.
        target = KdeTarget.from_path(path)
        if target.resource in targets and targets[target.resource][0] != target:
            raise ValueError('Ambiguous KDE resource')
        targets[target.resource] = (target, entry.data, None)
    known = {}
    for target, _, _ in targets.values():
        known.setdefault(target.lock_name, set()).add(target)
    for resource, record in (records or {}).items():
        if resource.startswith(('kde:key:', 'kde:lock:')):
            target = KdeTarget.from_path(record['path'])
            known.setdefault(target.lock_name, set()).add(target)
    for label, locked in locks.items():
        candidates = set(known.get(label, ()))
        # The legacy lock name joins file/group/key with dots. Check real
        # entries as well as policy/state hints; a hint cannot hide ambiguity.
        for index, character in enumerate(label):
            if character != '.':
                continue
            filename = label[:index]
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.\-]*', filename):
                continue
            document = KConfigDocument(KConfigFile.read(filename).content)
            for groups, key in document.keys():
                section = ')('.join(groups)
                if policy_groups(section) != groups:
                    continue
                target = KdeTarget(filename, section, key)
                if target.lock_name == label:
                    candidates.add(target)
        if len(candidates) != 1:
            raise ValueError('KDE lock has no unambiguous existing entry')
        target, = candidates
        targets[target.lock_resource] = (target, None, locked)
    return targets


def observe(target, snapshots):
    from gi.repository import GLib
    if target.filename not in snapshots:
        original = KConfigFile.read(target.filename)
        snapshots[target.filename] = KConfigDocument(original.content)
    lines = snapshots[target.filename].original(target.groups, target.key)
    return GLib.Variant('(ss)', ('gpoa-kde-key-v1', json.dumps(
        {'path': target.path, 'lines': lines}, ensure_ascii=False)))


def observe_group(target, snapshots):
    from gi.repository import GLib
    if target.filename not in snapshots:
        source = KConfigFile.read(target.filename)
        snapshots[target.filename] = KConfigDocument(source.content)
    return GLib.Variant('(ss)', ('gpoa-kde-group-v1', json.dumps({
        'filename': target.filename, 'groups': target.groups,
        'original': snapshots[target.filename].original_group(target.groups)}, ensure_ascii=False)))


def observe_lock(target, snapshots):
    from gi.repository import GLib
    if target.filename not in snapshots:
        source = KConfigFile.read(target.filename)
        snapshots[target.filename] = KConfigDocument(source.content)
    return GLib.Variant('(ss)', ('gpoa-kde-lock-v1', json.dumps({
        'path': target.path, 'original': snapshots[target.filename].lock_state(target.groups, target.key)})))


def original_lock(value, resource):
    if value is None or value.get_type_string() != '(ss)':
        raise ValueError('Invalid KDE lock original type')
    version, payload = value.unpack()
    data = json.loads(payload)
    if version != 'gpoa-kde-lock-v1' or type(data) is not dict or set(data) != {'path', 'original'}:
        raise ValueError('Invalid KDE lock original')
    target = KdeTarget.from_path(data['path'])
    if target.lock_resource != resource:
        raise ValueError('KDE lock original identity mismatch')
    state = data['original']
    if (type(state) is not dict or set(state) != {'present', 'locked'} or
            any(type(value) is not bool for value in state.values()) or
            not state['present'] and state['locked']):
        raise ValueError('Invalid original KDE lock')
    return target, state


def original_group(value, resource):
    if value is None or value.get_type_string() != '(ss)':
        raise ValueError('Invalid KDE group original type')
    version, payload = value.unpack()
    data = json.loads(payload)
    if (version != 'gpoa-kde-group-v1' or type(data) is not dict or
            set(data) != {'filename', 'groups', 'original'} or type(data['groups']) is not list or
            not data['groups'] or any(not isinstance(group, str) or not group for group in data['groups'])):
        raise ValueError('Invalid KDE group original')
    target = KdeGroup(data['filename'], tuple(data['groups']))
    if target.resource != resource:
        raise ValueError('KDE group original identity mismatch')
    KConfigDocument().restore_group(target.groups, data['original'])
    return target, data['original']


def original(value, resource):
    if value is None or value.get_type_string() != '(ss)':
        raise ValueError('Invalid KDE original type')
    version, payload = value.unpack()
    if version != 'gpoa-kde-key-v1':
        raise ValueError('Unsupported KDE original')
    data = json.loads(payload)
    if type(data) is not dict or set(data) != {'path', 'lines'}:
        raise ValueError('Invalid KDE original')
    target = KdeTarget.from_path(data['path'])
    if target.resource != resource:
        raise ValueError('KDE original identity mismatch')
    KConfigDocument().restore(target.groups, target.key, data['lines'])
    return target, data['lines']


def apply_machine(current, restores, group_restores=None):
    by_file = {}
    for resource, (target, state) in (group_restores or {}).items():
        by_file.setdefault(target.filename, []).append((resource, 'restore', target, state, None))
    for resource, (target, lines) in restores.items():
        by_file.setdefault(target.filename, []).append((resource, 'restore', target, lines, None))
    for resource, (target, value, locked) in current.items():
        by_file.setdefault(target.filename, []).append((resource, 'set', target, value, locked))
    items = []
    for filename, operations in sorted(by_file.items()):
        try:
            source = KConfigFile.read(filename)
            document = KConfigDocument(source.content)
            # Recreate an originally present header before restoring keys;
            # remove newly created groups only after their last key is gone.
            ordered = sorted(operations, key=lambda operation: (
                0 if isinstance(operation[2], KdeGroup) and operation[3]['present'] else
                5 if isinstance(operation[2], KdeGroup) else
                3 if operation[0].startswith('kde:lock:') and operation[1] == 'restore' else
                4 if operation[0].startswith('kde:lock:') else
                1 if operation[1] == 'restore' else 2,
                -len(operation[2].groups)))
            for resource, action, target, value, locked in ordered:
                if isinstance(target, KdeGroup):
                    document.restore_group(target.groups, value)
                    continue
                if resource.startswith('kde:lock:'):
                    if action == 'restore':
                        document.restore_lock(target.groups, target.key, value)
                    else:
                        document.set_lock(target.groups, target.key, locked)
                elif action == 'restore':
                    document.restore(target.groups, target.key, value, preserve_lock=True)
                else:
                    document.set(target.groups, target.key, value, locked=locked)
            source.publish(document.to_bytes())
            items.extend(ItemStatus(resource, action, RESULT_SUCCESS) for resource, action, *_ in operations)
        except Exception as exc:
            items.extend(ItemStatus(resource, action, RESULT_FAILED, type(exc).__name__)
                         for resource, action, *_ in operations)
    return items
