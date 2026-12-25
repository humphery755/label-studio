"""claim→role：命中 admin / 列表成员命中 / 无命中落 default / pk 序优先。"""

from django.test import TestCase

from iam.models import IamClaimRoleMapping, IamIdentityProvider
from iam.oidc_provisioning import resolve_role
from iam.roles import Role
from organizations.tests.factories import OrganizationFactory


class ResolveRoleTests(TestCase):
    def setUp(self):
        self.idp = IamIdentityProvider.objects.create(
            organization=OrganizationFactory(), discovery_url='https://x/x', client_id='c'
        )

    def test_no_mapping_falls_back_to_default(self):
        self.assertEqual(resolve_role(self.idp, {'groups': ['x']}), Role.ANNOTATOR)

    def test_scalar_claim_match(self):
        IamClaimRoleMapping.objects.create(idp=self.idp, claim_name='role', claim_value='admin', role=Role.ADMIN)
        self.assertEqual(resolve_role(self.idp, {'role': 'admin'}), Role.ADMIN)

    def test_list_claim_member_match(self):
        IamClaimRoleMapping.objects.create(
            idp=self.idp, claim_name='groups', claim_value='ls-admins', role=Role.ADMIN
        )
        self.assertEqual(resolve_role(self.idp, {'groups': ['devs', 'ls-admins']}), Role.ADMIN)

    def test_multiple_matches_take_first_by_pk(self):
        first = IamClaimRoleMapping.objects.create(
            idp=self.idp, claim_name='groups', claim_value='a', role=Role.ADMIN
        )
        IamClaimRoleMapping.objects.create(idp=self.idp, claim_name='groups', claim_value='b', role=Role.ANNOTATOR)
        self.assertEqual(resolve_role(self.idp, {'groups': ['a', 'b']}), first.role)

    def test_claim_absent_is_no_match(self):
        IamClaimRoleMapping.objects.create(idp=self.idp, claim_name='groups', claim_value='x', role=Role.ADMIN)
        self.assertEqual(resolve_role(self.idp, {}), Role.ANNOTATOR)


class ProvisionOidUserTests(TestCase):
    """JIT 建号：复用/新建/拒绝路径 + active_organization 语义（spec §5.2）。"""

    def setUp(self):
        from users.tests.factories import UserFactory

        self.org = OrganizationFactory()
        self.idp = IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x/x', client_id='c'
        )
        self.existing = UserFactory(email='known@example.com')

    def _provision(self, email):
        from iam.oidc_provisioning import provision_oidc_user

        return provision_oidc_user({'sub': 'idp-sub-1', 'email': email}, self.idp)

    def test_creates_user_with_membership_and_active_org(self):
        from organizations.models import OrganizationMember

        user, created = self._provision('new@example.com')
        self.assertTrue(created)
        member = OrganizationMember.objects.get(user=user, organization=self.org)
        self.assertEqual(member.role, Role.ANNOTATOR)
        self.assertEqual(member.role_source, 'oidc')
        self.assertIsNotNone(member.approved_at)
        user.refresh_from_db()
        self.assertEqual(user.active_organization_id, self.org.pk)
        self.assertFalse(user.has_usable_password())

    def test_reuses_existing_user_by_email(self):
        from organizations.models import OrganizationMember

        user, created = self._provision('known@example.com')
        self.assertFalse(created)
        self.assertEqual(user.pk, self.existing.pk)
        self.assertTrue(OrganizationMember.objects.filter(user=self.existing, organization=self.org).exists())

    def test_no_email_denied(self):
        from iam.oidc_provisioning import ProvisioningDenied

        with self.assertRaises(ProvisioningDenied) as ctx:
            self._provision(None)
        self.assertEqual(ctx.exception.reason, 'no_email')

    def test_jit_disabled_unknown_user_denied(self):
        from iam.oidc_provisioning import ProvisioningDenied

        self.idp.jit_enabled = False
        self.idp.save(update_fields=['jit_enabled'])
        with self.assertRaises(ProvisioningDenied) as ctx:
            self._provision('stranger@example.com')
        self.assertEqual(ctx.exception.reason, 'jit_disabled')

    def test_jit_disabled_known_user_still_allowed(self):
        self.idp.jit_enabled = False
        self.idp.save(update_fields=['jit_enabled'])
        user, created = self._provision('known@example.com')
        self.assertFalse(created)

    def test_existing_active_org_not_overwritten(self):
        from iam.tests.utils import set_member
        from organizations.tests.factories import OrganizationFactory as OrgF

        other = OrgF()
        set_member(self.existing, other, role=Role.ANNOTATOR)
        self.existing.active_organization = other
        self.existing.save(update_fields=['active_organization'])
        user, _ = self._provision('known@example.com')
        user.refresh_from_db()
        self.assertEqual(user.active_organization_id, other.pk)

    def test_admin_claim_maps_to_admin_role(self):
        from organizations.models import OrganizationMember

        from iam.oidc_provisioning import provision_oidc_user

        IamClaimRoleMapping.objects.create(idp=self.idp, claim_name='groups', claim_value='ls-admins', role=Role.ADMIN)
        user, _ = provision_oidc_user(
            {'sub': 'idp-sub-1', 'email': 'boss@example.com', 'groups': ['ls-admins']}, self.idp
        )
        member = OrganizationMember.objects.get(user=user, organization=self.org)
        self.assertEqual(member.role, Role.ADMIN)
