"""类级权限激活（permission_required）与 DRF 待批准准入门：单元 + 集成测试。"""

from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.test import TestCase, override_settings
from pydantic import BaseModel
from rest_framework.authentication import BaseAuthentication, SessionAuthentication, TokenAuthentication
from rest_framework.authtoken.models import Token
from rest_framework.exceptions import PermissionDenied
from rest_framework.request import Request
from rest_framework.test import APIClient, APIRequestFactory
from rest_framework.views import APIView

from core.permissions import ViewClassPermission, all_permissions
from iam.drf_permissions import ViewClassPermissionCheck
from iam.tests.utils import set_member
from organizations.tests.factories import OrganizationFactory
from tests.utils import signin
from users.tests.factories import UserFactory

_UNKNOWN_PERM = 'iam_test.unknown_permission'


class _PlainAPIView(APIView):
    """无 permission_required 声明的视图。"""


class _ProjectViewAPIView(APIView):
    permission_required = all_permissions.projects_view


class _UnknownPermAPIView(APIView):
    permission_required = _UNKNOWN_PERM


class _MethodPermAPIView(APIView):
    permission_required = ViewClassPermission(POST=all_permissions.projects_create)


class _UnknownPostPermAPIView(APIView):
    permission_required = ViewClassPermission(POST=_UNKNOWN_PERM)


class _UnknownGetPermAPIView(APIView):
    permission_required = ViewClassPermission(GET=_UNKNOWN_PERM)


class _ExemptPendingAPIView(APIView):
    iam_exempt_pending = True


class _ShadowViewClassPermission(BaseModel):
    """与 ViewClassPermission 同形但类身份不同的替身（organizations/api.py 走 label_studio.core 前缀导入）。"""

    GET: str | None = None
    POST: str | None = None


class _ShadowPostPermAPIView(APIView):
    permission_required = _ShadowViewClassPermission(POST=_UNKNOWN_PERM)


