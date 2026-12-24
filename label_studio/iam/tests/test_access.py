"""项目列表可见性：accessible_projects 的单元、集成与委托测试。"""

from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from data_manager.functions import accessible_projects as data_manager_accessible_projects
from iam.access import accessible_projects
from iam.roles import Role
from iam.tests.utils import set_member
from organizations.tests.factories import OrganizationFactory
from projects.functions.access import accessible_projects as upstream_accessible_projects
from projects.models import ProjectMember
from projects.tests.factories import ProjectFactory
from users.models import User
from users.tests.factories import UserFactory


class AccessibleProjectsTests(TestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.other_org = OrganizationFactory()

        self.superuser = UserFactory(is_superuser=True)
        self.admin = UserFactory(active_organization=self.org)
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role=Role.ANNOTATOR)
        self.pending = UserFactory(active_organization=self.org)
        set_member(self.pending, self.org, role=Role.ANNOTATOR, approved=False)
        self.no_active_org = UserFactory(active_organization=self.org)
        self.no_active_org.active_organization = None
        self.no_active_org.save(update_fields=['active_organization'])
        self.no_membership = UserFactory()
        self.no_membership.active_organization = self.org
        self.no_membership.save(update_fields=['active_organization'])

        self.assigned = ProjectFactory(organization=self.org)
        self.disabled = ProjectFactory(organization=self.org)
        self.unassigned = ProjectFactory(organization=self.org)
        self.other_project = ProjectFactory(organization=self.other_org)

        # 同一项目挂两条成员行，验证 distinct 去重
        ProjectMember.objects.create(user=self.annotator, project=self.assigned, enabled=True)
        ProjectMember.objects.create(user=self.annotator, project=self.assigned, enabled=True)
        ProjectMember.objects.create(user=self.annotator, project=self.disabled, enabled=False)
        # 跨组织分配不应泄露
        ProjectMember.objects.create(user=self.annotator, project=self.other_project, enabled=True)
        # 待批准成员即使被分配到项目也无权可见
        ProjectMember.objects.create(user=self.pending, project=self.assigned, enabled=True)

    def _ids(self, user: User) -> list[int]:
        return list(accessible_projects(user).values_list('id', flat=True))

    def test_superuser_sees_all_projects_across_orgs(self) -> None:
        self.assertEqual(
            set(self._ids(self.superuser)),
            {self.assigned.id, self.disabled.id, self.unassigned.id, self.other_project.id},
        )

    def test_org_admin_sees_only_own_organization_projects(self) -> None:
        self.assertEqual(
            set(self._ids(self.admin)),
            {self.assigned.id, self.disabled.id, self.unassigned.id},
        )

    def test_annotator_sees_only_enabled_membership_projects(self) -> None:
        # 精确比对列表：重复成员行若未去重会返回两条
        self.assertEqual(self._ids(self.annotator), [self.assigned.id])

    def test_pending_member_sees_no_projects(self) -> None:
        self.assertEqual(self._ids(self.pending), [])

    def test_no_active_organization_sees_no_projects(self) -> None:
        self.assertEqual(self._ids(self.no_active_org), [])

    def test_user_without_active_membership_sees_no_projects(self) -> None:
        self.assertEqual(self._ids(self.no_membership), [])

    @override_settings(IAM_ENFORCEMENT=False)
    def test_kill_switch_delegates_to_upstream(self) -> None:
        org_project_ids = {self.assigned.id, self.disabled.id, self.unassigned.id}
        cases = [
            (self.annotator, org_project_ids),
            (self.admin, org_project_ids),
            (self.superuser, set()),
        ]
        for user, expected_ids in cases:
            with self.subTest(user=user.email):
                upstream_ids = set(upstream_accessible_projects(user).values_list('id', flat=True))
                self.assertEqual(set(self._ids(user)), upstream_ids)
                self.assertEqual(set(self._ids(user)), expected_ids)

    def test_data_manager_accessible_projects_matches_iam(self) -> None:
        iam_ids = set(self._ids(self.annotator))
        dm_ids = set(data_manager_accessible_projects(self.annotator).values_list('id', flat=True))
        self.assertEqual(dm_ids, iam_ids)
        self.assertEqual(iam_ids, {self.assigned.id})


class ProjectListVisibilityApiTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.other_org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role=Role.ANNOTATOR)

        self.assigned = ProjectFactory(organization=self.org, title='Assigned')
        self.unassigned = ProjectFactory(organization=self.org, title='Unassigned')
        self.other_project = ProjectFactory(organization=self.other_org, title='Other')
        ProjectMember.objects.create(user=self.annotator, project=self.assigned, enabled=True)

    def _list_ids(self, user: User, url_name: str) -> list[int]:
        self.client.force_authenticate(user=user)
        response = self.client.get(reverse(url_name))
        self.assertEqual(response.status_code, 200)
        return [project['id'] for project in response.json()['results']]

    def test_annotator_lists_only_assigned_projects(self) -> None:
        self.assertEqual(
            self._list_ids(self.annotator, 'projects:api:project-list'),
            [self.assigned.id],
        )

    def test_org_admin_lists_all_own_organization_projects(self) -> None:
        self.assertEqual(
            set(self._list_ids(self.admin, 'projects:api:project-list')),
            {self.assigned.id, self.unassigned.id},
        )

    def test_counts_endpoint_scopes_annotator_projects(self) -> None:
        self.assertEqual(
            self._list_ids(self.annotator, 'projects:api:project-counts-list'),
            [self.assigned.id],
        )
