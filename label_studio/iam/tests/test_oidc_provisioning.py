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