class ViewClassPermissionCheckTests(TestCase):
    """直接调用 has_permission：kill switch、permission_required 判定与准入门。"""

    def setUp(self) -> None:
        self.check = ViewClassPermissionCheck()
        self.factory = APIRequestFactory()
        self.org = OrganizationFactory()
        # 工厂默认：admin + 已批准成员资格
        self.member = UserFactory(active_organization=self.org)
        self.pending = UserFactory(active_organization=self.org)
        set_member(self.pending, self.org, approved=False)
        self.superuser = UserFactory(is_superuser=True)
        self.lonely = UserFactory()  # 无组织、无成员资格

    def _request(
        self,
        user: AbstractBaseUser | AnonymousUser,
        authenticator: BaseAuthentication | None = None,
        method: str = 'get',
    ) -> Request:
        request = getattr(self.factory, method)('/api/projects/')
        request.user = user
        if authenticator is not None:
            request.successful_authenticator = authenticator
        return request

    # --- kill switch：总闸关闭时一切放行 ---

    @override_settings(IAM_ENFORCEMENT=False)
    def test_kill_switch_bypasses_gate_and_permission(self) -> None:
        request = self._request(self.pending, TokenAuthentication())
        self.assertIs(self.check.has_permission(request, _UnknownPermAPIView()), True)

    # --- 认证前置 ---

    def test_anonymous_deferred_to_is_authenticated(self) -> None:
        request = self._request(AnonymousUser())
        self.assertIs(self.check.has_permission(request, _UnknownPermAPIView()), True)

    # --- permission_required 判定 ---

    def test_view_without_permission_required_allows(self) -> None:
        request = self._request(self.member, TokenAuthentication())
        self.assertIs(self.check.has_permission(request, _PlainAPIView()), True)

    def test_single_string_permission_granted(self) -> None:
        request = self._request(self.member, TokenAuthentication())
        self.assertIs(self.check.has_permission(request, _ProjectViewAPIView()), True)

    def test_single_string_permission_denied(self) -> None:
        request = self._request(self.member, TokenAuthentication())
        self.assertIs(self.check.has_permission(request, _UnknownPermAPIView()), False)

    def test_view_class_permission_resolves_declared_method(self) -> None:
        post = self._request(self.member, TokenAuthentication(), method='post')
        self.assertIs(self.check.has_permission(post, _MethodPermAPIView()), True)
        # GET 未声明 → None 放行
        get = self._request(self.member, TokenAuthentication())
        self.assertIs(self.check.has_permission(get, _MethodPermAPIView()), True)
        # POST 声明了未知权限 → 拒绝
        post_unknown = self._request(self.member, TokenAuthentication(), method='post')
        self.assertIs(self.check.has_permission(post_unknown, _UnknownPostPermAPIView()), False)

    def test_head_falls_back_to_get_permission(self) -> None:
        head = self._request(self.member, TokenAuthentication(), method='head')
        self.assertIs(self.check.has_permission(head, _UnknownGetPermAPIView()), False)
        # 仅声明 POST 时 HEAD 取不到 GET 权限 → 放行
        head_post_only = self._request(self.member, TokenAuthentication(), method='head')
        self.assertIs(self.check.has_permission(head_post_only, _UnknownPostPermAPIView()), True)

    def test_method_mapping_judged_by_contract_not_class_identity(self) -> None:
        # organizations/api.py 以 label_studio.core.permissions 前缀导入，类身份不同；按方法映射的判别不能走 isinstance
        post = self._request(self.member, TokenAuthentication(), method='post')
        self.assertIs(self.check.has_permission(post, _ShadowPostPermAPIView()), False)
        get = self._request(self.member, TokenAuthentication())
        self.assertIs(self.check.has_permission(get, _ShadowPostPermAPIView()), True)

    def test_options_is_allowed(self) -> None:
        options = self._request(self.member, TokenAuthentication(), method='options')
        self.assertIs(self.check.has_permission(options, _UnknownGetPermAPIView()), True)

    # --- 待批准准入门：仅拦截非会话认证 ---

    def test_pending_member_with_token_denied(self) -> None:
        request = self._request(self.pending, TokenAuthentication())
        with self.assertRaises(PermissionDenied) as ctx:
            self.check.has_permission(request, _PlainAPIView())
        self.assertEqual(ctx.exception.detail.code, 'pending_approval')

    def test_pending_member_with_session_allowed(self) -> None:
        request = self._request(self.pending, SessionAuthentication())
        self.assertIs(self.check.has_permission(request, _ProjectViewAPIView()), True)

    def test_superuser_without_membership_allowed(self) -> None:
        request = self._request(self.superuser, TokenAuthentication())
        self.assertIs(self.check.has_permission(request, _UnknownPermAPIView()), True)

    def test_exempt_pending_view_skips_gate(self) -> None:
        request = self._request(self.pending, TokenAuthentication())
        self.assertIs(self.check.has_permission(request, _ExemptPendingAPIView()), True)

    def test_missing_active_organization_denied(self) -> None:
        request = self._request(self.lonely, TokenAuthentication())
        with self.assertRaises(PermissionDenied) as ctx:
            self.check.has_permission(request, _PlainAPIView())
        self.assertEqual(ctx.exception.detail.code, 'pending_approval')

    def test_approved_member_with_token_allowed(self) -> None:
        request = self._request(self.member, TokenAuthentication())
        self.assertIs(self.check.has_permission(request, _ProjectViewAPIView()), True)


class DrfAdmissionGateApiTests(TestCase):
    """全请求链路：token 请求受准入门拦截，session 请求交给中间件。"""

    def setUp(self) -> None:
        self.org = OrganizationFactory()
        # JWT 旗标默认开启，组织默认禁用 legacy token；开启后 Token 头才可用（与 conftest 夹具同法）
        self.org.jwt.legacy_api_tokens_enabled = True
        self.org.jwt.save()
        self.pending = UserFactory(active_organization=self.org)
        set_member(self.pending, self.org, approved=False)
        self.approved = UserFactory(active_organization=self.org)
        # User post_save 信号已自动建 token（brief 的 Token.objects.create 会撞唯一约束，改为取现成的）
        self.pending_token = Token.objects.get(user=self.pending).key
        self.approved_token = Token.objects.get(user=self.approved).key

    def test_pending_member_token_request_is_403(self) -> None:
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {self.pending_token}')
        response = client.get('/api/projects/')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data['detail'].code, 'pending_approval')

    def test_approved_member_token_request_is_200(self) -> None:
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f'Token {self.approved_token}')
        response = client.get('/api/projects/')
        self.assertEqual(response.status_code, 200)

    def test_session_pending_user_whoami_is_200(self) -> None:
        # 真实登录流程：force_login 不写 session['last_login']，会被不活跃超时中间件立刻登出；
        # whoami 自带 permission_classes，不走默认权限类，session 用户由中间件管辖
        client = APIClient()
        self.assertEqual(signin(client, self.pending.email, 'testpassword').status_code, 302)
        response = client.get('/api/current-user/whoami')
        self.assertEqual(response.status_code, 200)
