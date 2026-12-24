"""租户感知的注册流程：集成测试（POST /user/signup/）。"""

from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone
from organizations.models import Organization, OrganizationMember
from organizations.tests.factories import OrganizationFactory
from users.models import User

from iam.roles import Role


@override_settings(ORG_INVITE_EXPIRATION_DAYS=30)
class SignupEnrollmentTests(TestCase):
    """注册把用户按组织解析结果编排：创建者 admin+批准，既有组织待批准加入。"""

    def _signup(self, *, token: str | None = None, email: str = 'signup@example.com') -> object:
        url = f'/user/signup/?token={token}' if token is not None else '/user/signup/'
        return self.client.post(
            url, {'email': email, 'password': 'StrongPassw0rd!', 'allow_newsletters': False}
        )

    def test_no_org_creates_creator_admin_approved(self) -> None:
        response = self._signup()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get('/api/projects/').status_code, 200)
        user = User.objects.get(email='signup@example.com')
        org = Organization.objects.get()
        member = OrganizationMember.objects.get(user=user, organization=org)
        self.assertEqual(member.role, Role.ADMIN)
        self.assertIsNotNone(member.approved_at)

    def test_single_org_joins_as_pending_annotator(self) -> None:
        OrganizationFactory()

        response = self._signup()

        self.assertEqual(response.status_code, 302)
        # 待批准用户在项目页被准入门拦截
        self.assertEqual(self.client.get('/projects/').status_code, 403)
        user = User.objects.get(email='signup@example.com')
        org = Organization.objects.get()
        member = OrganizationMember.objects.get(user=user, organization=org)
        self.assertEqual(member.role, Role.ANNOTATOR)
        self.assertIsNone(member.approved_at)

    def test_valid_token_joins_target_org_pending(self) -> None:
        OrganizationFactory()
        target = OrganizationFactory()

        response = self._signup(token=target.token)

        self.assertEqual(response.status_code, 302)
        user = User.objects.get(email='signup@example.com')
        member = OrganizationMember.objects.get(user=user, organization=target)
        self.assertEqual(member.role, Role.ANNOTATOR)
        self.assertIsNone(member.approved_at)
        self.assertEqual(user.active_organization, target)

    def test_multiple_orgs_without_token_returns_403(self) -> None:
        OrganizationFactory()
        OrganizationFactory()

        response = self._signup()

        self.assertEqual(response.status_code, 403)
        # 组织解析在保存用户之前失败，不得留下无成员资格的孤儿用户
        self.assertFalse(User.objects.filter(email='signup@example.com').exists())

    @override_settings(DISABLE_SIGNUP_WITHOUT_LINK=False)
    def test_invalid_token_returns_403(self) -> None:
        OrganizationFactory()

        response = self._signup(token='no-such-token')

        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(email='signup@example.com').exists())

    @override_settings(DISABLE_SIGNUP_WITHOUT_LINK=False)
    def test_expired_token_returns_403(self) -> None:
        org = OrganizationFactory()
        org.token_expires_at = timezone.now() - timedelta(days=1)
        org.save(update_fields=['token_expires_at'])

        response = self._signup(token=org.token)

        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(email='signup@example.com').exists())

    @override_settings(DISABLE_SIGNUP_WITHOUT_LINK=True)
    def test_valid_token_allows_signup_when_link_required(self) -> None:
        org = OrganizationFactory()

        response = self._signup(token=org.token)

        self.assertEqual(response.status_code, 302)
        self.assertTrue(User.objects.filter(email='signup@example.com').exists())
        user = User.objects.get(email='signup@example.com')
        member = OrganizationMember.objects.get(user=user, organization=org)
        self.assertEqual(member.role, Role.ANNOTATOR)
        self.assertIsNone(member.approved_at)

    @override_settings(DISABLE_SIGNUP_WITHOUT_LINK=True)
    def test_missing_token_rejected_when_link_required(self) -> None:
        OrganizationFactory()

        response = self._signup()

        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(email='signup@example.com').exists())
