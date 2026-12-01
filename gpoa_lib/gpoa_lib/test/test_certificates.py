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

from base64 import b64decode, b64encode
from datetime import datetime, timedelta, timezone
from hashlib import sha1, sha256
from pathlib import Path
import shutil
import stat
from struct import pack
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import UUID

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from gpoa_lib.storage.resource_state import ResourceStateStore
from gpoa_lib.frontend_plugins.certificates.trust import AnchorStore, BRANCH
from gpoa_lib.frontend_plugins.certificates_applier import (
    create_machine_applier, create_status_checker,
)

WINDOWS_FIXTURE = Path(__file__).parent / 'fixtures' / 'windows-root-ca.pol'
WINDOWS_PIN = 'sha256-ab8d1ce5efa686aa7675999746aace0ab1a63eed439714056723ded73763cad3'
FIXTURE_TIME = datetime(2026, 11, 23, 12, tzinfo=timezone.utc)
WINDOWS_THUMBPRINT = 'DA2A8FF36CCC24A30BCC9C4DBFD01B3D8964AE60'
WINDOWS_KEY = r'Software\Policies\Microsoft\SystemCertificates\Root\Certificates'
MAPPING_KEY = r'Software\BaseALT\Policies\GPUpdate'

try:
    from samba.dcerpc import preg
    from samba.ndr import ndr_pack, ndr_unpack
except ImportError:
    preg = None


def certificate(name, ca=True, *, now=None, issuer_key=None, extension=None):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = now or datetime.now(timezone.utc)
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject)
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
               .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if extension is not None:
        builder = builder.add_extension(extension, critical=False)
    issued = builder.sign(issuer_key or key, hashes.SHA256())
    der = issued.public_bytes(serialization.Encoding.DER)
    return 'sha256-' + sha256(der).hexdigest(), b64encode(der).decode('ascii')


def policy_row(keyname, valuename, data, kind=1):
    return SimpleNamespace(keyname=keyname, valuename=valuename, type=kind, data=data)


def policy_rows(*rows):
    return SimpleNamespace(entries=list(rows))


def windows_blob():
    from gpoa_lib.util.preg import load_preg

    return next(row.data for row in load_preg(str(WINDOWS_FIXTURE)).entries if row.type == 3)


def windows_row(blob, thumbprint=WINDOWS_THUMBPRINT):
    return policy_row(WINDOWS_KEY + '\\' + thumbprint, 'Blob', blob, kind=3)


def with_windows_clock(method):
    return patch('gpoa_lib.frontend_plugins.certificates.trust.datetime',
                 **{'now.return_value': FIXTURE_TIME})(method)


