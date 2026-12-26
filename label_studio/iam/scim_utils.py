"""SCIM 公共工具：Bearer 鉴权与 RFC 7644 错误响应形状（Spec §5.3）。"""

import json
from typing import TYPE_CHECKING

from django.http import HttpResponse, JsonResponse

if TYPE_CHECKING:
    from iam.models import IamIdentityProvider

_ERROR_SCHEMA = 'urn:ietf:params:scim:schemas:error:2.0'


def scim_error(status: int, detail: str) -> JsonResponse:
    """RFC 7644 §3.12 error 响应：schemas/status/detail 三键。"""
    return JsonResponse({'schemas': [_ERROR_SCHEMA], 'status': str(status), 'detail': detail}, status=status)


def scim_resource(request, user_id: int, external_id, email, active) -> 'HttpResponse':
    """RFC 7643 User resource 响应（id 是平台自有标识，externalId 回传 IdP 值）。"""
    resource = {
        'schemas': ['urn:ietf:params:scim:schemas:core:2.0:User'],
        'id': str(user_id),
        'userName': email,
        'active': active,
    }
    if external_id is not None:
        resource['externalId'] = str(external_id)
    return JsonResponse(resource, json_dumps_params={'ensure_ascii': False})


def scim_bearer_auth(request) -> 'IamIdentityProvider | None':
    """Authorization: Bearer <scim_token> → 对应组织 IdP；无匹配返回 None（视图分派 401/404）。

    模型 import 函数体内（iam 模块纪律）。
    """
    from iam.models import IamIdentityProvider

    header = request.META.get('HTTP_AUTHORIZATION', '')
    parts = header.split()
    if len(parts) != 2 or parts[0].lower() != 'bearer':
        return None
    if not parts[1] or '.' in parts[1]:
        # 空 token 无意义；带 dot 分段的可转发给 JWT 中间件，不作为 SCIM 凭据
        return None
    return IamIdentityProvider.objects.filter(scim_token=parts[1]).first()


def read_json_body(request) -> dict:
    """解析 JSON 请求体；非法 JSON 返回空 dict（视图层按必填校验报 SCIM 400）。"""
    try:
        body = json.loads(request.body or b'{}')
    except (ValueError, UnicodeDecodeError):
        return {}
    return body if isinstance(body, dict) else {}
