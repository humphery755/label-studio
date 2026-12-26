"""IamIdentityProvider / IamClaimRoleMapping 模型基础行为。"""

from django.db import IntegrityError
from django.test import TestCase
from iam.models import IamClaimRoleMapping, IamIdentityProvider
from iam.roles import Role
from organizations.tests.factories import OrganizationFactory


class IamIdentityProviderTests(TestCase):
    def test_one_to_one_with_organization(self) -> None:
        org = OrganizationFactory()
        idp = IamIdentityProvider.objects.create(
            organization=org,
            discovery_url='https://idp.example.com/.well-known/openid-configuration',
            client_id='ls-client',
        )
        self.assertEqual(org.iam_idp.pk, idp.pk)
        self.assertEqual(idp.default_role, Role.ANNOTATOR)
        self.assertTrue(idp.use_pkce)
        self.assertTrue(idp.jit_enabled)
        self.assertEqual(idp.scopes, 'openid profile email')

    def test_duplicate_claim_mapping_rejected(self) -> None:
        org = OrganizationFactory()
        idp = IamIdentityProvider.objects.create(
            organization=org, discovery_url='https://x/.well-known/x', client_id='c'
        )
        IamClaimRoleMapping.objects.create(idp=idp, claim_name='groups', claim_value='ls-admins', role=Role.ADMIN)
        with self.assertRaises(IntegrityError):
            IamClaimRoleMapping.objects.create(
                idp=idp, claim_name='groups', claim_value='ls-admins', role=Role.ANNOTATOR
            )