class CertificatesTest(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='gpupdate-ca-test-')
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        outer_parents = set(root.parents)
        lstat = Path.lstat

        def fixture_lstat(path):
            info = lstat(path)
            # Hasher puts fixtures under writable shared directories. Model
            # trusted ancestors only above the private fixture, not within it.
            if path in outer_parents and stat.S_ISDIR(info.st_mode):
                return SimpleNamespace(st_mode=info.st_mode & ~0o022, st_uid=0)
            return info

        patcher = patch.object(Path, 'lstat', new=fixture_lstat)
        self.addCleanup(patcher.stop)
        patcher.start()
        self.anchors = root / 'anchors'
        self.anchors.mkdir()
        self.bundle = root / 'bundle.pem'
        self.bundle.write_bytes(b'')
        self.state = ResourceStateStore(root / 'state')
        self.extract_count = 0
        self.fail_extract = False
        self.store = AnchorStore(self.anchors, root / 'lock', self.bundle, self.extract)

    def extract(self):
        self.extract_count += 1
        if self.fail_extract:
            self.fail_extract = False
            raise RuntimeError('fixture extract failed once')
        self.bundle.write_bytes(b''.join(path.read_bytes() for path in self.anchors.glob('*.crt')))

    def apply(self, entries):
        return create_machine_applier({BRANCH: dict(entries)}, anchors=self.store,
                                      state_store=self.state).apply()

    def assert_applied(self, entries, *, changed=True):
        result = self.apply(entries)
        self.assertEqual(result.status, 'applied', result.to_dict())
        self.assertIs(result.metadata.get('changed'), changed, result.to_dict())

    def windows_snapshot(self, *policies, mapping=1, complete=True, users=()):
        from gpoa_lib import Dconf_registry, StorageAdapter
        from gpoa_lib.storage.dconf_registry import create_dconf_ini_file, load_preg_dconf
        from gpoa_lib.util.preg import load_preg

        db = self.anchors.parent / 'policy'
        with patch.object(Dconf_registry, 'global_registry_dict', {}), \
                patch.object(Dconf_registry, '_dconf_db', {}):
            for index, policy in enumerate(policies, 1):
                origin = SimpleNamespace(name=str(UUID(int=index)), cache_source='example.test')
                if isinstance(policy, Path):
                    policy = load_preg(str(policy))
                hive = 'User' if index in users else 'Machine'
                load_preg_dconf(policy, f'{hive}/Registry.pol', 'Test GPO',
                                'fixture-user' if index in users else None, origin)
            if mapping is not None:
                entry = policy_row(MAPPING_KEY, 'WindowsPoliciesMapping', mapping,
                                   kind=4 if type(mapping) is int else 1)
                load_preg_dconf(policy_rows(entry), 'Machine/Registry.pol',
                                'Mapping GPO', None, None)
            create_dconf_ini_file(db.with_name('policy.d') / 'gpupdate.ini',
                                  Dconf_registry.global_registry_dict, strict=True,
                                  complete_machine=complete)
        return StorageAdapter.from_dconf_path(db).get_dict()

    def apply_snapshot(self, data):
        return create_machine_applier(data, anchors=self.store, state_store=self.state).apply()

    def test_partial_local_snapshot_cannot_withdraw_previously_managed_native_ca(self):
        first, second = certificate('Domain CA'), certificate('Local CA')
        self.assert_applied([first])
        result = create_machine_applier({BRANCH: dict([second])}, anchors=self.store,
            state_store=self.state, allow_removals=False).apply()
        self.assertEqual(result.status, 'applied', result.to_dict())
        self.assertFalse(result.metadata['configuration_ready'])
        self.assertEqual(set(self.anchors.glob('*.crt')),
                         {self.store.path(key) for key, _ in (first, second)})
        self.assert_applied([second])
        self.assertFalse(self.store.path(first[0]).exists())

    def test_completed_ca_withdrawal_is_not_a_packages_prerequisite(self):
        self.assert_applied([certificate('Removed CA')])
        for _ in range(2):
            result = self.apply([])
            self.assertEqual(result.status, 'applied', result.to_dict())
            self.assertIs(result.metadata['configuration_ready'], False)
        self.assertFalse(list(self.anchors.glob('*.crt')))

    def status_snapshot(self, data):
        return create_status_checker(data, anchors=self.store, state_store=self.state).status()

    @unittest.skipUnless(preg is not None and shutil.which('dconf'), 'Samba and dconf are required')
    @with_windows_clock
    def test_windows_gpmc_fixture_installs_exactly_one_anchor(self, _clock):
        data = self.windows_snapshot(WINDOWS_FIXTURE)
        result = self.apply_snapshot(data)
        self.assertEqual(result.status, 'applied', result.to_dict())
        report = self.status_snapshot(data)
        self.assertEqual(report.status, 'compliant', report.to_dict())
        certs = list(self.anchors.glob('*.crt'))
        self.assertEqual(certs, [self.store.path(WINDOWS_PIN)])
        cert = x509.load_pem_x509_certificate(certs[0].read_bytes())
        self.assertEqual('sha256-' + cert.fingerprint(hashes.SHA256()).hex(), WINDOWS_PIN)
        self.assertEqual(self.bundle.read_bytes(), certs[0].read_bytes())

    @unittest.skipUnless(preg is not None and shutil.which('dconf'), 'Samba and dconf are required')
    @with_windows_clock
    def test_windows_requires_an_explicit_machine_dword_and_does_not_gate_alt(self, _clock):
        alt = certificate('Native ALT root', now=FIXTURE_TIME)
        native = policy_rows(policy_row(BRANCH, *alt))
        for flag, expected in ((None, 'applied'), (0, 'applied'), ('1', 'partial'),
                               (2, 'partial')):
            with self.subTest(flag=flag):
                result = self.apply_snapshot(self.windows_snapshot(WINDOWS_FIXTURE, native, mapping=flag))
                self.assertEqual(result.status, expected, result.to_dict())
                self.assertEqual(list(self.anchors.glob('*.crt')), [self.store.path(alt[0])])
        result = self.apply_snapshot(self.windows_snapshot(WINDOWS_FIXTURE, native, users=(1,)))
        self.assertEqual(result.status, 'applied', result.to_dict())
        self.assertFalse(self.store.path(WINDOWS_PIN).exists())

    @unittest.skipUnless(preg is not None and shutil.which('dconf'), 'Samba and dconf are required')
    @with_windows_clock
    def test_windows_withdraws_only_the_last_contribution_and_never_foreign_files(self, _clock):
        native_key, native_value = certificate('Native ALT root', now=FIXTURE_TIME)
        native = policy_rows(policy_row(BRANCH, native_key, native_value))
        foreign = self.anchors / 'foreign.crt'
        foreign.write_bytes(b'unchanged')

        for sources in ((WINDOWS_FIXTURE, WINDOWS_FIXTURE, native), (WINDOWS_FIXTURE, native)):
            result = self.apply_snapshot(self.windows_snapshot(*sources))
            self.assertEqual(result.status, 'applied', result.to_dict())
            self.assertTrue(self.store.path(WINDOWS_PIN).is_file())
        self.assertEqual(self.extract_count, 1)
        windows_pem = self.store.path(WINDOWS_PIN).read_bytes()
        windows_der = x509.load_pem_x509_certificate(windows_pem).public_bytes(serialization.Encoding.DER)
        both_alt_rows = policy_rows(policy_row(BRANCH, native_key, native_value),
                                    policy_row(BRANCH, WINDOWS_PIN, b64encode(windows_der).decode('ascii')))
        self.assertFalse(self.apply_snapshot(self.windows_snapshot(
            WINDOWS_FIXTURE, both_alt_rows, mapping=0)).metadata['changed'])
        self.assertTrue(self.store.path(WINDOWS_PIN).is_file())
        self.assertTrue(self.apply_snapshot(self.windows_snapshot(
            WINDOWS_FIXTURE, native, mapping=None)).metadata['changed'])
        self.assertFalse(self.store.path(WINDOWS_PIN).exists())
        self.assertTrue(self.apply_snapshot(self.windows_snapshot(
            WINDOWS_FIXTURE, native)).metadata['changed'])
        self.assertTrue(self.apply_snapshot(self.windows_snapshot(native)).metadata['changed'])
        self.assertFalse(self.store.path(WINDOWS_PIN).exists())
        self.assertTrue(self.store.path(native_key).is_file())
        self.assertEqual(foreign.read_bytes(), b'unchanged')

    @unittest.skipUnless(preg is not None and shutil.which('dconf'), 'Samba and dconf are required')
    @with_windows_clock
    def test_windows_missing_snapshot_is_not_a_withdrawal_after_restart(self, _clock):
        data = self.windows_snapshot(WINDOWS_FIXTURE)
        self.assertEqual(self.apply_snapshot(data).status, 'applied')
        before = self.bundle.read_bytes(), self.state.path.read_bytes()
        incomplete = self.windows_snapshot(complete=False)
        result = self.apply_snapshot(incomplete)
        self.assertEqual(result.status, 'failed', result.to_dict())
        self.assertIn('snapshot is unavailable', result.error)
        incomplete_with_native = {**incomplete, BRANCH: dict([certificate(
            'ALT in an incomplete snapshot', now=FIXTURE_TIME)])}
        report = self.status_snapshot(incomplete_with_native)
        self.assertEqual(report.status, 'error')
        self.assertIn('snapshot is unavailable', report.metadata['policy_diagnostic'])
        self.assertEqual((self.bundle.read_bytes(), self.state.path.read_bytes()), before)
        self.assertEqual(self.apply_snapshot(self.windows_snapshot()).status, 'applied')
        self.assertFalse(self.store.path(WINDOWS_PIN).exists())
        self.assertFalse(self.status_snapshot(self.windows_snapshot()).metadata['configuration_ready'])
        self.assertNotEqual(self.apply_snapshot(incomplete).status, 'failed')

    @unittest.skipUnless(preg is not None and shutil.which('dconf'), 'Samba and dconf are required')
    @with_windows_clock
    def test_windows_rejects_damaged_blobs_and_does_not_erase_owned_anchors(self, _clock):
        blob = windows_blob()
        native = certificate('Previously configured ALT', now=FIXTURE_TIME)
        self.assert_applied([native])
        before = self.bundle.read_bytes(), self.state.path.read_bytes()
        for entry, detail in (
            (windows_row(blob[:-1]), 'Blob property'),
            (windows_row(blob + b'\x00'), 'truncated'),
            (windows_row(blob, 'a' * 40), 'does not match'),
            (policy_row(WINDOWS_KEY + '\\' + WINDOWS_THUMBPRINT, 'Blob', 'not-binary'), 'REG_BINARY'),
            (windows_row(pack('<III', 9, 1, 2) + b'\x30\x00' + blob), 'unsupported Windows certificate property'),
        ):
            with self.subTest(detail=detail):
                data = self.windows_snapshot(policy_rows(entry))
                result = self.apply_snapshot(data)
                self.assertEqual(result.status, 'partial', result.to_dict())
                self.assertIn(detail, result.metadata['policy_diagnostic'])
                self.assertEqual(self.status_snapshot(data).status, 'error')
                self.assertFalse(self.store.path(WINDOWS_PIN).exists())
                self.assertEqual((self.bundle.read_bytes(), self.state.path.read_bytes()), before)

    @unittest.skipUnless(preg is not None and shutil.which('dconf'), 'Samba and dconf are required')
    @with_windows_clock
    def test_windows_does_not_ignore_a_separate_distrust_policy(self, _clock):
        distrust = policy_row(WINDOWS_KEY.replace(r'Root\Certificates', r'Disallowed\Certificates')
                              + '\\' + WINDOWS_THUMBPRINT, 'Blob', windows_blob(), kind=3)
        result = self.apply_snapshot(self.windows_snapshot(WINDOWS_FIXTURE, policy_rows(distrust)))
        self.assertEqual(result.status, 'partial', result.to_dict())
        self.assertIn('Windows trust restrictions', result.metadata['policy_diagnostic'])
        self.assertFalse(list(self.anchors.glob('*.crt')))

    @unittest.skipUnless(preg is not None and shutil.which('dconf'), 'Samba and dconf are required')
    @with_windows_clock
    def test_windows_checks_each_gpo_before_sharing_an_anchor(self, _clock):
        restricted = pack('<III', 9, 1, 2) + b'\x30\x00' + windows_blob()
        data = self.windows_snapshot(WINDOWS_FIXTURE, policy_rows(windows_row(restricted)))
        result = self.apply_snapshot(data)
        self.assertEqual(result.status, 'partial', result.to_dict())
        self.assertIn('unsupported Windows certificate property', result.metadata['policy_diagnostic'])
        self.assertFalse(self.store.path(WINDOWS_PIN).exists())

    @unittest.skipUnless(preg is not None and shutil.which('dconf'), 'Samba and dconf are required')
    @with_windows_clock
    def test_windows_rejects_leaf_non_self_signed_and_usage_limited_certificates(self, _clock):
        for options, detail in (({'ca': False}, 'not a CA'),
                                ({'issuer_key': ec.generate_private_key(ec.SECP256R1())}, 'self-signed'),
                                ({'extension': x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH])},
                                 'unsupported trust constraints')):
            with self.subTest(detail=detail):
                _, encoded = certificate('Windows fixture', now=FIXTURE_TIME, **options)
                der = b64decode(encoded)
                row = windows_row(pack('<III', 0x20, 1, len(der)) + der, sha1(der).hexdigest())
                result = self.apply_snapshot(self.windows_snapshot(policy_rows(row)))
                self.assertEqual(result.status, 'partial', result.to_dict())
                self.assertIn(detail, result.metadata['policy_diagnostic'])
                self.assertFalse(list(self.anchors.glob('*.crt')))

    def test_disjoint_and_shared_policy_membership_and_read_only_status(self):
        first, second = certificate('First CA'), certificate('Second CA')
        self.assert_applied([first, second, first])
        self.assert_applied([first, second], changed=False)
        report = create_status_checker({BRANCH: dict([first, second])}, anchors=self.store,
                                       state_store=self.state).status()
        self.assertEqual(report.status, 'compliant')
        self.assertEqual(self.extract_count, 1)
        self.assert_applied([first])
        self.assertEqual(len(list(self.anchors.glob('*.crt'))), 1)
        self.assert_applied([])
        self.assertFalse(list(self.anchors.glob('*.crt')))
        self.assert_applied([], changed=False)

    def test_bad_pin_or_leaf_preserves_previously_configured_ca(self):
        first, second = certificate('First CA'), certificate('Second CA')
        self.assert_applied([first])
        baseline = self.bundle.read_bytes()
        for entry in ((first[0], second[1]), certificate('Leaf', ca=False)):
            result = self.apply([entry])
            self.assertEqual(result.status, 'partial', result.to_dict())
            self.assertEqual(result.skipped_count, 1)
            self.assertTrue(result.metadata['optional_policy_skips'])
            self.assertEqual(self.bundle.read_bytes(), baseline)
        self.assertEqual(self.extract_count, 1)

    def test_invalid_row_does_not_block_valid_anchors_or_remove_old_anchors(self):
        old = certificate('Previously managed CA')
        first, second = certificate('New CA 1'), certificate('New CA 2')
        self.assert_applied([old])
        result = self.apply([first, ('invalid-name-fixture', 'invalid-value-fixture'), second])
        self.assertEqual(result.status, 'partial', result.to_dict())
        self.assertEqual(result.skipped_count, 1)
        self.assertTrue(result.metadata['changed'])
        self.assertFalse(result.metadata['configuration_ready'])
        self.assertIn('CA row 2: invalid name', result.metadata['policy_diagnostic'])
        self.assertEqual(set(self.anchors.glob('*.crt')),
                         {self.store.path(key) for key, _ in (old, first, second)})
        self.assert_applied([first, second])
        self.assertFalse(self.store.path(old[0]).exists())

    def test_invalid_winning_projection_does_not_hide_valid_ca_contributions(self):
        from gpoa_lib.frontend_plugins.certificates.trust import (
            MANIFEST_BRANCH, MANIFEST_VALUE, RECORD_BRANCH, RECORD_VALUE,
        )
        first, second = certificate('Lower CA'), certificate('Independent CA')
        bad = (first[0], 'invalid-base64')
        origin = 'gpo-' + 'a' * 64 + '-' + str(UUID(int=1))
        data = {
            MANIFEST_BRANCH: {MANIFEST_VALUE: ['1', 'local', origin]},
            RECORD_BRANCH + '/local': {RECORD_VALUE: ['1', *first, *second]},
            RECORD_BRANCH + '/' + origin: {RECORD_VALUE: ['1', *bad]},
            BRANCH: dict([bad, second]),
        }
        result = self.apply_snapshot(data)
        self.assertEqual(result.status, 'partial', result.to_dict())
        self.assertEqual(result.skipped_count, 1)
        self.assertEqual(set(self.anchors.glob('*.crt')),
                         {self.store.path(key) for key, _ in (first, second)})
        data[BRANCH][first[0]] = 'different-invalid-row'
        self.assertEqual(self.apply_snapshot(data).status, 'failed')
        del data[BRANCH][first[0]]
        self.assertEqual(self.apply_snapshot(data).status, 'failed')

    def test_unexplained_case_variant_in_the_flat_ca_projection_is_an_error(self):
        from gpoa_lib.frontend_plugins.certificates.trust import (
            MANIFEST_BRANCH, MANIFEST_VALUE, RECORD_BRANCH, RECORD_VALUE,
        )
        row = certificate('Valid native CA')
        self.assert_applied([row])
        before = self.bundle.read_bytes(), self.state.path.read_bytes()
        data = {MANIFEST_BRANCH: {MANIFEST_VALUE: ['1', 'local']},
                RECORD_BRANCH + '/local': {RECORD_VALUE: ['1', *row]},
                BRANCH: {row[0]: row[1], row[0].upper(): 'unexplained-invalid-value'}}
        result = self.apply_snapshot(data)
        self.assertEqual(result.status, 'failed', result.to_dict())
        self.assertEqual(before, (self.bundle.read_bytes(), self.state.path.read_bytes()))

    @unittest.skipUnless(preg is not None and shutil.which('dconf'), 'Samba and dconf are required')
    @with_windows_clock
    def test_scoped_windows_transport_does_not_discard_malformed_effective_fields(self, _clock):
        from gpoa_lib import StorageAdapter
        from gpoa_lib.storage.managed_scope import with_assignment_manifest
        from gpoa_lib.storage.registry_profile import RegistryProfileView
        from gpoa_lib.storage.windows_ca_policy import WINDOWS_CA_TRANSPORT
        self.assertEqual(self.apply_snapshot(self.windows_snapshot(WINDOWS_FIXTURE)).status, 'applied')
        accepted = self.windows_snapshot()
        before = self.bundle.read_bytes(), self.state.path.read_bytes()
        for extra in ({WINDOWS_CA_TRANSPORT: {'Unexpected': 'value'}},
                      {WINDOWS_CA_TRANSPORT + '/Unexpected': {'Snapshot': ['1', '1']}}):
            effective = {path: dict(fields) for path, fields in accepted.items()}
            for path, fields in extra.items():
                effective.setdefault(path, {}).update(fields)
            class Profile(RegistryProfileView):
                @staticmethod
                def _read(uid, **options):
                    return effective
            view = Profile(StorageAdapter(data=accepted), managed=with_assignment_manifest(accepted))
            self.assertEqual(self.apply_snapshot(view.get_policy_data()).status, 'failed')
            self.assertEqual(before, (self.bundle.read_bytes(), self.state.path.read_bytes()))

    @unittest.skipUnless(preg is not None and shutil.which('dconf'), 'Samba and dconf are required')
    @with_windows_clock
    def test_rejected_native_row_does_not_bypass_missing_windows_snapshot(self, _clock):
        self.assertEqual(self.apply_snapshot(self.windows_snapshot(WINDOWS_FIXTURE)).status, 'applied')
        before = self.bundle.read_bytes(), self.state.path.read_bytes()
        result = self.apply_snapshot({BRANCH: {'invalid': 'invalid'}})
        self.assertEqual(result.status, 'failed', result.to_dict())
        self.assertEqual(before, (self.bundle.read_bytes(), self.state.path.read_bytes()))

    @unittest.skipUnless(preg is not None and shutil.which('dconf'), 'Samba and dconf are required')
    def test_binary_policy_validates_each_gpo_before_deduplication(self):
        from gpoa_lib import Dconf_registry, StorageAdapter, StorageWriter
        from gpoa_lib.storage.dconf_registry import load_preg_dconf
        from gpoa_lib.storage.registry_profile import RegistryProfileView
        from gpoa_lib.frontend_plugins.certificates.trust import MANIFEST_BRANCH, RECORD_BRANCH

        def snapshot(*contributions):
            db = self.anchors.parent / 'policy'
            with patch.object(Dconf_registry, 'global_registry_dict', {}):
                for index, rows in contributions:
                    entries = []
                    for name, text in [('**delvals.', ' '), *rows]:
                        entry = preg.entry()
                        entry.keyname = BRANCH.replace('/', '\\')
                        entry.valuename, entry.type, entry.data = name, 1, text
                        entries.append(entry)
                    policy = preg.file()
                    policy.entries, policy.num_entries = entries, len(entries)
                    origin = SimpleNamespace(name=str(UUID(int=index)), cache_source='example.test')
                    load_preg_dconf(ndr_unpack(preg.file, ndr_pack(policy)), 'Registry.pol',
                                    'Same GPO display name', None, origin)
                StorageWriter(db_path=db).clear().write(Dconf_registry.global_registry_dict).compile()
            return StorageAdapter.from_dconf_path(db).get_dict()

        def apply(data):
            return create_machine_applier(data, anchors=self.store, state_store=self.state).apply()

        first, second = certificate('First CA'), certificate('Second CA')
        self.assert_applied([first])  # Upgrade from the legacy flat snapshot.
        data = snapshot((1, [first]), (2, [first]))
        self.assertEqual(sum(path.startswith(RECORD_BRANCH + '/') for path in data), 2)
        result = apply(data)
        self.assertEqual(result.status, 'applied', result.to_dict())
        self.assertFalse(result.metadata['changed'])
        self.assertFalse(apply(snapshot((2, [first]))).metadata['changed'])

        before = self.bundle.read_bytes(), self.state.path.read_bytes()
        for ending in ('\n', '\r\n'):
            with self.subTest(ending=repr(ending)):
                pasted = (first[0], first[1] + ending)
                result = apply(snapshot((1, [pasted]), (2, [first])))
                self.assertEqual(result.status, 'applied', result.to_dict())
                self.assertFalse(result.metadata['changed'])
                self.assertEqual(before, (self.bundle.read_bytes(), self.state.path.read_bytes()))

        bad = snapshot((1, [(first[0], second[1])]), (2, [first]))
        self.assertEqual(bad[BRANCH], dict([first]))  # Legacy projection masked the invalid GPO.
        report = create_status_checker(bad, anchors=self.store, state_store=self.state).status()
        self.assertFalse(report.metadata['configuration_ready'])
        missing_origin = dict(data)
        del missing_origin[next(path for path in data if path.startswith(RECORD_BRANCH + '/'))]
        profile = RegistryProfileView.__new__(RegistryProfileView)
        filtered = profile._plugin_snapshot(data, {BRANCH: data[BRANCH]})
        wrapped = (first[0], first[1][:16] + '\n' + first[1][16:])
        for selected in (bad, snapshot((1, [wrapped]), (2, [first])), snapshot((1, [wrapped]))):
            result = apply(selected)
            self.assertEqual(result.status, 'partial', result.to_dict())
            self.assertFalse(result.metadata['changed'])
            self.assertEqual(before, (self.bundle.read_bytes(), self.state.path.read_bytes()))
        for selected in (missing_origin, filtered,
                         {path: values for path, values in data.items() if path != BRANCH},
                         {path: values for path, values in data.items() if path != MANIFEST_BRANCH}):
            self.assertEqual(apply(selected).status, 'failed')
            self.assertEqual(before, (self.bundle.read_bytes(), self.state.path.read_bytes()))

        invalid_name, invalid_value = 'bad-name-fixture', 'bad-base64-fixture'
        third = certificate('Third CA')
        malformed = snapshot((1, [second, (invalid_name, invalid_value), third]))
        result = apply(malformed)
        self.assertEqual(result.status, 'partial', result.to_dict())
        self.assertEqual(result.skipped_count, 1)
        report = create_status_checker(malformed, anchors=self.store, state_store=self.state).status()
        self.assertEqual(report.status, 'error')
        for response in (result, report):
            detail = response.metadata['policy_diagnostic']
            self.assertIn(f'GPO {UUID(int=1)}: CA row 2: invalid name', detail)
            self.assertIn('64 hexadecimal digits', detail)
            self.assertNotIn(invalid_name, detail)
            self.assertNotIn(invalid_value, detail)
        self.assertIn('CA removals deferred', result.metadata['policy_diagnostic'])
        self.assertEqual(set(self.anchors.glob('*.crt')),
                         {self.store.path(key) for key, _ in (first, second, third)})

        # An incomplete projection must not look like a harmless bad row.
        incomplete = {path: values for path, values in malformed.items() if path != BRANCH}
        before = self.bundle.read_bytes(), self.state.path.read_bytes()
        self.assertEqual(apply(incomplete).status, 'failed')
        self.assertEqual(before, (self.bundle.read_bytes(), self.state.path.read_bytes()))

        self.assertEqual(apply(snapshot((2, []))).status, 'applied')
        self.assertFalse(list(self.anchors.glob('*.crt')))

    def test_extract_failure_restores_previous_anchor_set(self):
        first, second = certificate('First CA'), certificate('Second CA')
        self.assert_applied([first])
        baseline = self.bundle.read_bytes()
        self.fail_extract = True
        self.assertEqual(self.apply([second]).status, 'failed')
        self.assertEqual(self.bundle.read_bytes(), baseline)
        self.assertEqual(len(list(self.anchors.glob('*.crt'))), 1)
        self.assert_applied([first], changed=False)

    def test_extraction_failure_with_skipped_row_is_not_an_optional_warning(self):
        first, second = certificate('First CA'), certificate('Second CA')
        self.assert_applied([first])
        before = self.bundle.read_bytes(), self.state.path.read_bytes()
        self.fail_extract = True
        result = self.apply([second, ('bad-row', 'bad-value')])
        self.assertEqual(result.status, 'failed', result.to_dict())
        self.assertNotIn('optional_policy_skips', result.metadata)
        self.assertEqual(before, (self.bundle.read_bytes(), self.state.path.read_bytes()))
        self.assertFalse(self.store.path(second[0]).exists())

    def test_two_interruptions_recover_full_anchor_sets(self):
        class Interrupted(BaseException):
            pass

        first = [certificate(f'First {index}') for index in range(32)]
        second = [certificate(f'Second {index}') for index in range(32)]
        third = [certificate('Third CA')]
        self.assert_applied(first)
        replace = self.store.replace

        def interrupt_on_removal(key, current, desired):
            if desired is None:
                raise Interrupted()
            replace(key, current, desired)

        with patch.object(self.store, 'replace', side_effect=interrupt_on_removal):
            with self.assertRaises(Interrupted):
                self.apply(second)
            self.assertEqual(len(list(self.anchors.glob('*.crt'))), 64)
            with self.assertRaises(Interrupted):
                self.apply(third)
            self.assertEqual(len(list(self.anchors.glob('*.crt'))), 64)
        self.fail_extract = True
        self.assertEqual(self.apply(third).status, 'failed')
        self.assertEqual(len(list(self.anchors.glob('*.crt'))), 64)
        self.assert_applied(third)
        self.assertEqual(list(self.anchors.glob('*.crt')), [self.store.path(third[0][0])])
        self.assert_applied([])

    def test_foreign_anchor_and_manually_changed_managed_anchor_are_not_deleted(self):
        first = certificate('First CA')
        foreign = self.anchors / 'administrator.crt'
        foreign.write_bytes(b'foreign fixture')
        self.assert_applied([first])
        managed = next(p for p in self.anchors.glob('*.crt') if p != foreign)
        managed.write_bytes(b'manual change')
        self.assertEqual(self.apply([]).status, 'failed')
        self.assertEqual(managed.read_bytes(), b'manual change')
        self.assertEqual(foreign.read_bytes(), b'foreign fixture')

    def test_writable_anchor_directory_is_rejected(self):
        self.anchors.chmod(0o777)
        result = self.apply([certificate('First CA')])
        self.assertEqual(result.status, 'failed', result.to_dict())
        self.assertEqual(result.error, 'Untrusted CA file or directory')
        self.assertFalse(list(self.anchors.iterdir()))
        self.assertEqual(self.extract_count, 0)
