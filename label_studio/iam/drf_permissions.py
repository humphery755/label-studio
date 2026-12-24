"""DRF 默认权限类：激活视图声明的 permission_required，并对非会话认证施加待批准准入门。

会话用户由中间件管辖（后续任务接入）；Token / X-Api-Key 请求在 Django 中间件层是匿名的，
只能在 DRF 权限层拦截。视图可设类属性 iam_exempt_pending = True 跳过准入门（权限判定不受影响）。
"""

from typing import TYPE_CHECKING, Any

from iam.config import enforcement_enabled
from iam.roles import has_active_membership
from rest_framework.authentication import SessionAuthentication
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.request import Request

# APIView 在类体里解析 DEFAULT_PERMISSION_CLASSES，此时 rest_framework.views 尚未初始化完，
# 本模块经设置字符串被加载，顶层 import 它会形成循环；仅供类型注解使用
if TYPE_CHECKING:
    from rest_framework.views import APIView


class ViewClassPermissionCheck(BasePermission):
    def has_permission(self, request: Request, view: 'APIView') -> bool:
        if not enforcement_enabled():
            return True
        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated:
            return True  # 匿名请求交由 IsAuthenticated 拒绝
        if not user.is_superuser and not getattr(view, 'iam_exempt_pending', False):
            org_id = user.active_organization_id
            if not has_active_membership(user, org_id) and not self._session_authenticated(request):
                raise PermissionDenied('Your account is not approved for this organization.', code='pending_approval')
        required = getattr(view, 'permission_required', None)
        if required is None:
            return True
        if isinstance(required, str):
            perm = required
        else:
            # organizations/api.py 以 label_studio.core.permissions 前缀导入，类身份与本模块不同，
            # isinstance(ViewClassPermission) 会漏判并 500（unhashable）；声明契约只有「权限串 / 按方法映射」两种
            perm = getattr(required, 'GET' if request.method == 'HEAD' else request.method, None)
        return perm is None or user.has_perm(perm)

    def _session_authenticated(self, request: Any) -> bool:
        return isinstance(getattr(request, 'successful_authenticator', None), SessionAuthentication)
