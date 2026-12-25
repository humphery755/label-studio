"""iam_promote 运维命令：Management command 测试。

break-glass 逃生通道：从 shell 把指定邮箱用户提权/降权到指定组织。
"""

from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from iam.roles import Role
from iam.tests.utils import set_member
from organizations.models import OrganizationMember
from organizations.tests.factories import OrganizationFactory
from users.tests.factories import UserFactory


def run(email: str, **options) -> str:
    out = StringIO()
    call_command('iam_promote', email, stdout=out, **options)
    return out.getvalue()


class IamPromoteCommandTests(TestCase):
    def test_promotes_pending_member_to_admin(self) -> None:
        user, org = UserFactory(), OrganizationFactory()
        set_member(user, org, role=Role.ANNOTATOR, approved=False)

        run(user.email)

        member = OrganizationMember.objects.get(user=user, organization=org)
        self.assertEqual(member.role, Role.ADMIN)
        self.assertIsNotNone(member.approved_at)
        self.assertIsNone(member.deleted_at)

    def test_creates_membership_and_promotes_when_none_exists(self) -> None:
        user, org = UserFactory(), OrganizationFactory()

        run(user.email)

        member = OrganizationMember.objects.get(user=user, organization=org)
        self.assertEqual(member.role, Role.ADMIN)
        self.assertIsNotNone(member.approved_at)

    def test_uses_org_option_to_target_organization(self) -> None:
        user, org_a, org_b = UserFactory(), OrganizationFactory(), OrganizationFactory()
        set_member(user, org_a, role=Role.ANNOTATOR, approved=False)

        run(user.email, org=org_b.id)

        member = OrganizationMember.objects.get(user=user, organization=org_b)
        self.assertEqual(member.role, Role.ADMIN)
        self.assertEqual(member.organization, org_b)

    def test_revoke_demotes_to_unapproved_annotator(self) -> None:
        user, org = UserFactory(), OrganizationFactory()
        set_member(user, org, role=Role.ADMIN, approved=True)

        run(user.email, revoke=True)

        member = OrganizationMember.objects.get(user=user, organization=org)
        self.assertEqual(member.role, Role.ANNOTATOR)
        self.assertIsNone(member.approved_at)

    def test_uses_active_organization_when_org_option_absent(self) -> None:
        user, org_a, org_b = UserFactory(), OrganizationFactory(), OrganizationFactory()
        user.active_organization = org_b
        user.save(update_fields=['active_organization'])

        run(user.email)

        member = OrganizationMember.objects.get(user=user, organization=org_b)
        self.assertEqual(member.role, Role.ADMIN)
        self.assertFalse(OrganizationMember.objects.filter(user=user, organization=org_a).exists())

    def test_unknown_email_raises_command_error(self) -> None:
        OrganizationFactory()
        with self.assertRaises(CommandError) as ctx:
            run('nobody@example.com')
        self.assertIn('nobody@example.com', str(ctx.exception))

    def test_revoke_last_admin_raises_command_error_with_email(self) -> None:
        """--revoke 最后一名管理员被保护拦截时，命令以 CommandError 回显邮箱而非裸异常。"""
        org = OrganizationFactory()
        admin = org.created_by
        with self.assertRaises(CommandError) as ctx:
            run(admin.email, revoke=True)
        self.assertIn(admin.email, str(ctx.exception))
        self.assertIn('最后一名管理员', str(ctx.exception))

    def test_missing_explicit_org_raises_command_error(self) -> None:
        user, _ = UserFactory(), OrganizationFactory()
        with self.assertRaises(CommandError) as ctx:
            run(user.email, org=999999)
        self.assertIn('999999', str(ctx.exception))

    def test_no_organization_exists_raises_command_error(self) -> None:
        user = UserFactory()
        with self.assertRaises(CommandError):
            run(user.email)
