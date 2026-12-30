"""IdP 管理 API：组织管理员的配置 CRUD（M3 管理界面后端）。"""

from django.urls import reverse
from iam.models import IamClaimRoleMapping, IamIdentityProvider
from iam.roles import Role
from organizations.tests.factories import OrganizationFactory
from projects.tests.factories import ProjectFactory
from rest_framework.test import APITestCase
from users.tests.factories import UserFactory


class IamIdpApiTests(APITestCase):
    def setUp(self):
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        self.annotator = UserFactory(active_organization=self.org)
        from iam.tests.utils import set_member

        set_member(self.annotator, self.org, role=Role.ANNOTATOR)

    def _idp_url(self):
        return reverse('iam:idp-detail', kwargs={'pk': self.org.pk})

    def test_get_returns_null_when_not_configured(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(self._idp_url())
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json())

    def test_put_creates_config(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.put(
            self._idp_url(),
            {
                'discovery_url': 'https://idp.example.com/.well-known/openid-configuration',
                'client_id': 'ls-client',
                'client_secret': 's3cret',
                'default_role': Role.ANNOTATOR,
                'jit_enabled': True,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        idp = IamIdentityProvider.objects.get(organization=self.org)
        self.assertEqual(idp.client_id, 'ls-client')
        self.assertTrue(idp.use_pkce)

    def test_put_updates_existing(self):
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://old.example.com/w', client_id='c'
        )
        self.client.force_authenticate(user=self.admin)
        response = self.client.put(
            self._idp_url(),
            {'discovery_url': 'https://new.example.com/w', 'client_id': 'c2', 'default_role': Role.ANNOTATOR},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        idp = IamIdentityProvider.objects.get(organization=self.org)
        self.assertEqual(idp.discovery_url, 'https://new.example.com/w')

    def test_put_denied_for_annotator(self):
        self.client.force_authenticate(user=self.annotator)
        response = self.client.put(
            self._idp_url(), {'discovery_url': 'https://x.example.com/w', 'client_id': 'c'}, format='json'
        )
        self.assertEqual(response.status_code, 403)

    def test_secret_not_echoed_on_get(self):
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c', client_secret='hidden'
        )
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(self._idp_url())
        body = response.json()
        self.assertNotIn('hidden', str(body))
        self.assertNotIn('client_secret', body)

    def test_claim_mappings_crud(self):
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c'
        )
        self.client.force_authenticate(user=self.admin)
        url = reverse('iam:idp-claims', kwargs={'pk': self.org.pk})
        create = self.client.post(
            url, {'claim_name': 'groups', 'claim_value': 'ls-admins', 'role': Role.ADMIN}, format='json'
        )
        self.assertEqual(create.status_code, 201, create.content[:300])
        row_id = create.json()['id']
        listing = self.client.get(url)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.json()), 1)
        delete = self.client.delete(f'{url}{row_id}/')
        self.assertEqual(delete.status_code, 204)
        self.assertFalse(IamClaimRoleMapping.objects.filter(idp__organization=self.org).exists())

    def test_group_mappings_crud(self):
        from iam.models import IamScimGroupMapping

        project = ProjectFactory(organization=self.org)
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c'
        )
        self.client.force_authenticate(user=self.admin)
        url = reverse('iam:idp-group-mappings', kwargs={'pk': self.org.pk})
        create = self.client.post(url, {'scim_group_display': 'team-a', 'project': project.pk}, format='json')
        self.assertEqual(create.status_code, 201, create.content[:300])
        row_id = create.json()['id']
        self.assertTrue(IamScimGroupMapping.objects.filter(pk=row_id).exists())
        delete = self.client.delete(f'{url}{row_id}/')
        self.assertEqual(delete.status_code, 204)
        self.assertFalse(IamScimGroupMapping.objects.filter(idp__organization=self.org).exists())

    def test_group_mapping_patch_binds_project(self):
        # SCIM 推送先建注册行（映射为空），管理员经 PATCH 绑定项目
        from iam.models import IamScimGroupMapping

        project = ProjectFactory(organization=self.org)
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c'
        )
        idp = IamIdentityProvider.objects.get(organization=self.org)
        row = IamScimGroupMapping.objects.create(idp=idp, scim_group_display='cube-public')
        self.client.force_authenticate(user=self.admin)
        url = reverse('iam:idp-group-mappings', kwargs={'pk': self.org.pk})
        patch = self.client.patch(f'{url}{row.pk}/', {'project': project.pk}, format='json')
        self.assertEqual(patch.status_code, 200, patch.content[:300])
        row.refresh_from_db()
        self.assertEqual(row.project_id, project.pk)

    def test_group_mapping_patch_rejects_both_project_and_unit(self):
        from iam.models import IamScimGroupMapping

        project = ProjectFactory(organization=self.org)
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c'
        )
        idp = IamIdentityProvider.objects.get(organization=self.org)
        row = IamScimGroupMapping.objects.create(idp=idp, scim_group_display='cube-x')
        self.client.force_authenticate(user=self.admin)
        url = reverse('iam:idp-group-mappings', kwargs={'pk': self.org.pk})
        patch = self.client.patch(f'{url}{row.pk}/', {'project': project.pk, 'unit': 1}, format='json')
        self.assertEqual(patch.status_code, 400, patch.content[:300])
