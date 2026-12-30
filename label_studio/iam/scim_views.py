"""SCIM 2.0 Users 端点（RFC 7644 子集，Spec §5.3）；Groups 见 scim_groups.py。

Bearer token 定位组织；停用 = 软删成员行（经 assert_not_last_admin 保护），
恢复 = set_membership（chokepoint）重建活动资格。
模型 import 一律函数体内。
"""

import re
from urllib.parse import unquote

from django.http import HttpResponse, JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from iam.oidc_provisioning import ProvisioningDenied, provision_scim_user
from iam.scim_utils import read_json_body, scim_bearer_auth, scim_error
from rest_framework.exceptions import ValidationError

_USER_SCHEMA = 'urn:ietf:params:scim:schemas:core:2.0:User'
_LIST_RESPONSE_SCHEMA = 'urn:ietf:params:scim:api:messages:2.0:ListResponse'


def _authenticate(request):
    """Bearer → IdP；无凭据 401，全站未启用 SCIM 404。"""
    from iam.models import IamIdentityProvider

    idp = scim_bearer_auth(request)
    if idp is not None:
        return idp, None
    if IamIdentityProvider.objects.exclude(scim_token='').exists():
        return None, scim_error(401, 'SCIM Bearer token 无效')
    return None, scim_error(404, 'SCIM 未启用')


def _member_row(user, idp):
    """该用户在该组织的成员行（活动行优先，软删行次之）；无则 None。"""
    from organizations.models import OrganizationMember

    rows = OrganizationMember.objects.filter(user=user, organization=idp.organization).order_by('pk')
    return rows.filter(deleted_at__isnull=True).first() or rows.first()


def _is_active(user, idp) -> bool:
    from organizations.models import OrganizationMember

    return OrganizationMember.objects.filter(
        user=user, organization_id=idp.organization_id, deleted_at__isnull=True, approved_at__isnull=False
    ).exists()


def _user_resource(user, idp, external_id=None) -> dict:
    resource = {
        'schemas': [_USER_SCHEMA],
        'id': str(user.pk),
        'userName': user.email,
        'active': _is_active(user, idp),
    }
    if external_id is not None:
        resource['externalId'] = str(external_id)
    return resource


def _deactivate(user, idp):
    """软删成员行；返回 None 或 scim_error（保护触发时）。"""
    from iam.provisioning import assert_not_last_admin
    from rest_framework.exceptions import ValidationError

    member = _member_row(user, idp)
    if member is None or member.deleted_at is not None:
        return None  # 无成员资格或已停用：幂等成功
    try:
        assert_not_last_admin(idp.organization, member)
    except ValidationError:
        return scim_error(400, '不能停用组织内最后一名管理员')
    # 走上游 canonical soft_delete：连带 task_lock 清理与 active_organization 重指（FIT-3313）
    member.soft_delete()
    member.approved_at = None
    member.save(update_fields=['approved_at'])
    return None


def _activate(user, idp):
    """恢复成员资格（chokepoint 重建活动行）。"""
    from iam.provisioning import set_membership
    from iam.roles import RoleSource

    member = _member_row(user, idp)
    role = member.role if (member is not None and member.role) else idp.default_role
    set_membership(user, idp.organization, role=role, source=RoleSource.SCIM, approved=True)


def _parse_filter(raw_filter: str) -> tuple[str, str] | None:
    """仅支持 `userName eq "<email>"` / `externalId eq "<pk>"` 精确匹配。"""
    match = re.fullmatch(r'\s*(userName|externalId)\s+eq\s+"([^"]*)"\s*', raw_filter or '')
    return (match.group(1), match.group(2)) if match else None


def _load_user(user_id: int):
    from users.models import User

    return User.objects.filter(pk=user_id).first()


@method_decorator(csrf_exempt, name='dispatch')
class ScimUsersView(View):
    """POST 创建/幂等复用；GET 仅 filter 精确匹配（Okta/Entra 刚性需求）。"""

    def post(self, request):
        idp, error = _authenticate(request)
        if error:
            return error
        try:
            user, created, external_id = provision_scim_user(read_json_body(request), idp)
        except ProvisioningDenied:
            return scim_error(400, '缺少必需字段 userName（邮箱）')
        except ValidationError as exc:
            detail = str(exc).strip('[]\'"') or '操作被安全保护拦截'
            return scim_error(400, f'不能变更组织内最后一名管理员（{detail}）')
        from iam.audit import record

        record(
            idp.organization_id,
            'scim_user_provision',
            source='scim',
            user_id=user.pk,
            idp_id=idp.pk,
            rule=f'userName={user.email}',
            detail={'created': created, 'external_id': external_id},
        )
        response = JsonResponse(_user_resource(user, idp, external_id), json_dumps_params={'ensure_ascii': False})
        response.status_code = 201 if created else 200
        return response

    def get(self, request):
        idp, error = _authenticate(request)
        if error:
            return error
        parsed = _parse_filter(unquote(request.GET.get('filter', '')))
        if parsed is None and request.GET.get('filter', ''):
            return scim_error(400, '仅支持 userName eq 或 externalId eq 精确匹配')
        if parsed is None:
            # 无 filter：全量列表（IdP discover/分页拉取，Authentik SCIM outbound 不发 filter）
            from organizations.models import OrganizationMember

            members = (
                OrganizationMember.objects.filter(organization=idp.organization, deleted_at__isnull=True)
                .select_related('user')
            )
            resources = [
                _user_resource(m.user, idp, external_id=_stored_external_id(m.user, idp)) for m in members
            ]
            return JsonResponse(
                {'schemas': [_LIST_RESPONSE_SCHEMA], 'totalResults': len(resources), 'itemsPerPage': len(resources),
                 'startIndex': 1, 'Resources': resources}
            )
        field, value = parsed
        user = None
        if field == 'userName' and value:
            user = _load_user_by_email(value)
        elif field == 'externalId':
            from iam.models import IamScimUserExternalId

            row = IamScimUserExternalId.objects.filter(idp=idp, external_id=value).select_related('user').first()
            user = row.user if row else (_load_user(int(value)) if value.isdigit() else None)
        if user is None:
            return JsonResponse(
                {'schemas': [_LIST_RESPONSE_SCHEMA], 'totalResults': 0, 'itemsPerPage': 0, 'startIndex': 1, 'Resources': []}
            )
        return JsonResponse(
            {
                'schemas': [_LIST_RESPONSE_SCHEMA],
                'totalResults': 1,
                'itemsPerPage': 1,
                'startIndex': 1,
                'Resources': [_user_resource(user, idp, external_id=_stored_external_id(user, idp))],
            }
        )


