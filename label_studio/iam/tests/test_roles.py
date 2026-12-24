"""iam app 注册、角色判定函数、总闸开关与测试夹具默认角色。"""

from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.test import TestCase, override_settings
from iam.config import enforcement_enabled
from iam.roles import Role, RoleSource, active_membership, has_active_membership, is_org_admin
from iam.tests.utils import set_member
from organizations.models import OrganizationMember
from organizations.tests.factories import OrganizationFactory
from users.tests.factories import UserFactory


class IamAppTests(TestCase):
    def test_registered_with_expected_config(self) -> None:
        config = apps.get_app_config('iam')
        self.assertEqual(config.name, 'iam')
        self.assertEqual(config.verbose_name, 'IAM')


class EnforcementSwitchTests(TestCase):
    def test_enabled_by_default(self) -> None:
        self.assertIs(settings.IAM_ENFORCEMENT, True)
        self.assertTrue(enforcement_enabled())

    def test_disabled_by_setting(self) -> None:
        with override_settings(IAM_ENFORCEMENT=False):
            self.assertFalse(enforcement_enabled())

    def test_missing_setting_defaults_to_enabled(self) -> None:
        with override_settings():
            del settings.IAM_ENFORCEMENT
            self.assertTrue(enforcement_enabled())


class RolePredicateTests(TestCase):
    """Spec §8 身份列：三个判定函数对每种身份的返回值。"""

    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.other_org = OrganizationFactory()

        self.admin = UserFactory()
        self.admin_member = set_member(self.admin, self.org, role=Role.ADMIN)
        self.annotator = UserFactory()
        self.annotator_member = set_member(self.annotator, self.org, role=Role.ANNOTATOR)
        # 待批准与被移除都带 ADMIN 角色：准入状态必须独立于角色生效
        self.pending = UserFactory()
        set_member(self.pending, self.org, role=Role.ADMIN, approved=False)
        self.removed = UserFactory()
        set_member(self.removed, self.org, role=Role.ADMIN).soft_delete()
        # 非成员取「另一个组织的管理员」：漏掉组织过滤的实现会在这里露馅
        self.outsider = UserFactory()
        set_member(self.outsider, self.other_org, role=Role.ADMIN)
        self.superuser = UserFactory(is_superuser=True)
        self.anonymous = AnonymousUser()

    def _assert_matrix(self) -> None:
        # (身份, 用户, 活动成员行或 None, 是否组织管理员)
        identities = [
            ('组织管理员', self.admin, self.admin_member, True),
            ('标注员（已批准）', self.annotator, self.annotator_member, False),
            ('待批准成员', self.pending, None, False),
            ('被移除成员', self.removed, None, False),
            ('非成员', self.outsider, None, False),
            ('平台超级用户', self.superuser, None, True),
            ('匿名用户', self.anonymous, None, False),
        ]
        for identity, user, member, is_admin in identities:
            with self.subTest(identity=identity):
                self.assertEqual(active_membership(user, self.org.id), member)
                self.assertEqual(has_active_membership(user, self.org.id), member is not None)
                self.assertEqual(is_org_admin(user, self.org.id), is_admin)

    def test_predicates(self) -> None:
        self._assert_matrix()

    @override_settings(IAM_ENFORCEMENT=False)
    def test_predicates_ignore_enforcement_switch(self) -> None:
        self._assert_matrix()


class SetMemberTests(TestCase):
    def test_defaults_to_approved_annotator(self) -> None:
        member = set_member(UserFactory(), OrganizationFactory())
        self.assertEqual(member.role, Role.ANNOTATOR)
        self.assertEqual(member.role_source, RoleSource.MANUAL)
        self.assertIsNotNone(member.approved_at)
        self.assertIsNone(member.deleted_at)

    def test_repeated_call_updates_same_row(self) -> None:
        user, org = UserFactory(), OrganizationFactory()
        first = set_member(user, org)
        second = set_member(user, org, role=Role.ADMIN, approved=False, source=RoleSource.API)
        self.assertEqual(second.pk, first.pk)
        self.assertEqual(OrganizationMember.objects.filter(user=user, organization=org).count(), 1)
        second.refresh_from_db()
        self.assertEqual(second.role, Role.ADMIN)
        self.assertEqual(second.role_source, RoleSource.API)
        self.assertIsNone(second.approved_at)

    def test_revives_soft_deleted_row(self) -> None:
        # 状态 B：只有软删行 → 就地恢复，不新建行
        user, org = UserFactory(), OrganizationFactory()
        member = set_member(user, org)
        member.soft_delete()

        revived = set_member(user, org, role=Role.ADMIN, source=RoleSource.API)

        self.assertEqual(revived.pk, member.pk)
        revived.refresh_from_db()
        self.assertIsNone(revived.deleted_at)
        self.assertEqual(revived.role, Role.ADMIN)
        self.assertEqual(revived.role_source, RoleSource.API)
        self.assertIsNotNone(revived.approved_at)
        self.assertEqual(OrganizationMember.objects.filter(user=user, organization=org).count(), 1)
        self.assertTrue(is_org_admin(user, org.id))

    def test_prefers_active_row_over_soft_deleted_row(self) -> None:
        # 状态 A：软删行 pk 更小、活动行 pk 更大 → 必须更新活动行，软删行保持已删除
        user, org = UserFactory(), OrganizationFactory()
        removed = set_member(user, org)
        removed.soft_delete()
        active = OrganizationMember.objects.create(user=user, organization=org)
        self.assertLess(removed.pk, active.pk)

        updated = set_member(user, org, role=Role.ADMIN, source=RoleSource.SCIM)

        self.assertEqual(updated.pk, active.pk)
        updated.refresh_from_db()
        self.assertEqual(updated.role, Role.ADMIN)
        self.assertEqual(updated.role_source, RoleSource.SCIM)
        self.assertIsNotNone(updated.approved_at)
        self.assertIsNone(updated.deleted_at)
        removed.refresh_from_db()
        self.assertIsNotNone(removed.deleted_at)
        self.assertEqual(removed.role, Role.ANNOTATOR)
        self.assertEqual(OrganizationMember.objects.filter(user=user, organization=org).count(), 2)


class FactoryDefaultsTests(TestCase):
    """工厂创建的成员默认 admin + 已批准，保持既有测试的全权语义。"""

    def _assert_approved_admin(self, member: OrganizationMember) -> None:
        self.assertEqual(member.role, Role.ADMIN)
        self.assertEqual(member.role_source, RoleSource.MANUAL)
        self.assertIsNotNone(member.approved_at)
        self.assertIsNone(member.deleted_at)

    def test_user_factory_active_organization(self) -> None:
        org = OrganizationFactory()
        user = UserFactory(active_organization=org)
        self._assert_approved_admin(OrganizationMember.objects.get(user=user, organization=org))

    def test_organization_factory_created_by(self) -> None:
        org = OrganizationFactory()
        self._assert_approved_admin(OrganizationMember.objects.get(user=org.created_by, organization=org))
