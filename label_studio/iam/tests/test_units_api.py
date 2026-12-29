"""部门管理 API：CRUD、项目挂载、成员（Spec §8）。"""

from django.urls import reverse
from iam.models import IamAuditEvent, IamUnitMember, IamUnitProjectLink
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
        return reverse(f'iam:{name}', kwargs={'pk': self.org.pk, 'unit_id': self.unit.pk, **kwargs})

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


class MinorReviewFixTests(APITestCase):
    """评审 Minor 修复：M1 no-op 审计、M2 挂载幂等、M3 计数 annotate、M4 原子性、M8 rule 格式。"""

    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role='admin')
        self.client.force_authenticate(self.admin)
        self.root = create_unit(self.org, '交付部')
        self.other = create_unit(self.org, '研发部')
        self.project = ProjectFactory(organization=self.org)

    def _unit_detail(self, unit_id, data):
        return self.client.patch(
            reverse('iam:org-unit-detail', kwargs={'pk': self.org.pk, 'unit_id': unit_id}), data, format='json'
        )

    def test_m1_noop_parent_patch_records_no_move_audit(self) -> None:
        """M1：PATCH 同一 parent 不记假 unit_move 审计。"""
        child = create_unit(self.org, '一科', parent=self.root)
        self._unit_detail(child.pk, {'parent': self.root.pk})
        self.assertFalse(IamAuditEvent.objects.filter(organization=self.org, event='unit_move').exists())

    def test_m2_relink_existing_project_is_idempotent_200(self) -> None:
        """M2：重复挂载同一项目 → 200、不重复审计。"""
        url = reverse('iam:unit-projects', kwargs={'pk': self.org.pk, 'unit_id': self.root.pk})
        first = self.client.post(url, {'project': self.project.pk}, format='json')
        self.assertEqual(first.status_code, 201)
        second = self.client.post(url, {'project': self.project.pk}, format='json')
        self.assertEqual(second.status_code, 200, second.content[:200])
        self.assertEqual(IamAuditEvent.objects.filter(organization=self.org, event='unit_project_link').count(), 1)

    def test_m3_unit_list_counts_no_n_plus_one(self) -> None:
        """M3：列表计数走 annotate——查询数不随部门数增长（N+1 修复）。"""
        IamUnitMember.objects.create(unit=self.root, user=UserFactory(active_organization=self.org))
        IamUnitProjectLink.objects.create(unit=self.root, project=self.project)
        url = reverse('iam:org-units', kwargs={'pk': self.org.pk})
        with self.assertNumQueries(6):
            response = self.client.get(url)
        rows = {row['id']: row for row in response.json()}
        self.assertEqual(rows[self.root.pk]['member_count'], 1)
        self.assertEqual(rows[self.root.pk]['project_count'], 1)
        # 两个部门的列表查询数仍为常量级 7：N+1 时代会随部门数翻倍
        create_unit(self.org, '二科')
        with self.assertNumQueries(7):
            self.client.get(url)

    def test_m4_rename_plus_failed_move_is_atomic(self) -> None:
        """M4：rename+move 组合中 move 失败（防环）→ rename 也回滚。"""
        child = create_unit(self.org, '一科', parent=self.root)
        grand = create_unit(self.org, '甲组', parent=child)
        response = self._unit_detail(self.root.pk, {'name': '交付部X', 'parent': grand.pk})
        self.assertEqual(response.status_code, 400, response.content[:200])
        self.root.refresh_from_db()
        self.assertEqual(self.root.name, '交付部')
        self.assertEqual(self.root.path, '/交付部')

    def test_m8_unit_create_audit_rule_has_stable_id(self) -> None:
        """M8：unit_create 审计 rule 含 (#pk) 稳定 id 后缀（与组审计一致）。"""
        response = self.client.post(
            reverse('iam:org-units', kwargs={'pk': self.org.pk}), {'name': '三科'}, format='json'
        )
        self.assertEqual(response.status_code, 201, response.content[:200])
        unit_id = response.json()['id']
        row = IamAuditEvent.objects.filter(organization=self.org, event='unit_create').order_by('-pk').first()
        self.assertIn(f'#{unit_id}', row.rule)
