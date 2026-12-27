"""IdpClaims/IdpGroups API 的 unit 目标扩展（Spec §8 末段）。"""

from django.urls import reverse
from iam.models import IamClaimRoleMapping, IamIdentityProvider, IamScimGroupMapping
from iam.tests.utils import set_member
from iam.units import create_unit
from organizations.tests.factories import OrganizationFactory
from projects.tests.factories import ProjectFactory
from rest_framework.test import APITestCase
from users.tests.factories import UserFactory


class IdpClaimUnitApiTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role='admin')
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c'
        )
        self.unit = create_unit(self.org, '交付部')
        self.client.force_authenticate(user=self.admin)

    def _url(self):
        return reverse('iam:idp-claims', kwargs={'pk': self.org.pk})

    def test_claim_with_unit_created_and_listed(self) -> None:
        created = self.client.post(
            self._url(),
            {'claim_name': 'groups', 'claim_value': 'dept-a', 'unit': self.unit.pk},
            format='json',
        )
        self.assertEqual(created.status_code, 201, created.content[:300])
        self.assertEqual(created.json()['unit'], self.unit.pk)
        self.assertEqual(created.json()['unit_path'], '/交付部')
        listing = self.client.get(self._url()).json()
        self.assertEqual(listing[0]['unit_path'], '/交付部')

    def test_claim_role_and_unit_both_empty_rejected(self) -> None:
        response = self.client.post(
            self._url(), {'claim_name': 'groups', 'claim_value': 'x'}, format='json'
        )
        self.assertEqual(response.status_code, 400, response.content[:300])

    def test_claim_unit_cross_org_rejected(self) -> None:
        other_org = OrganizationFactory()
        foreign_unit = create_unit(other_org, '他组')
        response = self.client.post(
            self._url(),
            {'claim_name': 'groups', 'claim_value': 'x', 'unit': foreign_unit.pk},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.content[:300])


class IdpGroupUnitApiTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role='admin')
        IamIdentityProvider.objects.create(
            organization=self.org, discovery_url='https://x.example.com/w', client_id='c'
        )
        self.unit = create_unit(self.org, '交付部')
        self.project = ProjectFactory(organization=self.org)
        self.client.force_authenticate(user=self.admin)

    def _url(self):
        return reverse('iam:idp-group-mappings', kwargs={'pk': self.org.pk})

    def test_group_with_unit_created_and_listed(self) -> None:
        created = self.client.post(
            self._url(), {'scim_group_display': 'dept-grp', 'unit': self.unit.pk}, format='json'
        )
        self.assertEqual(created.status_code, 201, created.content[:300])
        self.assertEqual(created.json()['unit'], self.unit.pk)
        self.assertEqual(created.json()['unit_path'], '/交付部')

    def test_group_both_targets_rejected(self) -> None:
        response = self.client.post(
            self._url(),
            {'scim_group_display': 'g', 'project': self.project.pk, 'unit': self.unit.pk},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.content[:300])

    def test_group_neither_target_rejected(self) -> None:
        response = self.client.post(self._url(), {'scim_group_display': 'g'}, format='json')
        self.assertEqual(response.status_code, 400, response.content[:300])
