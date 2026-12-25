from django.utils import timezone

"""管理 API（组织切换、成员审批/角色、项目成员）与成员删除门禁、用户列表权限：集成测试。"""

from iam.roles import Role, RoleSource
from iam.tests.utils import set_member
from organizations.models import OrganizationMember
from organizations.tests.factories import OrganizationFactory
from projects.models import ProjectMember
from projects.tests.factories import ProjectFactory
from rest_framework.test import APITestCase
from users.tests.factories import UserFactory

_MEMBER_FIELDS = {'user', 'email', 'first_name', 'last_name', 'role', 'role_source', 'approved_at', 'deleted_at'}
_PROJECT_MEMBER_FIELDS = {'id', 'user', 'email', 'enabled', 'created_at'}


class IamApiTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.other_org = OrganizationFactory()
        # 本组织管理员（工厂默认把 active_organization 用户设为 admin + 已批准）
        self.admin = UserFactory(active_organization=self.org)
        # 本组织 annotator（活动、已批准）
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role=Role.ANNOTATOR)
        # 本组织待批准成员
        self.pending = UserFactory(active_organization=self.org)
        set_member(self.pending, self.org, role=Role.ANNOTATOR, approved=False)
        # 他组织管理员
        self.other_admin = UserFactory(active_organization=self.other_org)
        # 平台超级用户
        self.superuser = UserFactory(is_superuser=True)
        # 无组织用户
        self.outsider = UserFactory()

    def _member_row(self, response, user_id: int) -> dict:
        for row in response.json():
            if row['user'] == user_id:
                return row
        self.fail(f'成员行 (user={user_id}) 未出现在响应中')

    # ---------- 组织切换 ----------

    def test_switch_to_approved_organization_updates_active_org(self) -> None:
        switcher = UserFactory(active_organization=self.other_org)
        set_member(switcher, self.org, role=Role.ANNOTATOR, approved=True)

        self.client.force_authenticate(user=switcher)
        response = self.client.post(f'/api/iam/organizations/{self.org.id}/switch')

        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(response.json(), {'status': 'ok', 'active_organization': self.org.id})
        switcher.refresh_from_db()
        self.assertEqual(switcher.active_organization_id, self.org.id)

    def test_switch_to_pending_organization_is_denied(self) -> None:
        switcher = UserFactory(active_organization=self.other_org)
        set_member(switcher, self.org, approved=False)

        self.client.force_authenticate(user=switcher)
        response = self.client.post(f'/api/iam/organizations/{self.org.id}/switch')

        self.assertEqual(response.status_code, 403, response.content[:300])
        switcher.refresh_from_db()
        self.assertEqual(switcher.active_organization_id, self.other_org.id)

    def test_pending_user_can_switch_back_to_approved_organization(self) -> None:
        """当前组织待批准的用户可以切回自己已获批准的组织（切换端点对准入门豁免）。"""
        switcher = UserFactory(active_organization=self.org)
        set_member(switcher, self.org, role=Role.ANNOTATOR, approved=False)
        set_member(switcher, self.other_org, role=Role.ANNOTATOR, approved=True)

        self.client.force_authenticate(user=switcher)
        response = self.client.post(f'/api/iam/organizations/{self.other_org.id}/switch')

        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(response.json(), {'status': 'ok', 'active_organization': self.other_org.id})
        switcher.refresh_from_db()
        self.assertEqual(switcher.active_organization_id, self.other_org.id)

    # ---------- 成员列表 ----------

    def test_members_list_as_org_admin(self) -> None:
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/api/iam/organizations/{self.org.id}/members')

        self.assertEqual(response.status_code, 200, response.content[:300])
        data = response.json()
        self.assertIsInstance(data, list)
        row = self._member_row(response, self.annotator.id)
        self.assertEqual(set(row), _MEMBER_FIELDS)
        self.assertEqual(row['email'], self.annotator.email)
        self.assertEqual(row['first_name'], self.annotator.first_name)
        self.assertEqual(row['last_name'], self.annotator.last_name)
        self.assertEqual(row['role'], Role.ANNOTATOR)
        self.assertEqual(row['role_source'], RoleSource.MANUAL)
        self.assertIsNotNone(row['approved_at'])
        self.assertIsNone(row['deleted_at'])

    def test_members_list_includes_deleted_rows(self) -> None:
        goner = UserFactory()
        member = set_member(goner, self.org, role=Role.ANNOTATOR)
        member.soft_delete()

        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/api/iam/organizations/{self.org.id}/members')

        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertIsNotNone(self._member_row(response, goner.id)['deleted_at'])

    def test_members_list_denied_for_annotator(self) -> None:
        self.client.force_authenticate(user=self.annotator)
        response = self.client.get(f'/api/iam/organizations/{self.org.id}/members')
        self.assertEqual(response.status_code, 403)

    def test_members_list_denied_for_other_org_admin(self) -> None:
        self.client.force_authenticate(user=self.other_admin)
        response = self.client.get(f'/api/iam/organizations/{self.org.id}/members')
        self.assertEqual(response.status_code, 403)

    def test_members_list_allowed_for_superuser(self) -> None:
        self.client.force_authenticate(user=self.superuser)
        response = self.client.get(f'/api/iam/organizations/{self.org.id}/members')
        self.assertEqual(response.status_code, 200, response.content[:300])

    # ---------- 添加成员 ----------

    def test_add_existing_user_by_email_creates_approved_membership(self) -> None:
        target = UserFactory()
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            f'/api/iam/organizations/{self.org.id}/members', {'email': target.email}, format='json'
        )

        self.assertEqual(response.status_code, 201, response.content[:300])
        row = response.json()
        self.assertEqual(row['user'], target.id)
        self.assertIsNotNone(row['approved_at'])
        member = OrganizationMember.objects.get(user=target, organization=self.org)
        self.assertIsNotNone(member.approved_at)
        self.assertIsNone(member.deleted_at)
        self.assertEqual(member.role, Role.ANNOTATOR)
        self.assertEqual(member.role_source, RoleSource.API)

    def test_add_by_user_id(self) -> None:
        target = UserFactory()
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            f'/api/iam/organizations/{self.org.id}/members', {'user_id': target.id}, format='json'
        )
        self.assertEqual(response.status_code, 201, response.content[:300])
        self.assertEqual(response.json()['user'], target.id)

    def test_add_unknown_user_404(self) -> None:
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            f'/api/iam/organizations/{self.org.id}/members', {'email': 'nobody-here@example.com'}, format='json'
        )
        self.assertEqual(response.status_code, 404, response.content[:300])
        self.assertIn('用户不存在', str(response.content, 'utf-8'))

    def test_add_duplicate_is_idempotent_200(self) -> None:
        target = UserFactory()
        set_member(target, self.org, role=Role.ANNOTATOR)
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            f'/api/iam/organizations/{self.org.id}/members', {'email': target.email}, format='json'
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(
            OrganizationMember.objects.filter(user=target, organization=self.org, deleted_at__isnull=True).count(), 1
        )

    def test_add_with_invalid_role_400(self) -> None:
        target = UserFactory()
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            f'/api/iam/organizations/{self.org.id}/members',
            {'email': target.email, 'role': 'owner'},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.content[:300])

    def test_add_member_denied_for_annotator(self) -> None:
        target = UserFactory()
        self.client.force_authenticate(user=self.annotator)
        response = self.client.post(
            f'/api/iam/organizations/{self.org.id}/members', {'email': target.email}, format='json'
        )
        self.assertEqual(response.status_code, 403)

    # ---------- 批准 / 撤销 ----------

    def test_approve_pending_member(self) -> None:
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(f'/api/iam/organizations/{self.org.id}/members/{self.pending.id}/approve')
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertIsNotNone(response.json()['approved_at'])
        member = OrganizationMember.objects.get(user=self.pending, organization=self.org)
        self.assertIsNotNone(member.approved_at)

    def test_revoke_member(self) -> None:
        target = UserFactory()
        set_member(target, self.org, role=Role.ANNOTATOR)
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(f'/api/iam/organizations/{self.org.id}/members/{target.id}/revoke')
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertIsNone(response.json()['approved_at'])
        member = OrganizationMember.objects.get(user=target, organization=self.org)
        self.assertIsNone(member.approved_at)

    def test_revoke_self_400(self) -> None:
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(f'/api/iam/organizations/{self.org.id}/members/{self.admin.id}/revoke')
        self.assertEqual(response.status_code, 400, response.content[:300])
        self.assertIn('不能撤销自己的批准', str(response.content, 'utf-8'))

    def test_revoke_last_admin_by_superuser_400(self) -> None:
        """超级用户撤销最后一名管理员的批准被保护拦截（与降级/删除保护一致）。"""
        solo_org = OrganizationFactory()
        admin = solo_org.created_by
        self.client.force_authenticate(user=self.superuser)
        response = self.client.post(f'/api/iam/organizations/{solo_org.id}/members/{admin.id}/revoke')
        self.assertEqual(response.status_code, 400, response.content[:300])
        self.assertIn('最后一名管理员', str(response.content, 'utf-8'))
        member = OrganizationMember.objects.get(user=admin, organization=solo_org)
        self.assertIsNotNone(member.approved_at)

    def test_revoke_one_of_two_admins_by_superuser_succeeds(self) -> None:
        """保护只挡最后一名：组织有两名管理员时超级用户可以撤销其一。"""
        target = self.org.created_by  # self.org 另有 self.admin（共两名管理员）
        self.client.force_authenticate(user=self.superuser)
        response = self.client.post(f'/api/iam/organizations/{self.org.id}/members/{target.id}/revoke')
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertIsNone(response.json()['approved_at'])

    def test_approve_denied_for_other_org_admin(self) -> None:
        self.client.force_authenticate(user=self.other_admin)
        response = self.client.post(f'/api/iam/organizations/{self.org.id}/members/{self.pending.id}/approve')
        self.assertEqual(response.status_code, 403)

    # ---------- 角色 PATCH ----------

    def test_role_patch_invalid_value_400(self) -> None:
        target = UserFactory()
        set_member(target, self.org, role=Role.ANNOTATOR)
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            f'/api/iam/organizations/{self.org.id}/members/{target.id}/role', {'role': 'owner'}, format='json'
        )
        self.assertEqual(response.status_code, 400, response.content[:300])

    def test_role_patch_last_admin_demote_400(self) -> None:
        solo_org = OrganizationFactory()
        admin = solo_org.created_by
        self.client.force_authenticate(user=admin)
        response = self.client.patch(
            f'/api/iam/organizations/{solo_org.id}/members/{admin.id}/role',
            {'role': Role.ANNOTATOR},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.content[:300])
        self.assertIn('不能降级组织内最后一名管理员', str(response.content, 'utf-8'))
        member = OrganizationMember.objects.get(user=admin, organization=solo_org)
        self.assertEqual(member.role, Role.ADMIN)

    def test_role_patch_last_admin_demote_by_superuser_400(self) -> None:
        """超级用户降级最后一名管理员同样被保护拦截。"""
        solo_org = OrganizationFactory()
        admin = solo_org.created_by
        self.client.force_authenticate(user=self.superuser)
        response = self.client.patch(
            f'/api/iam/organizations/{solo_org.id}/members/{admin.id}/role',
            {'role': Role.ANNOTATOR},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.content[:300])
        self.assertIn('不能降级组织内最后一名管理员', str(response.content, 'utf-8'))
        member = OrganizationMember.objects.get(user=admin, organization=solo_org)
        self.assertEqual(member.role, Role.ADMIN)

    def test_role_patch_demote_one_of_two_admins_succeeds(self) -> None:
        target = self.org.created_by  # self.org 另有 self.admin（共两名管理员）
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            f'/api/iam/organizations/{self.org.id}/members/{target.id}/role',
            {'role': Role.ANNOTATOR},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        self.assertEqual(response.json()['role'], Role.ANNOTATOR)
        member = OrganizationMember.objects.get(user=target, organization=self.org)
        self.assertEqual(member.role, Role.ANNOTATOR)

    def test_role_patch_self_demote_allowed_when_another_admin_exists(self) -> None:
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            f'/api/iam/organizations/{self.org.id}/members/{self.admin.id}/role',
            {'role': Role.ANNOTATOR},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        member = OrganizationMember.objects.get(user=self.admin, organization=self.org)
        self.assertEqual(member.role, Role.ANNOTATOR)

    def test_role_patch_denied_for_annotator(self) -> None:
        target = UserFactory()
        set_member(target, self.org, role=Role.ANNOTATOR)
        self.client.force_authenticate(user=self.annotator)
        response = self.client.patch(
            f'/api/iam/organizations/{self.org.id}/members/{target.id}/role',
            {'role': Role.ANNOTATOR},
            format='json',
        )
        self.assertEqual(response.status_code, 403)


