"""类级权限规则：管理类权限收紧为活动组织管理员（Spec §7.2 / §8 身份列）。"""

from django.contrib.auth.models import AnonymousUser
from django.test import TestCase, override_settings

import core.permissions  # noqa: F401  服务器进程由视图 import 触发基线规则注册；测试进程在此显式触发
from core.permissions import all_permissions
from iam import rules as iam_rules
from iam.roles import Role
from iam.tests.utils import set_member
from organizations.tests.factories import OrganizationFactory
from users.tests.factories import UserFactory

# Spec §7.2 管理员专属权限清单（organizations.create 单列为仅超级用户；
# actions.perform 无人声明，不在表内）
SPEC_ADMIN_PERMS = [
    all_permissions.projects_create,
    all_permissions.projects_change,
    all_permissions.projects_delete,
    all_permissions.projects_reset_cache,
    all_permissions.tasks_create,
    all_permissions.tasks_change,
    all_permissions.tasks_delete,
    all_permissions.predictions_any,
    all_permissions.labels_create,
    all_permissions.labels_change,
    all_permissions.labels_delete,
    all_permissions.models_create,
    all_permissions.models_change,
    all_permissions.models_delete,
    all_permissions.model_provider_connection_create,
    all_permissions.model_provider_connection_change,
    all_permissions.model_provider_connection_delete,
    all_permissions.webhooks_view,
    all_permissions.webhooks_change,
    all_permissions.organizations_change,
    all_permissions.organizations_delete,
    all_permissions.organizations_invite,
    all_permissions.storages_view,
    all_permissions.storages_change,
    all_permissions.storages_sync,
]

# (身份, 属性名, 期望)；成员资格由 setUp 的 set_member 造，active_organization 指向该组织
IDENTITIES = [
    ('已批准标注员', 'annotator', False),
    ('待批准成员', 'pending', False),
    ('组织管理员', 'admin', True),
    ('平台超级用户', 'superuser', True),
    ('匿名用户', 'anonymous', False),
]


class AdminPermRuleTests(TestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role=Role.ANNOTATOR)
        self.pending = UserFactory(active_organization=self.org)
        set_member(self.pending, self.org, approved=False)
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role=Role.ADMIN)
        self.superuser = UserFactory(is_superuser=True)
        self.anonymous = AnonymousUser()

    def test_admin_perms_restricted_to_org_admin(self) -> None:
        for perm in SPEC_ADMIN_PERMS:
            for identity, attr, expected in IDENTITIES:
                with self.subTest(perm=perm, identity=identity):
                    self.assertEqual(getattr(self, attr).has_perm(perm), expected)

    def test_organizations_create_superuser_only(self) -> None:
        perm = all_permissions.organizations_create
        for identity, attr, expected in [
            ('已批准标注员', 'annotator', False),
            ('待批准成员', 'pending', False),
            ('组织管理员', 'admin', False),
            ('平台超级用户', 'superuser', True),
            ('匿名用户', 'anonymous', False),
        ]:
            with self.subTest(identity=identity):
                self.assertEqual(getattr(self, attr).has_perm(perm), expected)

    def test_annotation_and_view_perms_stay_open_for_annotator(self) -> None:
        # 标注员赖以工作的权限不在管理员清单里，保持上游 is_authenticated 语义
        for perm in (all_permissions.annotations_create, all_permissions.projects_view):
            with self.subTest(perm=perm):
                self.assertTrue(self.annotator.has_perm(perm))

    @override_settings(IAM_ENFORCEMENT=False)
    def test_enforcement_off_falls_open(self) -> None:
        # 谓词在调用时读开关：总闸关闭后回到上游 is_authenticated 语义（人人通过）
        self.assertTrue(self.annotator.has_perm(all_permissions.projects_create))

    @override_settings(IAM_ENFORCEMENT=False)
    def test_enforcement_off_falls_open_for_organizations_create(self) -> None:
        # 总闸关闭时 organizations.create 也回到上游 is_authenticated 语义（API POST 仍由 ALLOW_ORGANIZATION_CREATION 门控）
        self.assertTrue(self.annotator.has_perm(all_permissions.organizations_create))
        self.assertFalse(self.anonymous.has_perm(all_permissions.organizations_create))

    def test_register_is_idempotent(self) -> None:
        iam_rules.register()
        iam_rules.register()
        for perm in SPEC_ADMIN_PERMS:
            with self.subTest(perm=perm):
                self.assertFalse(self.annotator.has_perm(perm))
                self.assertTrue(self.admin.has_perm(perm))


class AdminPermListTests(TestCase):
    def test_admin_perms_matches_spec_table(self) -> None:
        self.assertEqual(set(iam_rules.ADMIN_PERMS), set(SPEC_ADMIN_PERMS))
        self.assertNotIn(all_permissions.actions_perform, iam_rules.ADMIN_PERMS)
        self.assertNotIn(all_permissions.organizations_create, iam_rules.ADMIN_PERMS)
