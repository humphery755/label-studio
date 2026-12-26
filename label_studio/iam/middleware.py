"""租户会话与准入中间件。"""

from collections.abc import Callable

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from iam.config import enforcement_enabled
from iam.roles import has_active_membership

_EXEMPT_PREFIXES = (
    '/user/login/',
    '/user/signup/',
    '/logout',
    '/static/',
    '/admin/',
    '/api/current-user/whoami',
    '/health/',
    '/version/',
    '/metrics/',
    '/api/iam/',
    '/oidc/',  # 登录流程端点：未认证用户本就放行，显式豁免防未来中间件语义漂移（Spec §5.2）
)

_APPROVAL_DETAILS = {
    'no_organization': 'Your account does not belong to any organization.',
    'pending_approval': 'Your account is not approved for this organization.',
}


def _is_exempt(path: str) -> bool:
    # 上游 CommonMiddlewareAppendSlashWithoutRedirect 会把无斜杠路径改写为带斜杠端点再分发，豁免需同等匹配
    return path.startswith(_EXEMPT_PREFIXES) or f'{path}/'.startswith(_EXEMPT_PREFIXES)


class TenantSessionMiddleware:
    """把会话租户设为用户当前活动组织；总闸关闭时委托上游首组织兜底行为。"""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if not enforcement_enabled():
            # organizations.middleware 顶层 import 模型，不能在模块顶层 import（避免 app 加载期循环）
            from organizations.middleware import DummyGetSessionMiddleware

            return DummyGetSessionMiddleware(self.get_response)(request)
        user = getattr(request, 'user', None)
        if user is not None and user.is_authenticated and user.active_organization_id is not None:
            request.session['organization_pk'] = user.active_organization_id
        return self.get_response(request)


class ApprovalRequiredMiddleware:
    """会话用户的组织准入闸门：待批准或未加入组织时拦截页面与 API。"""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if not enforcement_enabled() or _is_exempt(request.path):
            return self.get_response(request)
        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated or user.is_superuser:
            return self.get_response(request)
        if user.active_organization_id is None:
            return self._deny(request, 'no_organization')
        if not has_active_membership(user, user.active_organization_id):
            return self._deny(request, 'pending_approval')
        return self.get_response(request)

    def _deny(self, request: HttpRequest, code: str) -> HttpResponse:
        if request.path.startswith('/api/'):
            return JsonResponse({'detail': _APPROVAL_DETAILS[code], 'code': code}, status=403)
        return render(request, 'iam/pending_approval.html', {'code': code}, status=403)