class ProjectMemberApiTests(APITestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.other_org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role=Role.ANNOTATOR)
        self.pending = UserFactory(active_organization=self.org)
        set_member(self.pending, self.org, approved=False)
        self.other_admin = UserFactory(active_organization=self.other_org)
        self.superuser = UserFactory(is_superuser=True)
        self.outsider = UserFactory()
        self.project = ProjectFactory(organization=self.org)

    def test_project_members_list_as_org_admin(self) -> None:
        ProjectMember.objects.create(user=self.annotator, project=self.project, enabled=True)
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/api/projects/{self.project.id}/iam/members')
        self.assertEqual(response.status_code, 200, response.content[:300])
        rows = response.json()
        self.assertIsInstance(rows, list)
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), _PROJECT_MEMBER_FIELDS)
        self.assertEqual(rows[0]['user'], self.annotator.id)
        self.assertEqual(rows[0]['email'], self.annotator.email)
        self.assertEqual(rows[0]['enabled'], True)

    def test_project_members_denied_for_annotator(self) -> None:
        self.client.force_authenticate(user=self.annotator)
        response = self.client.get(f'/api/projects/{self.project.id}/iam/members')
        self.assertEqual(response.status_code, 403)

    def test_project_members_denied_for_other_org_admin(self) -> None:
        self.client.force_authenticate(user=self.other_admin)
        response = self.client.get(f'/api/projects/{self.project.id}/iam/members')
        self.assertEqual(response.status_code, 403)

    def test_project_members_allowed_for_superuser(self) -> None:
        self.client.force_authenticate(user=self.superuser)
        response = self.client.get(f'/api/projects/{self.project.id}/iam/members')
        self.assertEqual(response.status_code, 200, response.content[:300])

    def test_add_project_member_creates_enabled_row(self) -> None:
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            f'/api/projects/{self.project.id}/iam/members', {'user_id': self.annotator.id}, format='json'
        )
        self.assertEqual(response.status_code, 201, response.content[:300])
        row = response.json()
        self.assertEqual(set(row), _PROJECT_MEMBER_FIELDS)
        self.assertEqual(row['user'], self.annotator.id)
        self.assertEqual(row['enabled'], True)
        member = ProjectMember.objects.get(project=self.project, user=self.annotator)
        self.assertEqual(member.enabled, True)

    def test_add_non_org_user_400(self) -> None:
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            f'/api/projects/{self.project.id}/iam/members', {'user_id': self.outsider.id}, format='json'
        )
        self.assertEqual(response.status_code, 400, response.content[:300])
        self.assertIn('该用户不是组织成员', str(response.content, 'utf-8'))

    def test_add_pending_member_400(self) -> None:
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            f'/api/projects/{self.project.id}/iam/members', {'user_id': self.pending.id}, format='json'
        )
        self.assertEqual(response.status_code, 400, response.content[:300])

    def test_add_project_member_denied_for_annotator(self) -> None:
        self.client.force_authenticate(user=self.annotator)
        response = self.client.post(
            f'/api/projects/{self.project.id}/iam/members', {'user_id': self.annotator.id}, format='json'
        )
        self.assertEqual(response.status_code, 403)

    def test_delete_project_member_disables(self) -> None:
        member = ProjectMember.objects.create(user=self.annotator, project=self.project, enabled=True)
        self.client.force_authenticate(user=self.admin)
        response = self.client.delete(f'/api/projects/{self.project.id}/iam/members/{member.id}')
        self.assertEqual(response.status_code, 204, response.content[:300])
        member.refresh_from_db()
        self.assertEqual(member.enabled, False)

    def test_delete_project_member_denied_for_annotator(self) -> None:
        member = ProjectMember.objects.create(user=self.annotator, project=self.project, enabled=True)
        self.client.force_authenticate(user=self.annotator)
        response = self.client.delete(f'/api/projects/{self.project.id}/iam/members/{member.id}')
        self.assertEqual(response.status_code, 403)


