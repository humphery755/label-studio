"""租户解析与成员 provisioning：单元测试。"""

from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.test import TestCase, override_settings
from django.utils import timezone
from organizations.tests.factories import OrganizationFactory
from rest_framework import exceptions
from rest_framework.test import APITestCase
from users.tests.factories import UserFactory

from iam.provisioning import assert_not_last_admin, set_membership
from iam.roles import Role, RoleSource
from iam.tenancy import invite_token_organization, resolve_signup_organization
from iam.tests.utils import set_member


class SetMembershipTests(TestCase):
    def test_creates_active_row_by_default(self) -> None:
        user, org = UserFactory(), OrganizationFactory()
        member = set_membership(user, org)
        self.assertEqual(member.role, Role.ANNOTATOR)
        self.assertEqual(member.role_source, RoleSource.MANUAL)
        self.assertIsNotNone(member.approved_at)
        self.assertIsNone(member.deleted_at)
        member.refresh_from_db()
        self.assertEqual(member.user, user)
        self.assertEqual(member.organization, org)

    def test_revives_soft_deleted_row(self) -> None:
        # 状态 B：只有软删行 → 就地恢复，不新建行
        user, org = UserFactory(), OrganizationFactory()
        member = set_member(user, org)
        member.soft_delete()

        revived = set_membership(user, org, role=Role.ADMIN, source=RoleSource.API)

        self.assertEqual(revived.pk, member.pk)
        revived.refresh_from_db()
        self.assertIsNone(revived.deleted_at)
        self.assertEqual(revived.role, Role.ADMIN)
        self.assertEqual(revived.role_source, RoleSource.API)
        self.assertIsNotNone(revived.approved_at)
        self.assertEqual(revived.organization_id, org.id)

    def test_approved_false_leaves_approved_at_none(self) -> None:
        user, org = UserFactory(), OrganizationFactory()
        member = set_membership(user, org, approved=False)
        self.assertIsNone(member.approved_at)
        member.refresh_from_db()
        self.assertIsNone(member.approved_at)
        self.assertEqual(member.role, Role.ANNOTATOR)

    def test_demoting_last_admin_raises(self) -> None:
        # OrganizationFactory 的 created_by 是唯一已批准管理员
        org = OrganizationFactory()
        with self.assertRaises(exceptions.ValidationError) as ctx:
            set_membership(org.created_by, org, role=Role.ANNOTATOR)
        self.assertIn('不能降级组织内最后一名管理员', str(ctx.exception))

    def test_demoting_one_of_two_admins_succeeds(self) -> None:
        org = OrganizationFactory()
        other = UserFactory()
        set_member(other, org, role=Role.ADMIN)

        member = set_membership(org.created_by, org, role=Role.ANNOTATOR)

        member.refresh_from_db()
        self.assertEqual(member.role, Role.ANNOTATOR)
        self.assertIsNotNone(member.approved_at)

    def test_assert_not_last_admin_is_noop_when_not_admin(self) -> None:
        user, org = UserFactory(), OrganizationFactory()
        member = set_member(user, org, role=Role.ANNOTATOR)
        # 不抛异常即证明通过（降级非管理员成员无限制）
        assert_not_last_admin(org, member)

    def test_closed_identity_raises_and_creates_no_row(self) -> None:
        from organizations.models import OrganizationMember

        user, org = UserFactory(), OrganizationFactory()
        with patch('organizations.models._workforce_closure_blocked', return_value=True):
            with self.assertRaises(exceptions.ValidationError) as ctx:
                set_membership(user, org)
        self.assertIn('该账号已被关闭', str(ctx.exception))
        self.assertEqual(OrganizationMember.objects.filter(user=user, organization=org).count(), 0)


class InviteTokenOrganizationTests(TestCase):
    @override_settings(ORG_INVITE_EXPIRATION_DAYS=30)
    def test_none_for_falsy_token(self) -> None:
        OrganizationFactory()
        self.assertIsNone(invite_token_organization(None))
        self.assertIsNone(invite_token_organization(''))

    @override_settings(ORG_INVITE_EXPIRATION_DAYS=30)
    def test_returns_matching_active_token(self) -> None:
        org = OrganizationFactory()
        self.assertEqual(invite_token_organization(org.token), org)

    @override_settings(ORG_INVITE_EXPIRATION_DAYS=30)
    def test_none_for_unknown_token(self) -> None:
        OrganizationFactory()
        self.assertIsNone(invite_token_organization('definitely-not-a-token'))

    @override_settings(ORG_INVITE_EXPIRATION_DAYS=30)
    def test_none_for_expired_token(self) -> None:
        org = OrganizationFactory()
        org.token_expires_at = timezone.now() - timedelta(days=1)
        org.save(update_fields=['token_expires_at'])
        self.assertIsNone(invite_token_organization(org.token))

    @override_settings(ORG_INVITE_EXPIRATION_DAYS=0)
    def test_expiration_disabled_never_expires(self) -> None:
        org = OrganizationFactory()
        self.assertEqual(invite_token_organization(org.token), org)


class ResolveSignupOrganizationTests(TestCase):
    @override_settings(ORG_INVITE_EXPIRATION_DAYS=30)
    def test_invalid_token_raises(self) -> None:
        OrganizationFactory()
        with self.assertRaises(PermissionDenied):
            resolve_signup_organization('bad-token')

    @override_settings(ORG_INVITE_EXPIRATION_DAYS=30)
    def test_expired_token_raises(self) -> None:
        org = OrganizationFactory()
        org.token_expires_at = timezone.now() - timedelta(days=1)
        org.save(update_fields=['token_expires_at'])
        with self.assertRaises(PermissionDenied):
            resolve_signup_organization(org.token)

    @override_settings(ORG_INVITE_EXPIRATION_DAYS=30)
    def test_valid_token_returns_org(self) -> None:
        org = OrganizationFactory()
        self.assertEqual(resolve_signup_organization(org.token), org)

    @override_settings(ORG_INVITE_EXPIRATION_DAYS=30)
    def test_no_org_without_token_returns_none(self) -> None:
        self.assertIsNone(resolve_signup_organization(None))

    @override_settings(ORG_INVITE_EXPIRATION_DAYS=30)
    def test_single_org_without_token_returns_it(self) -> None:
        org = OrganizationFactory()
        self.assertEqual(resolve_signup_organization(None), org)

    @override_settings(ORG_INVITE_EXPIRATION_DAYS=30)
    def test_multiple_orgs_without_token_raises(self) -> None:
        OrganizationFactory()
        OrganizationFactory()
        with self.assertRaises(PermissionDenied):
            resolve_signup_organization(None)


class UserApiProvisioningTests(APITestCase):
    def test_created_user_is_approved_member(self) -> None:
        from organizations.models import OrganizationMember
        from users.models import User

        org = OrganizationFactory()
        admin = UserFactory(active_organization=org)

        self.client.force_authenticate(user=admin)
        response = self.client.post(
            '/api/users/',
            {'email': 'new-member@example.com', 'username': 'newmember', 'first_name': 'New'},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.content[:300])
        new_user = User.objects.get(email='new-member@example.com')
        member = OrganizationMember.objects.get(user=new_user, organization=org)
        self.assertIsNotNone(member.approved_at)
        self.assertEqual(member.role, Role.ANNOTATOR)
        self.assertIsNone(member.deleted_at)
