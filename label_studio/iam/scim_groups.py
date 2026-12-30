"""SCIM 2.0 Groups 端点：组资源注册表 + 成员操作（Spec §7.1）。

从 scim_views.py 拆出（单文件 <1000 行纪律）；URL 与视图名保持不变。
寻址解析稳定键优先：externalId → 我方 pk → displayName（向后兼容）。
"""

from urllib.parse import unquote

from django.http import HttpResponse, JsonResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from iam.scim_utils import read_json_body, scim_error
from iam.scim_views import _authenticate, _load_user

_GROUP_SCHEMA = 'urn:ietf:params:scim:schemas:core:2.0:Group'
_LIST_RESPONSE_SCHEMA = 'urn:ietf:params:scim:api:messages:2.0:ListResponse'


def resolve_group(idp, *, external_id: str | None = None, ident: str | None = None):
    """稳定键优先解析注册行：externalId → 数字 pk → displayName。"""
    from iam.models import IamScimGroupMapping

    if external_id:
        row = IamScimGroupMapping.objects.filter(idp=idp, external_id=external_id).first()
        if row is not None:
            return row
    if ident:
        ident = unquote(ident)
        if ident.isdigit():
            row = IamScimGroupMapping.objects.filter(idp=idp, pk=int(ident)).first()
            if row is not None:
                return row
        return IamScimGroupMapping.objects.filter(idp=idp, scim_group_display=ident).first()
    return None


def _rename_display(idp, row, new_display: str):
    """displayName 变化 → 跟随更新 + 审计；撞唯一约束返回 409（陈旧行需管理员清理）。"""
    from django.db import IntegrityError

    if new_display and new_display != row.scim_group_display:
        old = row.scim_group_display
        row.scim_group_display = new_display
        try:
            row.save(update_fields=['scim_group_display'])
        except IntegrityError:
            return scim_error(409, '该显示名已被其它组注册行占用，请清理陈旧行')
        from iam.audit import record

        record(
            idp.organization_id,
            'scim_group_rename',
            source='scim',
            idp_id=idp.pk,
            rule=f'{old} → {new_display}',
            detail={'old': old, 'new': new_display},
        )
    return None


def _apply_to_user(idp, row, user_pk: str, enabled: bool) -> None:
    """按行目标分派：project → ProjectMember 开关；unit → 部门成员增删；均空 no-op。"""
    user = _load_user(int(user_pk))
    if user is None:
        return

    if row.unit_id is not None:
        from iam.audit import record
        from iam.models import IamUnitMember
        from iam.roles import UnitMemberSource

        if enabled:
            _, created = IamUnitMember.objects.get_or_create(
                unit_id=row.unit_id, user=user, defaults={'source': UnitMemberSource.SCIM}
            )
            if created:
                record(
                    idp.organization_id,
                    'scim_group_member_add',
                    source='scim',
                    user_id=user.pk,
                    idp_id=idp.pk,
                    rule=f'{row.scim_group_display}(#{row.pk}) → unit#{row.unit_id}',
                    detail={'group': row.scim_group_display, 'unit_id': row.unit_id},
                )
        else:
            deleted, _ = IamUnitMember.objects.filter(
                unit_id=row.unit_id, user=user, source=UnitMemberSource.SCIM
            ).delete()
            if deleted:
                record(
                    idp.organization_id,
                    'scim_group_member_remove',
                    source='scim',
                    user_id=user.pk,
                    idp_id=idp.pk,
                    rule=f'{row.scim_group_display}(#{row.pk}) → unit#{row.unit_id}',
                    detail={'group': row.scim_group_display, 'unit_id': row.unit_id},
                )
        return

    if row.project_id is not None:
        from iam.roles import has_active_membership
        from projects.models import ProjectMember

        if enabled and not has_active_membership(user, idp.organization_id):
            return  # 非组织成员：拒绝该成员但不让整个请求失败（部分成功语义）
        member = ProjectMember.objects.filter(project_id=row.project_id, user=user).first()
        if member is None:
            if enabled:
                ProjectMember.objects.create(project_id=row.project_id, user=user, enabled=True)
        else:
            member.enabled = enabled
            member.save(update_fields=['enabled'])


