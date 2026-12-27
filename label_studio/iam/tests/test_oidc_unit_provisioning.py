"""OIDC claim→部门 join/demote（Spec §7.2）。"""

from django.test import TestCase
from iam.models import IamClaimRoleMapping, IamIdentityProvider, IamUnitMember
from iam.oidc_provisioning import provision_oidc_user
from iam.tests.utils import set_member
from iam.units import create_unit
from organizations.tests.factories import OrganizationFactory
from users.tests.factories import UserFactory


def _idp(org):
    return IamIdentityProvider.objects.create(
        organization=org, discovery_url='https://x.example.com/w', client_id='c'
    )


class ClaimUnitProvisionTests(TestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.idp = _idp(self.org)
        self.dept_a = create_unit(self.org, '交付部')
        self.dept_b = create_unit(self.org, '研发部')

    def _claim_row(self, value, unit, role='admin'):
        IamClaimRoleMapping.objects.create(
            idp=self.idp, claim_name='groups', claim_value=value, role=role, unit=unit
        )

    def test_login_joins_claimed_unit(self) -> None:
        self._claim_row('dept-a', self.dept_a)
        userinfo = {'email': 'new@example.com', 'groups': ['dept-a']}
        user, created, effect = provision_oidc_user(userinfo, self.idp)
        self.assertTrue(created)
        self.assertTrue(
            IamUnitMember.objects.filter(unit=self.dept_a, user=user, source='oidc').exists()
        )
        self.assertEqual(effect['joined'], ['/交付部'])
        self.assertEqual(effect['removed'], [])

    def test_claim_value_change_demotes_old_unit_and_joins_new(self) -> None:
        self._claim_row('dept-a', self.dept_a)
        self._claim_row('dept-b', self.dept_b)
        user, _, _ = provision_oidc_user({'email': 'u@example.com', 'groups': ['dept-a']}, self.idp)
        user, _, effect = provision_oidc_user({'email': 'u@example.com', 'groups': ['dept-b']}, self.idp)
        self.assertFalse(IamUnitMember.objects.filter(unit=self.dept_a, user=user).exists())
        self.assertTrue(IamUnitMember.objects.filter(unit=self.dept_b, user=user, source='oidc').exists())
        self.assertEqual(effect['removed'], ['/交付部'])
        self.assertEqual(effect['joined'], ['/研发部'])

    def test_missing_claim_name_does_not_remove_units(self) -> None:
        """groups claim 整个缺席（scope 被砍）→ 部门行原样保留（Spec §7.2 防误删）。"""
        self._claim_row('dept-a', self.dept_a)
        user, _, _ = provision_oidc_user({'email': 'u@example.com', 'groups': ['dept-a']}, self.idp)
        user, _, effect = provision_oidc_user({'email': 'u@example.com'}, self.idp)
        self.assertTrue(IamUnitMember.objects.filter(unit=self.dept_a, user=user, source='oidc').exists())
        self.assertEqual(effect['removed'], [])

    def test_manual_and_scim_rows_never_demoted(self) -> None:
        self._claim_row('dept-a', self.dept_a)
        user = UserFactory(email='keep@example.com')
        set_member(user, self.org, role='annotator')
        IamUnitMember.objects.create(unit=self.dept_a, user=user, source='manual')
        provision_oidc_user({'email': 'keep@example.com', 'groups': ['dept-b']}, self.idp)
        self.assertTrue(IamUnitMember.objects.filter(unit=self.dept_a, user=user, source='manual').exists())

    def test_unit_only_row_does_not_affect_role(self) -> None:
        """unit-only 行不参与 role 解析：role 走后续行/默认。"""
        IamClaimRoleMapping.objects.create(
            idp=self.idp, claim_name='groups', claim_value='dept-a', role=None, unit=self.dept_a
        )
        IamClaimRoleMapping.objects.create(
            idp=self.idp, claim_name='groups', claim_value='ls-admins', role='admin', unit=None
        )
        user, _, _ = provision_oidc_user({'email': 'r@example.com', 'groups': ['dept-a']}, self.idp)
        from organizations.models import OrganizationMember

        member = OrganizationMember.objects.get(user=user, organization=self.org)
        self.assertEqual(member.role, 'annotator')  # dept-a 行被跳过，无 role 命中 → default_role
        user2, _, _ = provision_oidc_user({'email': 'r2@example.com', 'groups': ['ls-admins']}, self.idp)
        member2 = OrganizationMember.objects.get(user=user2, organization=self.org)
        self.assertEqual(member2.role, 'admin')
