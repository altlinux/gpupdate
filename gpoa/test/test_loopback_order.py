import unittest
from types import SimpleNamespace
from unittest.mock import patch
from backend.samba_backend import effective_user_gpts, samba_backend


class LoopbackOrderTests(unittest.TestCase):
    def test_equal_guids_in_different_domains_remain_distinct_after_acquisition(self):
        back = samba_backend.__new__(samba_backend)
        back._is_machine, back.username, back.sid = False, 'fixture', 'fixture-sid'
        back.strict_policy_retrieval = True
        def acquire(domain, server, version):
            policy = SimpleNamespace(name='shared-guid', display_name='same name', version=version,
                file_sys_path=('//' + server + '/sysvol/' + domain + '/Policies/shared-guid').replace('/', chr(92)))
            back.sambacreds = SimpleNamespace(update_gpos=lambda *args, **kwargs: [policy],
                strict_gpt_path=lambda row: '/cache/' + server + '/' + domain + '/' + str(version))
            with patch('backend.samba_backend.Dconf_registry.get_info', return_value='machine.test'), \
                    patch('backend.samba_backend.gpt', side_effect=lambda path, user, info:
                       SimpleNamespace(path=path, gpo_info=info, set_name=lambda name: None)):
                return back._get_gpts('fixture')[0]
        user = acquire('trusted.test', 'trusted-dc', 1)
        computer = acquire('machine.test', 'machine-dc', 2)
        self.assertEqual(effective_user_gpts([user], [computer], 1), [user, computer])
        replica = acquire('machine.test', 'second-dc', 2)
        self.assertEqual(effective_user_gpts([computer], [replica], 1), [replica])
        newer = acquire('machine.test', 'second-dc', 3)
        with self.assertRaisesRegex(ValueError, 'Conflicting GPO versions'):
            effective_user_gpts([computer], [newer], 1)

    def test_shared_policy_keeps_later_precedence_without_duplicate_actions(self):
        a = SimpleNamespace(path='A', value=1)
        b = SimpleNamespace(path='B', value=2)
        for mode, expected in ((0, [a, b]), (1, [b, a]), (2, [a])):
            chain = effective_user_gpts([a, b], [a], mode)
            self.assertEqual(chain, expected)
            self.assertEqual(chain[-1].value, 2 if mode == 0 else 1)
            self.assertEqual(len(chain), len({p.path for p in chain}))

    def test_disjoint_chains_keep_normal_loopback_order(self):
        a, b = SimpleNamespace(path='A'), SimpleNamespace(path='B')
        self.assertEqual(effective_user_gpts([a], [b], 1), [a, b])
        self.assertEqual(effective_user_gpts([a], [b], 2), [b])

    def test_same_gpo_with_conflicting_versions_is_not_merged(self):
        def policy(path, version):
            return SimpleNamespace(path=path, gpo_info=SimpleNamespace(
                name='shared-guid', cache_source='example.test', version=version))
        with self.assertRaisesRegex(ValueError, 'Conflicting GPO versions'):
            effective_user_gpts([policy('v2', 2)], [policy('v1', 1)], 1)
        user, computer = policy('copy-a', 2), policy('copy-b', 2)
        self.assertEqual(effective_user_gpts([user], [computer], 1), [computer])