@method_decorator(csrf_exempt, name='dispatch')
class ScimGroupsView(View):
    """POST 建/幂等重推（201/200）；PATCH 成员增删与改名；GET 调试视图。"""

    def post(self, request):
        idp, error = _authenticate(request)
        if error:
            return error
        payload = read_json_body(request)
        display = payload.get('displayName')
        if not display:
            return scim_error(400, '缺少必需字段 displayName')
        external_id = str(payload.get('externalId')) if payload.get('externalId') else None
        row = resolve_group(idp, external_id=external_id, ident=display)
        created = row is None
        if created:
            from django.db import IntegrityError
            from iam.models import IamScimGroupMapping

            try:
                row = IamScimGroupMapping.objects.create(idp=idp, scim_group_display=display, external_id=external_id)
            except IntegrityError:
                # M7：resolve 落空与 create 之间的并发窗口——同 display 已被抢先注册
                return scim_error(409, '该显示名已被其它组注册行占用，请清理陈旧行')
        else:
            renamed = _rename_display(idp, row, display)
            if renamed is not None:
                return renamed
            if external_id and row.external_id != external_id:
                row.external_id = external_id
                row.save(update_fields=['external_id'])
        added = self._apply_members(idp, row, payload.get('members') or [])
        body = {
            'schemas': [_GROUP_SCHEMA],
            'id': str(row.pk),
            'displayName': row.scim_group_display,
            'members': added,
        }
        if row.external_id:
            body['externalId'] = row.external_id
        return JsonResponse(body, json_dumps_params={'ensure_ascii': False}, status=201 if created else 200)

    def patch(self, request, display: str | None = None):
        idp, error = _authenticate(request)
        if error:
            return error
        payload = read_json_body(request)
        external_id = str(payload.get('externalId')) if payload.get('externalId') else None
        row = resolve_group(idp, external_id=external_id, ident=display or payload.get('displayName'))
        if row is None:
            return scim_error(404, '未注册的组')
        renamed = _rename_display(idp, row, payload.get('displayName'))
        if renamed is not None:
            return renamed
        add, remove = self._parse_operations(payload)
        for value in add:
            _apply_to_user(idp, row, value, enabled=True)
        for value in remove:
            _apply_to_user(idp, row, value, enabled=False)
        return HttpResponse(status=204)

    def put(self, request, display: str | None = None):
        """PUT 全量更新（Authentik 组更新路径）：未注册则注册（201），
        已注册按 displayName 改名 + members 整体对齐（成员增开、缺移除）。"""
        idp, error = _authenticate(request)
        if error:
            return error
        payload = read_json_body(request)
        new_display = payload.get('displayName')
        if not new_display:
            return scim_error(400, '缺少必需字段 displayName')
        external_id = str(payload.get('externalId')) if payload.get('externalId') else None
        row = resolve_group(idp, external_id=external_id, ident=display or new_display)
        if row is None:
            from django.db import IntegrityError
            from iam.models import IamScimGroupMapping

            try:
                row = IamScimGroupMapping.objects.create(
                    idp=idp, scim_group_display=new_display, external_id=external_id
                )
            except IntegrityError:
                return scim_error(409, '该显示名已被其它组注册行占用，请清理陈旧行')
            created = True
        else:
            created = False
            renamed = _rename_display(idp, row, new_display)
            if renamed is not None:
                return renamed
            if external_id and row.external_id != external_id:
                row.external_id = external_id
                row.save(update_fields=['external_id'])
        members = payload.get('members') or []
        added = self._apply_members(idp, row, members)
        body = {
            'schemas': [_GROUP_SCHEMA],
            'id': str(row.pk),
            'displayName': row.scim_group_display,
            'members': added,
        }
        if row.external_id:
            body['externalId'] = row.external_id
        return JsonResponse(body, json_dumps_params={'ensure_ascii': False}, status=201 if created else 200)

    def get(self, request, display: str | None = None):
        """调试用途：集合返回注册行清单；单个返回组目标状态。"""
        idp, error = _authenticate(request)
        if error:
            return error
        if not display:
            from iam.models import IamScimGroupMapping

            rows = IamScimGroupMapping.objects.filter(idp=idp).order_by('pk')
            groups = [
                {'id': str(row.pk), 'displayName': row.scim_group_display, 'externalId': row.external_id}
                for row in rows
            ]
            return JsonResponse({'schemas': [_LIST_RESPONSE_SCHEMA], 'totalResults': len(groups), 'itemsPerPage': len(groups),
             'startIndex': 1, 'Resources': groups})
        row = resolve_group(idp, ident=display)
        if row is None:
            return scim_error(404, '未注册的组')
        return JsonResponse({'schemas': [_GROUP_SCHEMA], 'id': str(row.pk), 'displayName': row.scim_group_display})

    def delete(self, request, display: str | None = None):
        """删除注册/映射行（平台删项目组 → IdP 删组 → SCIM DELETE）；不存在幂等 204。

        级联语义：IamScimGroupMapping 是注册行即映射行（project FK 指向本行，
        删行不级联删除项目/成员），残留的 ProjectMember 关系由后续 SCIM 推送
        或管理员手工清理——与 Users DELETE 的软删语义一致，不做隐式成员清洗。
        """
        idp, error = _authenticate(request)
        if error:
            return error
        external_id = request.GET.get('externalId') or None
        row = resolve_group(idp, external_id=external_id, ident=display)
        if row is None:
            return HttpResponse(status=204)  # 不存在视为已删除（与 Users DELETE 对齐）
        name, pk = row.scim_group_display, row.pk
        row.delete()
        from iam.audit import record

        record(
            idp.organization_id,
            'scim_group_delete',
            source='scim',
            idp_id=idp.pk,
            rule=name,
            detail={'group': name, 'mapping_pk': pk},
        )
        return HttpResponse(status=204)

    @staticmethod
    def _parse_operations(payload) -> tuple[list[str], list[str]]:
        # RFC 7644 op 大小写不敏感（Entra 发送 "Add"/"Remove"）
        add, remove = [], []
        for op in payload.get('Operations') or []:
            if not isinstance(op, dict):
                continue
            path = (op.get('path') or '').strip()
            operation = str(op.get('op') or '').lower()
            if path == 'members' and operation in ('add', 'remove'):
                for item in op.get('value') or []:
                    if isinstance(item, dict) and item.get('value'):
                        (add if operation == 'add' else remove).append(str(item['value']))
        return add, remove

    @staticmethod
    def _apply_members(idp, row, members) -> list[dict]:
        added = []
        for item in members:
            if isinstance(item, dict) and item.get('value'):
                user = _load_user(int(item['value'])) if str(item['value']).isdigit() else None
                if user is None:
                    continue
                _apply_to_user(idp, row, str(user.pk), enabled=True)
                added.append({'value': str(user.pk)})
        return added
