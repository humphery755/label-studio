"""部门管理 API：CRUD、项目挂载、成员（Spec §8）。"""

from django.urls import reverse
from iam.models import IamOrgUnit, IamUnitMember, IamUnitProjectLink
from iam.tests.utils import set_member
from iam.units import create_unit
from organizations.tests.factories import OrganizationFactory
from projects.tests.factories import ProjectFactory
from rest_framework.test import APITestCase
from users.tests.factories import UserFactory


class OrgUnitsApiTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role='admin')
        self.other_org = OrganizationFactory()

    def _url(self, name, pk=None, **kwargs):
        kwargs = {'pk': pk if pk is not None else self.org.pk, **kwargs}
        return reverse(f'iam:{name}', kwargs=kwargs)

    def test_full_crud_flow(self) -> None:
        self.client.force_authenticate(self.admin)
        created = self.client.post(self._url('org-units'), {'name': '交付部'}, format='json')
        self.assertEqual(created.status_code, 201, created.content[:200])
        unit_id = created.json()['id']
        self.assertEqual(created.json()['path'], '/交付部')
        self.assertEqual(created.json()['member_count'], 0)

        child = self.client.post(self._url('org-units'), {'name': '一科', 'parent': unit_id}, format='json')
        self.assertEqual(child.status_code, 201)
        self.assertEqual(child.json()['path'], '/交付部/一科')

        listed = self.client.get(self._url('org-units'))
        paths = [row['path'] for row in listed.json()]
        self.assertEqual(paths, ['/交付部', '/交付部/一科'])

        renamed = self.client.patch(self._url('org-unit-detail', unit_id=unit_id), {'name': '交付二部'}, format='json')
        self.assertEqual(renamed.status_code, 200, renamed.content[:200])
        self.assertEqual(renamed.json()['path'], '/交付二部')

        deleted_child = self.client.delete(self._url('org-unit-detail', unit_id=child.json()['id']))
        self.assertEqual(deleted_child.status_code, 204)
        self.client.force_authenticate(self.admin)
        deleted = self.client.delete(self._url('org-unit-detail', unit_id=unit_id))
        self.assertEqual(deleted.status_code, 204)

    def test_non_admin_forbidden(self) -> None:
        annotator = UserFactory(active_organization=self.org)
        set_member(annotator, self.org, role='annotator')
        self.client.force_authenticate(annotator)
        response = self.client.get(self._url('org-units'))
        self.assertEqual(response.status_code, 403)

    def test_cross_org_unit_404(self) -> None:
        foreign = create_unit(self.other_org, '他组')
        self.client.force_authenticate(self.admin)
        response = self.client.delete(self._url('org-unit-detail', unit_id=foreign.pk))
        self.assertEqual(response.status_code, 404)

    def test_delete_guard_returns_400(self) -> None:
        self.client.force_authenticate(self.admin)
        unit = create_unit(self.org, '交付部')
        create_unit(self.org, '一科', parent=unit)
        response = self.client.delete(self._url('org-unit-detail', unit_id=unit.pk))
        self.assertEqual(response.status_code, 400)


class UnitProjectsApiTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role='admin')
        self.unit = create_unit(self.org, '交付部')
        self.project = ProjectFactory(organization=self.org)
        self.other_org = OrganizationFactory()

    def _url(self, name, **kwargs):
        return reverse(
            f'iam:{name}', kwargs={'pk': self.org.pk, 'unit_id': self.unit.pk, **kwargs}
        )

    def test_link_list_unlink(self) -> None:
        self.client.force_authenticate(self.admin)
        linked = self.client.post(self._url('unit-projects'), {'project': self.project.pk}, format='json')
        self.assertEqual(linked.status_code, 201, linked.content[:200])
        listed = self.client.get(self._url('unit-projects'))
        self.assertEqual([row['project'] for row in listed.json()], [self.project.pk])
        self.assertEqual(linked.json()['project_count'], 1) if 'project_count' in linked.json() else None
        unlinked = self.client.delete(self._url('unit-project-detail', project_id=self.project.pk))
        self.assertEqual(unlinked.status_code, 204)
        self.assertFalse(IamUnitProjectLink.objects.filter(unit=self.unit).exists())

    def test_link_cross_org_project_400(self) -> None:
        foreign_project = ProjectFactory(organization=self.other_org)
        self.client.force_authenticate(self.admin)
        response = self.client.post(self._url('unit-projects'), {'project': foreign_project.pk}, format='json')
        self.assertEqual(response.status_code, 400)


class UnitMembersApiTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role='admin')
        self.unit = create_unit(self.org, '交付部')
        self.member_user = UserFactory(active_organization=self.org)
        set_member(self.member_user, self.org, role='annotator')

    def _url(self, name, **kwargs):
        return reverse(f'iam:{name}', kwargs={'pk': self.org.pk, 'unit_id': self.unit.pk, **kwargs})

    def test_add_member_and_idempotent_repost(self) -> None:
        self.client.force_authenticate(self.admin)
        first = self.client.post(self._url('unit-members'), {'user_id': self.member_user.pk}, format='json')
        self.assertEqual(first.status_code, 201, first.content[:200])
        second = self.client.post(self._url('unit-members'), {'user_id': self.member_user.pk}, format='json')
        self.assertEqual(second.status_code, 200, second.content[:200])
        rows = IamUnitMember.objects.filter(unit=self.unit, user=self.member_user)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.first().source, 'manual')

    def test_add_member_not_org_member_400(self) -> None:
        outsider = UserFactory()
        self.client.force_authenticate(self.admin)
        response = self.client.post(self._url('unit-members'), {'user_id': outsider.pk}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_add_member_preserves_existing_source(self) -> None:
        """管理员重复添加时不得覆盖既有 scim/oidc 来源行。"""
        IamUnitMember.objects.create(unit=self.unit, user=self.member_user, source='scim')
        self.client.force_authenticate(self.admin)
        response = self.client.post(self._url('unit-members'), {'user_id': self.member_user.pk}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(IamUnitMember.objects.get(unit=self.unit, user=self.member_user).source, 'scim')

    def test_admin_removes_scim_sourced_row(self) -> None:
        IamUnitMember.objects.create(unit=self.unit, user=self.member_user, source='scim')
        self.client.force_authenticate(self.admin)
        response = self.client.delete(self._url('unit-member-detail', user_id=self.member_user.pk))
        self.assertEqual(response.status_code, 204)
        self.assertFalse(IamUnitMember.objects.filter(unit=self.unit, user=self.member_user).exists())
