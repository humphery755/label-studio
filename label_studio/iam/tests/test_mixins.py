"""对象级权限 mixin：项目成员资格矩阵、标注 own-work 与用户资料权限。"""

from django.test import TestCase, override_settings

from iam.roles import Role
from iam.tests.utils import set_member
from organizations.tests.factories import OrganizationFactory
from projects.models import ProjectMember
from projects.tests.factories import ProjectFactory
from tasks.models import Annotation
from tasks.tests.factories import AnnotationFactory, TaskFactory
from users.tests.factories import UserFactory


class ProjectPermissionTests(TestCase):
    """Project.has_permission 按对象所属组织判定成员资格与角色。"""

    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.other_org = OrganizationFactory()
        self.project = ProjectFactory(organization=self.org)

        self.superuser = UserFactory(is_superuser=True)
        # 工厂默认在建用户时写入 ADMIN + 已批准成员资格；本组织管理员无 ProjectMember
        self.admin = UserFactory(active_organization=self.org)
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role=Role.ANNOTATOR)
        ProjectMember.objects.create(user=self.annotator, project=self.project, enabled=True)
        self.disabled = UserFactory(active_organization=self.org)
        set_member(self.disabled, self.org, role=Role.ANNOTATOR)
        ProjectMember.objects.create(user=self.disabled, project=self.project, enabled=False)

        # 同组织成员但未分配到项目
        self.unassigned = UserFactory(active_organization=self.org)
        set_member(self.unassigned, self.org, role=Role.ANNOTATOR)
        # 指向本组织但没有成员行
        self.non_member = UserFactory()
        self.non_member.active_organization = self.org
        self.non_member.save(update_fields=['active_organization'])

        # 待批准、已删除、他组织成员即使挂着项目成员行也必须被拒绝
        self.pending = UserFactory(active_organization=self.org)
        set_member(self.pending, self.org, role=Role.ANNOTATOR, approved=False)
        self.deleted = UserFactory(active_organization=self.org)
        set_member(self.deleted, self.org, role=Role.ANNOTATOR).soft_delete()
        self.outsider = UserFactory(active_organization=self.other_org)
        for user in (self.pending, self.deleted, self.outsider):
            ProjectMember.objects.create(user=user, project=self.project, enabled=True)

    def test_permission_matrix(self) -> None:
        cases = [
            ('平台超级用户', self.superuser, True),
            ('本组织管理员（无 ProjectMember）', self.admin, True),
            ('标注员 + enabled 项目成员', self.annotator, True),
            ('标注员 + enabled=False 项目成员', self.disabled, False),
            ('同组织未分配项目', self.unassigned, False),
            ('同组织无成员行', self.non_member, False),
            ('他组织管理员（挂着项目成员行）', self.outsider, False),
            ('待批准成员', self.pending, False),
            ('已删除成员', self.deleted, False),
        ]
        for label, user, expected in cases:
            with self.subTest(case=label):
                self.assertIs(self.project.has_permission(user), expected)
                self.assertIs(user.project, self.project)

    @override_settings(IAM_ENFORCEMENT=False)
    def test_kill_switch_delegates_to_upstream(self) -> None:
        # 上游只检查组织内是否留有被软删的成员行：未删除的同组织用户一律放行
        in_org_user = UserFactory(active_organization=self.org)
        set_member(in_org_user, self.org, role=Role.ANNOTATOR)
        self.assertTrue(self.project.has_permission(in_org_user))
        self.assertIs(in_org_user.project, self.project)

        removed = UserFactory(active_organization=self.org)
        set_member(removed, self.org, role=Role.ANNOTATOR).soft_delete()
        self.assertFalse(self.project.has_permission(removed))


class AnnotationOwnWorkTests(TestCase):
    """标注员只能访问自己写的标注；管理员与超级用户不受限。"""

    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.project = ProjectFactory(organization=self.org)
        self.admin = UserFactory(active_organization=self.org)
        self.superuser = UserFactory(is_superuser=True)

        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role=Role.ANNOTATOR)
        ProjectMember.objects.create(user=self.annotator, project=self.project, enabled=True)
        self.other_annotator = UserFactory(active_organization=self.org)
        set_member(self.other_annotator, self.org, role=Role.ANNOTATOR)
        ProjectMember.objects.create(user=self.other_annotator, project=self.project, enabled=True)

        self.task = TaskFactory(project=self.project)
        self.own_annotation = AnnotationFactory(
            task=self.task, project=self.project, completed_by=self.annotator
        )
        self.other_annotation = AnnotationFactory(
            task=self.task, project=self.project, completed_by=self.other_annotator
        )

    def test_restricted_to_own_work_by_role(self) -> None:
        self.assertTrue(Annotation.restricted_to_own_work(self.annotator, self.project))
        self.assertFalse(Annotation.restricted_to_own_work(self.admin, self.project))
        self.assertFalse(Annotation.restricted_to_own_work(self.superuser, self.project))

    def test_annotator_can_only_access_own_annotation(self) -> None:
        self.assertTrue(self.own_annotation.has_permission(self.annotator))
        self.assertFalse(self.other_annotation.has_permission(self.annotator))

    def test_admin_can_access_any_annotation(self) -> None:
        self.assertTrue(self.own_annotation.has_permission(self.admin))
        self.assertTrue(self.other_annotation.has_permission(self.admin))
        self.assertTrue(self.other_annotation.has_permission(self.superuser))

    def test_restrict_to_own_work_filters_queryset(self) -> None:
        annotations = Annotation.objects.filter(task=self.task)
        own = Annotation.restrict_to_own_work(annotations, self.annotator, self.project)
        self.assertEqual(list(own), [self.own_annotation])
        admin = Annotation.restrict_to_own_work(annotations, self.admin, self.project)
        self.assertEqual(
            set(admin.values_list('pk', flat=True)),
            {self.own_annotation.pk, self.other_annotation.pk},
        )

    @override_settings(IAM_ENFORCEMENT=False)
    def test_kill_switch_restores_upstream(self) -> None:
        self.assertFalse(Annotation.restricted_to_own_work(self.annotator, self.project))
        self.assertTrue(self.other_annotation.has_permission(self.annotator))
        annotations = Annotation.objects.filter(task=self.task)
        restricted = Annotation.restrict_to_own_work(annotations, self.annotator, self.project)
        self.assertEqual(
            set(restricted.values_list('pk', flat=True)),
            {self.own_annotation.pk, self.other_annotation.pk},
        )


class UserPermissionTests(TestCase):
    """用户资料仅本人或目标用户活动组织的管理员可访问。"""

    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.other_org = OrganizationFactory()
        self.target = UserFactory(active_organization=self.org)
        self.admin = UserFactory(active_organization=self.org)
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role=Role.ANNOTATOR)
        self.other_admin = UserFactory(active_organization=self.other_org)

    def test_self_and_target_org_admin_only(self) -> None:
        self.assertTrue(self.target.has_permission(self.target))
        self.assertTrue(self.target.has_permission(self.admin))
        self.assertFalse(self.target.has_permission(self.annotator))
        self.assertFalse(self.target.has_permission(self.other_admin))

    @override_settings(IAM_ENFORCEMENT=False)
    def test_kill_switch_delegates_to_upstream(self) -> None:
        # 上游按请求者活动组织里的任意成员行放行，不要求管理员
        self.assertTrue(self.target.has_permission(self.annotator))