class LegacyGapFixTests(APITestCase):
    """成员删除门禁（原文件可越权软删他人）与用户列表权限（原文件误把 GET 当管理操作）。"""

    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.admin = UserFactory(active_organization=self.org)
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role=Role.ANNOTATOR)

    def test_member_delete_denied_for_annotator(self) -> None:
        target = UserFactory()
        set_member(target, self.org, role=Role.ANNOTATOR)
        self.client.force_authenticate(user=self.annotator)
        response = self.client.delete(f'/api/organizations/{self.org.id}/memberships/{target.id}/')
        self.assertEqual(response.status_code, 403, response.content[:300])
        self.assertIsNone(OrganizationMember.objects.get(user=target, organization=self.org).deleted_at)

    def test_member_delete_denied_for_other_org_owner_who_is_org_annotator(self) -> None:
        # 预存越权根因：父对象校验走 MemberHasOwnerPermission，只要调用方创建过任意组织
        # （own_organization 为真）且是目标组织的成员，就能在本组织仅为 annotator 时软删他人。
        target = UserFactory()
        set_member(target, self.org, role=Role.ANNOTATOR)
        other_org_owner = UserFactory()
        OrganizationFactory(created_by=other_org_owner)
        set_member(other_org_owner, self.org, role=Role.ANNOTATOR)
        other_org_owner.active_organization = self.org
        other_org_owner.save(update_fields=['active_organization'])
        self.client.force_authenticate(user=other_org_owner)
        response = self.client.delete(f'/api/organizations/{self.org.id}/memberships/{target.id}/')
        self.assertEqual(response.status_code, 403, response.content[:300])
        self.assertIsNone(OrganizationMember.objects.get(user=target, organization=self.org).deleted_at)

    def test_member_delete_success_for_org_admin(self) -> None:
        # 该端点沿用上游 MemberHasOwnerPermission：仅组织创建者（同时是组织管理员）可移除成员
        target = UserFactory()
        set_member(target, self.org, role=Role.ANNOTATOR)
        owner = self.org.created_by
        self.client.force_authenticate(user=owner)
        response = self.client.delete(f'/api/organizations/{self.org.id}/memberships/{target.id}/')
        self.assertEqual(response.status_code, 204, response.content[:300])
        self.assertIsNotNone(OrganizationMember.objects.get(user=target, organization=self.org).deleted_at)

    def test_org_detail_get_allowed_for_annotator(self) -> None:
        self.client.force_authenticate(user=self.annotator)
        response = self.client.get(f'/api/organizations/{self.org.id}')
        self.assertEqual(response.status_code, 200, response.content[:300])

    def test_users_list_allowed_for_annotator(self) -> None:
        self.client.force_authenticate(user=self.annotator)
        response = self.client.get('/api/users/')
        self.assertEqual(response.status_code, 200, response.content[:300])

    def test_member_delete_denied_for_non_creator_superuser(self) -> None:
        # owner-only 语义锁定：平台超级用户若未创建该组织，own_organization 为空，
        # 即便通过了 is_superuser 门禁仍被最终 owner 校验拒绝（修复前该路径不可达/语义不清）。
        target = UserFactory()
        set_member(target, self.org, role=Role.ANNOTATOR)
        non_creator_superuser = UserFactory(is_superuser=True, active_organization=self.org)
        self.client.force_authenticate(user=non_creator_superuser)
        response = self.client.delete(f'/api/organizations/{self.org.id}/memberships/{target.id}/')
        self.assertEqual(response.status_code, 403, response.content[:300])
        self.assertIsNone(OrganizationMember.objects.get(user=target, organization=self.org).deleted_at)

    def test_member_delete_denied_for_promoted_non_creator_admin(self) -> None:
        # owner-only 语义锁定：经角色提升（role=ADMIN）而非创建组织的管理员，
        # 也不具备 owner/创建者权限，最终 owner 校验拒绝（门禁分支 inert 是设计意图，不是可静默打开的捷径）。
        target = UserFactory()
        set_member(target, self.org, role=Role.ANNOTATOR)
        promoted_admin = UserFactory(active_organization=self.org)
        set_member(promoted_admin, self.org, role=Role.ADMIN)
        self.client.force_authenticate(user=promoted_admin)
        response = self.client.delete(f'/api/organizations/{self.org.id}/memberships/{target.id}/')
        self.assertEqual(response.status_code, 403, response.content[:300])
        self.assertIsNone(OrganizationMember.objects.get(user=target, organization=self.org).deleted_at)

    def test_approve_with_duplicate_member_rows_returns_200_not_500(self) -> None:
        """活动行+软删行并存时管理端点不得 500（MultipleObjectsReturned 回归）。"""
        target = UserFactory()
        set_member(target, self.org, role=Role.ANNOTATOR, approved=False)
        active = OrganizationMember.objects.get(user=target, organization=self.org)
        deleted = OrganizationMember.objects.create(
            user=target, organization=self.org, role=Role.ANNOTATOR, approved_at=None, deleted_at=timezone.now()
        )
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(f'/api/iam/organizations/{self.org.id}/members/{target.id}/approve/')
        self.assertEqual(response.status_code, 200, response.content[:300])
        active.refresh_from_db()
        self.assertIsNotNone(active.approved_at)
        deleted.refresh_from_db()
        self.assertIsNone(deleted.approved_at)

    def test_member_delete_with_duplicate_rows_returns_success_not_500(self) -> None:
        """组织创建者删除成员时若存在活动行+软删行并存，不得 500。"""
        target = UserFactory()
        set_member(target, self.org, role=Role.ANNOTATOR)
        active = OrganizationMember.objects.get(user=target, organization=self.org)
        # 制造软删行并存（唯一约束只作用于未删除行）
        OrganizationMember.objects.create(
            user=target,
            organization=self.org,
            role=Role.ANNOTATOR,
            approved_at=timezone.now(),
            deleted_at=timezone.now(),
        )
        owner = self.org.created_by
        self.client.force_authenticate(user=owner)
        response = self.client.delete(f'/api/organizations/{self.org.id}/memberships/{target.id}/')
        self.assertIn(response.status_code, (200, 204), response.content[:300])
        active.refresh_from_db()
        self.assertIsNotNone(active.deleted_at)
