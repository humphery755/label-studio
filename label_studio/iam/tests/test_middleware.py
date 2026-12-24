"""租户会话中间件、准入中间件与待批准页：集成测试。"""

import time

from django.conf import settings
from django.test import Client, TestCase, override_settings

from iam.tests.utils import set_member
from organizations.models import Organization
from organizations.tests.factories import OrganizationFactory
from users.models import User
from users.tests.factories import UserFactory

_PENDING_TITLE = '账号待管理员批准'
_NO_ORG_TITLE = '账号尚未加入任何组织'


def _login(client: Client, user: User) -> None:
    """force_login 不写 session['last_login']，会被不活跃超时中间件立即登出；按真实登录补齐。"""
    client.force_login(user)
    session = client.session
    session['last_login'] = time.time()
    session.save()
    client.cookies[settings.SESSION_COOKIE_NAME] = session.session_key


class ApprovalRequiredMiddlewareTests(TestCase):
    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.pending = UserFactory(active_organization=self.org)
        set_member(self.pending, self.org, approved=False)
        self.approved = UserFactory(active_organization=self.org)
        self.superuser = UserFactory(is_superuser=True)
        self.lonely = UserFactory()  # 无 active_organization、无成员资格

    def test_pending_member_page_returns_403_with_pending_template(self) -> None:
        _login(self.client, self.pending)
        response = self.client.get('/projects/')
        self.assertEqual(response.status_code, 403)
        self.assertTemplateUsed(response, 'iam/pending_approval.html')
        self.assertContains(response, _PENDING_TITLE, status_code=403)
        self.assertContains(response, '/logout', status_code=403)
        self.assertNotContains(response, _NO_ORG_TITLE, status_code=403)

    def test_pending_member_api_returns_403_with_pending_code(self) -> None:
        _login(self.client, self.pending)
        response = self.client.get('/api/projects/')
        self.assertEqual(response.status_code, 403)
        payload = response.json()
        self.assertEqual(payload['code'], 'pending_approval')
        self.assertTrue(payload['detail'])

    def test_user_without_organization_page_returns_403_with_no_organization_copy(self) -> None:
        _login(self.client, self.lonely)
        response = self.client.get('/projects/')
        self.assertEqual(response.status_code, 403)
        self.assertTemplateUsed(response, 'iam/pending_approval.html')
        self.assertContains(response, _NO_ORG_TITLE, status_code=403)
        self.assertContains(response, '/logout', status_code=403)
        self.assertNotContains(response, _PENDING_TITLE, status_code=403)

    def test_user_without_organization_api_returns_403_with_no_organization_code(self) -> None:
        _login(self.client, self.lonely)
        response = self.client.get('/api/projects/')
        self.assertEqual(response.status_code, 403)
        payload = response.json()
        self.assertEqual(payload['code'], 'no_organization')
        self.assertTrue(payload['detail'])

    def test_active_organization_without_membership_is_pending_approval(self) -> None:
        # 有 active_organization 但查无已批准成员行：按待批准处理，而非 no_organization
        user = UserFactory()
        user.active_organization = self.org
        user.save(update_fields=['active_organization'])
        _login(self.client, user)
        response = self.client.get('/api/projects/')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()['code'], 'pending_approval')

    def test_approved_member_passes(self) -> None:
        _login(self.client, self.approved)
        self.assertEqual(self.client.get('/projects/').status_code, 200)
        self.assertEqual(self.client.get('/api/projects/').status_code, 200)

    def test_superuser_passes(self) -> None:
        _login(self.client, self.superuser)
        self.assertEqual(self.client.get('/projects/').status_code, 200)
        self.assertEqual(self.client.get('/api/projects/').status_code, 200)

    def test_anonymous_user_passes(self) -> None:
        response = self.client.get('/projects/')
        self.assertEqual(response.status_code, 302)

    def test_exempt_paths_pass_for_pending_member(self) -> None:
        _login(self.client, self.pending)
        cases = [
            ('/user/login/', 302),
            ('/user/signup/', 302),
            ('/logout', 200),
            ('/admin/', 302),
            ('/health/', 200),
            ('/metrics/', 200),
            ('/api/current-user/whoami', 200),
        ]
        for path, expected_status in cases:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, expected_status)

    def test_exempt_paths_without_trailing_slash_pass_for_pending_member(self) -> None:
        # 上游 CommonMiddlewareAppendSlashWithoutRedirect 把无斜杠路径按带斜杠端点 404 改写后重新分发
        _login(self.client, self.pending)
        for path in ('/user/login', '/user/signup'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 302)

    @override_settings(IAM_ENFORCEMENT=False)
    def test_kill_switch_allows_pending_member(self) -> None:
        _login(self.client, self.pending)
        self.assertEqual(self.client.get('/projects/').status_code, 200)


class TenantSessionMiddlewareTests(TestCase):
    def setUp(self) -> None:
        self.first_org = OrganizationFactory()
        self.second_org = OrganizationFactory()
        self.user = UserFactory(active_organization=self.second_org)

    def test_session_organization_pk_uses_active_organization(self) -> None:
        _login(self.client, self.user)
        response = self.client.get('/projects/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.session['organization_pk'], self.second_org.id)
        self.assertNotEqual(self.client.session['organization_pk'], self.first_org.id)

    def test_no_active_organization_leaves_session_untouched(self) -> None:
        user = UserFactory()
        _login(self.client, user)
        response = self.client.get('/projects/')
        self.assertEqual(response.status_code, 403)  # ApprovalRequiredMiddleware 拦截，而非兜底首组织
        self.assertNotIn('organization_pk', self.client.session)
        user.refresh_from_db()
        self.assertIsNone(user.active_organization_id)

    @override_settings(IAM_ENFORCEMENT=False)
    def test_kill_switch_delegates_to_upstream_dummy_middleware(self) -> None:
        user = UserFactory()
        _login(self.client, user)
        response = self.client.get('/projects/')
        self.assertEqual(response.status_code, 200)
        first_org = Organization.objects.first()
        self.assertIsNotNone(first_org)
        self.assertEqual(self.client.session['organization_pk'], first_org.id)
        user.refresh_from_db()
        self.assertEqual(user.active_organization_id, first_org.id)