def _stored_external_id(user, idp):
    from iam.models import IamScimUserExternalId

    row = IamScimUserExternalId.objects.filter(idp=idp, user=user).first()
    return row.external_id if row else None


def _load_user_by_email(email: str):
    from users.models import User

    return User.objects.filter(email__iexact=email).first()


@method_decorator(csrf_exempt, name='dispatch')
class ScimUserDetailView(View):
    """GET 单资源；PUT 全量更新（Authentik 更新路径）；PATCH 整体 replace active；DELETE 等价 active=false（均幂等）。"""

    def get(self, request, user_id: int):
        idp, error = _authenticate(request)
        if error:
            return error
        user = _load_user(user_id)
        if user is None:
            return scim_error(404, '用户不存在')
        return JsonResponse(_user_resource(user, idp), json_dumps_params={'ensure_ascii': False})

    def put(self, request, user_id: int):
        """PUT 全量更新：userName 与既有邮箱一致才采纳（邮箱冲突时仅同步 active，
        保持 LS 账号唯一——SCIM 映射服务不迁移邮箱归属）。"""
        idp, error = _authenticate(request)
        if error:
            return error
        user = _load_user(user_id)
        if user is None:
            return scim_error(404, '用户不存在')
        payload = read_json_body(request)
        email = payload.get('userName')
        active = payload.get('active')
        if email and email.lower() == (user.email or '').lower():
            # 邮箱一致：只按 active 开关成员资格
            if active is True:
                _activate(user, idp)
            elif active is False:
                blocked = _deactivate(user, idp)
                if blocked is not None:
                    return blocked
        elif active is False:
            blocked = _deactivate(user, idp)
            if blocked is not None:
                return blocked
        # 其余（active 缺省/邮箱冲突）：幂等返回现状资源
        return JsonResponse(_user_resource(user, idp), json_dumps_params={'ensure_ascii': False})

    def patch(self, request, user_id: int):
        idp, error = _authenticate(request)
        if error:
            return error
        user = _load_user(user_id)
        if user is None:
            return scim_error(404, '用户不存在')
        active = _extract_active(read_json_body(request))
        if active is None:
            return scim_error(400, '仅支持整体 replace active')
        if active:
            _activate(user, idp)
        else:
            blocked = _deactivate(user, idp)
            if blocked is not None:
                return blocked
        return JsonResponse(_user_resource(user, idp), json_dumps_params={'ensure_ascii': False})

    def delete(self, request, user_id: int):
        idp, error = _authenticate(request)
        if error:
            return error
        user = _load_user(user_id)
        if user is not None:
            blocked = _deactivate(user, idp)
            if blocked is not None:
                return blocked
        # 不存在或已停用：幂等 204
        return HttpResponse(status=204)


def _extract_active(payload: dict):
    """PatchOp 里唯一支持的语义：replace active（整体替换）。

    RFC 7644 §3.5.2 的 op 大小写不敏感——Entra 实际发送 "Replace"。
    """
    for op in payload.get('Operations') or []:
        if not isinstance(op, dict) or str(op.get('op') or '').lower() != 'replace':
            continue
        value = op.get('value')
        if isinstance(value, dict) and 'active' in value:
            return bool(value['active'])
        if 'active' in (op.get('path') or ''):
            return bool(value)
    return None


@method_decorator(csrf_exempt, name='dispatch')
class ScimServiceProviderConfigView(View):
    """SCIM ServiceProviderConfig（RFC 7643 §5）：服务端能力声明。

    Authentik SCIM client 初始化时 GET 该端点（404 走全 false fallback 也能同步，
    但显式声明消除告警并明确 patch 支持）。
    """

    def get(self, request):
        _, error = _authenticate(request)
        if error:
            return error
        return JsonResponse(
            {
                'schemas': ['urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig'],
                'patch': {'supported': True},
                'bulk': {'supported': False, 'maxOperations': 0, 'maxPayloadSize': 0},
                'filter': {'supported': True, 'maxResults': 200},
                'changePassword': {'supported': False},
                'sort': {'supported': False},
                'etag': {'supported': False},
                'authenticationSchemes': [
                    {
                        'type': 'oauthbearertoken',
                        'name': 'OAuth Bearer Token',
                        'description': 'Bearer token 定位组织（SCIM 未启用时 404）',
                    }
                ],
            }
        )
