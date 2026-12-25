"""organizations 0009 数据迁移：回填、软删行不动、重复活动行去重。

迁移要改 schema，而 SQLite 的 schema editor 不能在事务内使用，所以用 TransactionTestCase：
先把 organizations 退回 0008，经历史模型造数据，再升到 0009，最后用 0009 的历史模型断言。
"""

from django.db import connection, models
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.state import StateApps
from django.test import TransactionTestCase
from django.utils import timezone

BEFORE = [('organizations', '0008_organization_token_expires_at')]
AFTER = [('organizations', '0010_organizationmember_unique_active')]


def _migrate_to(targets: list[tuple[str, str]]) -> StateApps:
    return MigrationExecutor(connection).migrate(targets).apps


class Migration0009Tests(TransactionTestCase):
    def setUp(self) -> None:
        # 无论成败都把 schema 恢复到 0009，避免同一测试库里的后续用例撞上缺列的表
        self.addCleanup(_migrate_to, AFTER)

        apps = _migrate_to(BEFORE)
        User = apps.get_model('users', 'User')
        Organization = apps.get_model('organizations', 'Organization')
        OrganizationMember = apps.get_model('organizations', 'OrganizationMember')

        org_a = Organization.objects.create(title='org-a')
        org_b = Organization.objects.create(title='org-b')
        solo = User.objects.create(email='solo@example.com', username='solo')
        removed = User.objects.create(email='removed@example.com', username='removed')
        duplicated = User.objects.create(email='duplicated@example.com', username='duplicated')

        self.solo_pk: int = OrganizationMember.objects.create(user=solo, organization=org_a).pk
        soft_deleted = OrganizationMember.objects.create(user=removed, organization=org_a, deleted_at=timezone.now())
        self.removed_pk: int = soft_deleted.pk
        self.removed_at = soft_deleted.deleted_at
        # 同一用户在两个组织各有一组重复活动行：A 组 2 行，B 组 3 行
        self.group_a: list[int] = [
            OrganizationMember.objects.create(user=duplicated, organization=org_a).pk for _ in range(2)
        ]
        self.group_b: list[int] = [
            OrganizationMember.objects.create(user=duplicated, organization=org_b).pk for _ in range(3)
        ]

        self.migrated_apps = _migrate_to(AFTER)

    def _members(self) -> models.QuerySet:
        return self.migrated_apps.get_model('organizations', 'OrganizationMember').objects.all()

    def test_active_member_backfilled_as_admin(self) -> None:
        member = self._members().get(pk=self.solo_pk)
        self.assertEqual(member.role, 'admin')
        self.assertEqual(member.approved_at, member.created_at)
        self.assertIsNone(member.deleted_at)

    def test_soft_deleted_member_untouched(self) -> None:
        member = self._members().get(pk=self.removed_pk)
        self.assertEqual(member.role, 'annotator')
        self.assertIsNone(member.approved_at)
        self.assertEqual(member.deleted_at, self.removed_at)

    def test_duplicate_active_rows_soft_deleted_except_earliest(self) -> None:
        for group in (self.group_a, self.group_b):
            rows = list(self._members().filter(pk__in=group).order_by('pk'))
            earliest, later = rows[0], rows[1:]
            self.assertEqual(earliest.pk, min(group))
            self.assertIsNone(earliest.deleted_at)
            self.assertEqual(len(later), len(group) - 1)
            for row in later:
                self.assertIsNotNone(row.deleted_at)
