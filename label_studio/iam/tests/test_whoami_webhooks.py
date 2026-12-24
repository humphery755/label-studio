"""Task 10：whoami 权限真实化 + webhooks 显式权限类移除回归。

whoami 的 permissions 必须反映用户真实持有权限；webhooks 视图恢复默认权限类后，
permission_required 与待批准准入门对 token 请求生效。
"""

from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from core.permissions import all_permissions
from iam.roles import Role
from iam.tests.utils import set_member
from organizations.tests.factories import OrganizationFactory
from projects.models import ProjectMember
from projects.tests.factories import ProjectFactory
from users.tests.factories import UserFactory


class WhoamiPermissionsTests(APITestCase):
    """whoami 返回用户真实持有权限，而非全量权限。"""

    def setUp(self) -> None:
        self.org = OrganizationFactory()
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role=Role.ANNOTATOR)
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role=Role.ADMIN)
        self.superuser = UserFactory(is_superuser=True)

    def _whoami_permissions(self, user) -> list[str]:
        self.client.force_authenticate(user=user)
        response = self.client.get('/api/current-user/whoami')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return response.data['permissions']

    def test_annotator_permissions_are_truthful(self) -> None:
        permissions = set(self._whoami_permissions(self.annotator))
        # 标注员没有管理类权限，但仍然依赖 annotation/查看类权限
        self.assertNotIn(all_permissions.projects_change, permissions)
        self.assertNotIn(all_permissions.webhooks_view, permissions)
        self.assertIn(all_permissions.annotations_create, permissions)

    def test_admin_has_change_permissions(self) -> None:
        permissions = set(self._whoami_permissions(self.admin))
        self.assertIn(all_permissions.projects_change, permissions)
        self.assertIn(all_permissions.webhooks_view, permissions)

    def test_superuser_has_all_permissions(self) -> None:
        permissions = set(self._whoami_permissions(self.superuser))
        all_perms = {value for _, value in all_permissions}
        self.assertTrue(all_perms.issubset(permissions))


class WebhooksPermissionApiTests(APITestCase):
    """webhooks 视图恢复默认权限类后 permission_required 与准入门生效。"""

    def setUp(self) -> None:
        self.org = OrganizationFactory()
        # 组织默认禁用 legacy token；开启后 Token 头才可用（与 conftest 夹具同法）
        self.org.jwt.legacy_api_tokens_enabled = True
        self.org.jwt.save()
        self.annotator = UserFactory(active_organization=self.org)
        set_member(self.annotator, self.org, role=Role.ANNOTATOR)
        self.admin = UserFactory(active_organization=self.org)
        set_member(self.admin, self.org, role=Role.ADMIN)
        self.pending = UserFactory(active_organization=self.org)
        set_member(self.pending, self.org, approved=False)
        self.project = ProjectFactory(organization=self.org)
        # 标注员被分配到项目：对象级检查通过，POST 是否被拒完全取决于类级 webhooks.change 规则
        ProjectMember.objects.create(user=self.annotator, project=self.project, enabled=True)
        # 待批准成员用 legacy token 调 webhooks → 准入门拦截
        self.pending_token = Token.objects.get(user=self.pending).key

    def _token_client(self, token: str) -> APITestCase:
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {token}')
        return self.client

    def test_annotator_get_webhooks_is_403(self) -> None:
        self.client.force_authenticate(user=self.annotator)
        response = self.client.get('/api/webhooks/')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_annotator_post_webhooks_is_403(self) -> None:
        self.client.force_authenticate(user=self.annotator)
        payload = {'url': 'https://example.com/hook', 'project': self.project.id}
        response = self.client.post('/api/webhooks/', data=payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_get_webhooks_is_200(self) -> None:
        self.client.force_authenticate(user=self.admin)
        response = self.client.get('/api/webhooks/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_admin_post_webhooks_is_201(self) -> None:
        self.client.force_authenticate(user=self.admin)
        payload = {'url': 'https://example.com/hook', 'project': self.project.id}
        response = self.client.post('/api/webhooks/', data=payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_pending_member_token_get_webhooks_is_403(self) -> None:
        self._token_client(self.pending_token)
        response = self.client.get('/api/webhooks/')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['detail'].code, 'pending_approval')