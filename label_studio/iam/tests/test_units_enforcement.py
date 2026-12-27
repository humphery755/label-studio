"""部门继承的 enforcement 集成：列表可见、项目详情、标注提交全链路（Spec §6）。"""

from django.test import override_settings
from django.urls import reverse
from iam.models import IamUnitMember, IamUnitProjectLink
from iam.tests.utils import set_member
from iam.units import create_unit
from organizations.models import OrganizationMember
from organizations.tests.factories import OrganizationFactory
from projects.tests.factories import ProjectFactory
from tasks.models import Task
from rest_framework.test import APITestCase
from users.tests.factories import UserFactory


class UnitInheritanceEnforcementTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role='annotator')
        self.root = create_unit(self.org, '交付部')
        self.one = create_unit(self.org, '一科', parent=self.root)
        self.two = create_unit(self.org, '二科', parent=self.root)
        self.project = ProjectFactory(organization=self.org)
        IamUnitProjectLink.objects.create(unit=self.one, project=self.project)
        Task.objects.create(project=self.project, data={'text': 'u4'})

    def _list_ids(self, user) -> list[int]:
        self.client.force_authenticate(user=user)
        response = self.client.get(reverse('projects:api:project-list'))
        body = response.json()
        # 停用/拦截场景返回 403 错误体而非分页列表——此情节点没有可见项目
        if 'results' not in body:
            return []
        return [row['id'] for row in body['results']]

    def test_unit_member_lists_linked_project(self) -> None:
        IamUnitMember.objects.create(unit=self.root, user=self.annotator, source='manual')
        self.assertIn(self.project.pk, self._list_ids(self.annotator))

    def test_sibling_unit_member_does_not_see(self) -> None:
        IamUnitMember.objects.create(unit=self.two, user=self.annotator, source='manual')
        self.assertNotIn(self.project.pk, self._list_ids(self.annotator))

    def test_unit_member_opens_project_detail_and_submits_annotation(self) -> None:
        """继承不只是可见：项目详情 200 + 标注提交 2xx。"""
        IamUnitMember.objects.create(unit=self.root, user=self.annotator, source='manual')
        self.client.force_authenticate(user=self.annotator)
        detail = self.client.get(reverse('projects:api:project-detail', kwargs={'pk': self.project.pk}))
        self.assertEqual(detail.status_code, 200, detail.content[:200])
        task = Task.objects.filter(project=self.project).first()
        response = self.client.post(
            reverse('tasks:api:task-annotations', kwargs={'pk': task.pk}),
            data={'result': [], 'was_cancelled': False},
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.content[:300])

    def test_deactivated_member_with_unit_rows_sees_nothing(self) -> None:
        """组织成员被停用后，即便部门行仍在，也不得凭部门行保访问（授权洞守卫）。"""
        IamUnitMember.objects.create(unit=self.root, user=self.annotator, source='manual')
        member = OrganizationMember.objects.get(user=self.annotator, organization=self.org)
        member.soft_delete()
        self.assertEqual(self._list_ids(self.annotator), [])
        self.client.force_authenticate(self.annotator)
        response = self.client.get(reverse('projects:api:project-detail', kwargs={'pk': self.project.pk}))
        self.assertIn(response.status_code, (403, 404))

    def test_disabled_direct_row_does_not_suppress_unit_access(self) -> None:
        """无例外 OR：显式移除直接成员只撤直接来源，不压制部门继承（Spec §6.1）。"""
        from projects.models import ProjectMember

        IamUnitMember.objects.create(unit=self.root, user=self.annotator, source='manual')
        ProjectMember.objects.create(project=self.project, user=self.annotator, enabled=False)
        self.assertIn(self.project.pk, self._list_ids(self.annotator))

    @override_settings(IAM_ENFORCEMENT=False)
    def test_kill_switch_delegates_to_upstream(self) -> None:
        """总闸关闭回退上游实现：输出与上游 accessible_projects 完全一致（组织成员全见，无部门语义）。

        走函数直调（同 test_access.py 先例）：规则注册是进程级（IamConfig.ready），
        override_settings 翻转不了已注册谓词，HTTP 端点测不出回退。
        """
        IamUnitMember.objects.create(unit=self.root, user=self.annotator, source='manual')
        from iam.access import accessible_projects

        from projects.functions.access import accessible_projects as upstream

        ids = set(accessible_projects(self.annotator).values_list('id', flat=True))
        self.assertEqual(ids, set(upstream(self.annotator).values_list('id', flat=True)))
