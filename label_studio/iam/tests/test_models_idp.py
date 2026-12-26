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


class IamScimGroupMappingTests(TestCase):
    def setUp(self):
        from organizations.tests.factories import OrganizationFactory
        from projects.tests.factories import ProjectFactory

        self.org = OrganizationFactory()
        self.other_org = OrganizationFactory()
        self.project = ProjectFactory(organization=self.org)
        self.idp = IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c'
        )
        self.other_idp = IamIdentityProvider.objects.create(
            organization=self.other_org, discovery_url='https://y.example.com/w', client_id='c'
        )
        self.mapping_kwargs = {'scim_group_display': 'team-a', 'project': self.project}

    def test_create_mapping(self):
        from iam.models import IamScimGroupMapping

        mapping = IamScimGroupMapping.objects.create(idp=self.idp, **self.mapping_kwargs)
        self.assertEqual(mapping.idp, self.idp)
        self.assertEqual(mapping.scim_group_display, 'team-a')

    def test_duplicate_display_within_idp_rejected(self):
        from iam.models import IamScimGroupMapping

        IamScimGroupMapping.objects.create(idp=self.idp, **self.mapping_kwargs)
        with self.assertRaises(IntegrityError):
            IamScimGroupMapping.objects.create(idp=self.idp, **self.mapping_kwargs)

    def test_same_display_across_idps_allowed(self):
        from iam.models import IamScimGroupMapping

        from projects.tests.factories import ProjectFactory

        IamScimGroupMapping.objects.create(idp=self.idp, **self.mapping_kwargs)
        other_project = ProjectFactory(organization=self.other_org)
        IamScimGroupMapping.objects.create(idp=self.other_idp, scim_group_display='team-a', project=other_project)
