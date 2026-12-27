"""IAM 管理 API：组织切换、成员审批/角色、项目成员管理（Spec §7.8）。

组织端点先以 URL 中的组织判定平台超级用户或该组织管理员（跨租户管理门禁），再执行操作；
模型 import 一律写在函数体内（iam 模块顶层不加载模型）。
"""

from typing import TYPE_CHECKING, Any

from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from iam.provisioning import assert_not_last_admin, set_membership
from iam.roles import Role, RoleSource, has_active_membership, is_org_admin
from iam.serializers import MembershipSerializer, ProjectMemberSerializer
from rest_framework import status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

if TYPE_CHECKING:
    from organizations.models import Organization, OrganizationMember
    from projects.models import Project
    from users.models import User

_ADMIN_ONLY = '只有组织管理员可以执行此操作'


def _assert_org_admin(request: Request, organization_id: int) -> None:
    """跨租户管理门禁：调用方须为平台超级用户或该组织的活动管理员。"""
    if not (request.user.is_superuser or is_org_admin(request.user, organization_id)):
        raise PermissionDenied(_ADMIN_ONLY)


def _parse_role(value: Any) -> str:
    if value not in (Role.ADMIN, Role.ANNOTATOR):
        raise ValidationError({'role': '必须是 admin 或 annotator'})
    return str(value)


def _resolve_user(data: Any) -> 'User':
    from users.models import User

    user_id = data.get('user_id')
    if user_id is not None:
        user = User.objects.filter(pk=user_id).first()
    else:
        user = User.objects.filter(email=data.get('email')).first()
    if user is None:
        raise NotFound('用户不存在')
    return user


def _get_manageable_member(request: Request, pk: int, user_pk: int) -> 'tuple[Organization, OrganizationMember]':
    """门禁通过后取目标组织的成员行。"""
    _assert_org_admin(request, pk)
    from organizations.models import Organization, OrganizationMember

    org = get_object_or_404(Organization, pk=pk)
    # [iam] 定制点：活动行+软删行并存时避免 .get() 的 MultipleObjectsReturned 500，优先活动行
    member = (
        OrganizationMember.objects.filter(organization=org, user_id=user_pk, deleted_at__isnull=True).first()
        or OrganizationMember.objects.filter(organization=org, user_id=user_pk).order_by('pk').first()
    )
    if member is None:
        from django.http import Http404

        raise Http404('组织成员不存在')
    return org, member


def _get_manageable_project(request: Request, pk: int) -> 'Project':
    """按项目所属组织判定管理权限。"""
    from projects.models import Project

    project = get_object_or_404(Project, pk=pk)
    if not (request.user.is_superuser or is_org_admin(request.user, project.organization_id)):
        raise PermissionDenied(_ADMIN_ONLY)
    return project


@extend_schema(tags=['Organizations'])
class OrganizationSwitchAPI(APIView):
    """切换当前活动组织；对准入门豁免（目标组织可能待批准）。"""

    iam_exempt_pending = True

    def post(self, request: Request, pk: int) -> Response:
        if not has_active_membership(request.user, pk):
            raise PermissionDenied('你尚未加入该组织或未被批准')
        request.user.active_organization_id = pk
        request.user.save(update_fields=['active_organization'])
        request.session['organization_pk'] = pk
        return Response({'status': 'ok', 'active_organization': pk})


@extend_schema(tags=['Organizations'])
class OrganizationMembersAPI(APIView):
    """组织成员列表（含软删行）与添加成员（幂等）。"""

    def get(self, request: Request, pk: int) -> Response:
        _assert_org_admin(request, pk)
        from organizations.models import OrganizationMember

        members = OrganizationMember.objects.filter(organization_id=pk).select_related('user').order_by('pk')
        return Response(MembershipSerializer(members, many=True).data)

    def post(self, request: Request, pk: int) -> Response:
        _assert_org_admin(request, pk)
        from organizations.models import Organization, OrganizationMember

        org = get_object_or_404(Organization, pk=pk)
        user = _resolve_user(request.data)
        role = _parse_role(request.data.get('role', Role.ANNOTATOR))
        existed = OrganizationMember.objects.filter(user=user, organization=org).exists()
        member = set_membership(user, org, role=role, source=RoleSource.API, approved=True)
        status_code = status.HTTP_200_OK if existed else status.HTTP_201_CREATED
        return Response(MembershipSerializer(member).data, status=status_code)


@extend_schema(tags=['Organizations'])
class MemberApproveAPI(APIView):
    def post(self, request: Request, pk: int, user_pk: int) -> Response:
        _org, member = _get_manageable_member(request, pk, user_pk)
        member.approved_at = timezone.now()
        member.save(update_fields=['approved_at'])
        return Response(MembershipSerializer(member).data)


@extend_schema(tags=['Organizations'])
class MemberRevokeAPI(APIView):
    def post(self, request: Request, pk: int, user_pk: int) -> Response:
        org, member = _get_manageable_member(request, pk, user_pk)
        if member.user_id == request.user.pk:
            raise ValidationError('不能撤销自己的批准')
        # 与降级/删除一致：撤销批准同样受最后一名管理员保护
        assert_not_last_admin(org, member, '不能撤销组织内最后一名管理员的批准')
        member.approved_at = None
        member.save(update_fields=['approved_at'])
        return Response(MembershipSerializer(member).data)


@extend_schema(tags=['Organizations'])
class MemberRoleAPI(APIView):
    def patch(self, request: Request, pk: int, user_pk: int) -> Response:
        org, member = _get_manageable_member(request, pk, user_pk)
        role = _parse_role(request.data.get('role'))
        if member.role == Role.ADMIN and role != Role.ADMIN:
            assert_not_last_admin(org, member)
        member.role = role
        member.save(update_fields=['role'])
        return Response(MembershipSerializer(member).data)


@extend_schema(tags=['Projects'])
class ProjectMembersAPI(APIView):
    """项目成员列表与添加（目标用户须为项目所属组织的活动成员）。"""

    def get(self, request: Request, pk: int) -> Response:
        project = _get_manageable_project(request, pk)
        from projects.models import ProjectMember

        members = ProjectMember.objects.filter(project=project).select_related('user').order_by('pk')
        return Response(ProjectMemberSerializer(members, many=True).data)

    def post(self, request: Request, pk: int) -> Response:
        project = _get_manageable_project(request, pk)
        from projects.models import ProjectMember
        from users.models import User

        user = get_object_or_404(User, pk=request.data.get('user_id'))
        if not has_active_membership(user, project.organization_id):
            raise ValidationError('该用户不是组织成员')
        member = ProjectMember.objects.filter(project=project, user=user).first()
        if member is None:
            member = ProjectMember.objects.create(project=project, user=user, enabled=True)
            status_code = status.HTTP_201_CREATED
        else:
            member.enabled = True
            member.save(update_fields=['enabled'])
            status_code = status.HTTP_200_OK
        return Response(ProjectMemberSerializer(member).data, status=status_code)


@extend_schema(tags=['Projects'])
class ProjectMemberDetailAPI(APIView):
    def delete(self, request: Request, pk: int, member_pk: int) -> Response:
        project = _get_manageable_project(request, pk)
        from projects.models import ProjectMember

        member = get_object_or_404(ProjectMember, pk=member_pk, project=project)
        member.enabled = False
        member.save(update_fields=['enabled'])
        return Response(status=status.HTTP_204_NO_CONTENT)


def _idp_payload(idp) -> dict:
    """管理界面输出形状：不含 client_secret / scim_token（只写不读）。"""
    return {
        'id': idp.pk,
        'discovery_url': idp.discovery_url,
        'client_id': idp.client_id,
        'scopes': idp.scopes,
        'use_pkce': idp.use_pkce,
        'default_role': idp.default_role,
        'jit_enabled': idp.jit_enabled,
        'has_secret': bool(idp.client_secret),
        'scim_enabled': bool(idp.scim_token),
    }


@extend_schema(tags=['Organizations'])
class OrganizationIdpAPI(APIView):
    """组织 IdP 配置的读取与保存（管理员）；密钥只写不读。"""

    def get(self, request: Request, pk: int) -> Response:
        _assert_org_admin(request, pk)
        from iam.models import IamIdentityProvider

        idp = IamIdentityProvider.objects.filter(organization_id=pk).first()
        if idp is None:
            # DRF Response(None) 渲染为空体；显式 JSON null 保持前端可解析
            from django.http import JsonResponse

            return JsonResponse(None, safe=False)
        return Response(_idp_payload(idp))

    def put(self, request: Request, pk: int) -> Response:
        _assert_org_admin(request, pk)
        from iam.models import IamIdentityProvider
        from organizations.models import Organization

        org = get_object_or_404(Organization, pk=pk)
        data = request.data
        idp = IamIdentityProvider.objects.filter(organization=org).first()
        # UI 表单只管理这五个字段：scopes/use_pkce 省略时保留既有值（防静默重置）
        kwargs = {
            'discovery_url': data.get('discovery_url'),
            'client_id': data.get('client_id'),
            'scopes': data.get('scopes') or (idp.scopes if idp else 'openid profile email'),
            'use_pkce': data.get('use_pkce', idp.use_pkce if idp else True),
            'default_role': data.get('default_role') or Role.ANNOTATOR,
            'jit_enabled': data.get('jit_enabled', True),
        }
        if not kwargs['discovery_url'] or not kwargs['client_id']:
            raise ValidationError({'detail': 'discovery_url 与 client_id 必填'})
        # 密钥只写不读：留空表示保持不变
        if data.get('client_secret'):
            kwargs['client_secret'] = data['client_secret']
        if data.get('scim_token'):
            kwargs['scim_token'] = data['scim_token']
        if idp is None:
            idp = IamIdentityProvider.objects.create(organization=org, **kwargs)
        else:
            for key, value in kwargs.items():
                setattr(idp, key, value)
            idp.save()
        return Response(_idp_payload(idp))


@extend_schema(tags=['Organizations'])
class IdpClaimMappingsAPI(APIView):
    """claim→role 映射的列表与新增（管理员）。"""

    def get(self, request: Request, pk: int) -> Response:
        _assert_org_admin(request, pk)
        from iam.models import IamClaimRoleMapping

        rows = IamClaimRoleMapping.objects.filter(idp__organization_id=pk).order_by('pk')
        return Response(
            [
                {'id': row.pk, 'claim_name': row.claim_name, 'claim_value': row.claim_value, 'role': row.role}
                for row in rows
            ]
        )

    def post(self, request: Request, pk: int) -> Response:
        _assert_org_admin(request, pk)
        from iam.models import IamClaimRoleMapping, IamIdentityProvider

        idp = get_object_or_404(IamIdentityProvider, organization_id=pk)
        data = request.data
        if not data.get('claim_name') or not data.get('claim_value'):
            raise ValidationError({'detail': 'claim_name 与 claim_value 必填'})
        row = IamClaimRoleMapping.objects.create(
            idp=idp,
            claim_name=data['claim_name'],
            claim_value=data['claim_value'],
            role=data.get('role') or Role.ANNOTATOR,
        )
        return Response(
            {'id': row.pk, 'claim_name': row.claim_name, 'claim_value': row.claim_value, 'role': row.role},
            status=status.HTTP_201_CREATED,
        )


@extend_schema(tags=['Organizations'])
class IdpClaimMappingDetailAPI(APIView):
    def delete(self, request: Request, pk: int, row_id: int) -> Response:
        _assert_org_admin(request, pk)
        from iam.models import IamClaimRoleMapping

        row = get_object_or_404(IamClaimRoleMapping, pk=row_id, idp__organization_id=pk)
        row.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(tags=['Organizations'])
class IdpGroupMappingsAPI(APIView):
    """SCIM 组→项目映射的列表与新增（管理员）。"""

    def get(self, request: Request, pk: int) -> Response:
        _assert_org_admin(request, pk)
        from iam.models import IamScimGroupMapping

        rows = IamScimGroupMapping.objects.filter(idp__organization_id=pk).select_related('project').order_by('pk')
        return Response(
            [{'id': row.pk, 'scim_group_display': row.scim_group_display, 'project': row.project_id} for row in rows]
        )

    def post(self, request: Request, pk: int) -> Response:
        _assert_org_admin(request, pk)
        from iam.models import IamIdentityProvider, IamScimGroupMapping

        idp = get_object_or_404(IamIdentityProvider, organization_id=pk)
        data = request.data
        if not data.get('scim_group_display') or not data.get('project'):
            raise ValidationError({'detail': 'scim_group_display 与 project 必填'})
        from projects.models import Project

        project = Project.objects.filter(pk=data['project']).first()
        # 跨租户完整性：映射目标必须属于当前组织，防 A 组织操纵 B 项目成员
        if project is None or project.organization_id != pk:
            raise ValidationError({'detail': '项目不存在或不属于当前组织'})
        row = IamScimGroupMapping.objects.create(
            idp=idp, scim_group_display=data['scim_group_display'], project=project
        )
        return Response(
            {'id': row.pk, 'scim_group_display': row.scim_group_display, 'project': row.project_id},
            status=status.HTTP_201_CREATED,
        )


@extend_schema(tags=['Organizations'])
class IdpGroupMappingDetailAPI(APIView):
    def delete(self, request: Request, pk: int, row_id: int) -> Response:
        _assert_org_admin(request, pk)
        from iam.models import IamScimGroupMapping

        row = get_object_or_404(IamScimGroupMapping, pk=row_id, idp__organization_id=pk)
        row.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


def _get_manageable_unit(request: Request, organization_id: int, unit_id: int):
    """管理员门 + 组织内部门（跨组织一律 404）。"""
    _assert_org_admin(request, organization_id)
    from iam.models import IamOrgUnit

    return get_object_or_404(IamOrgUnit, pk=unit_id, organization_id=organization_id)


def _org_or_404(pk: int):
    from organizations.models import Organization

    return get_object_or_404(Organization, pk=pk)


def _unit_payload(unit) -> dict:
    return {
        'id': unit.pk,
        'name': unit.name,
        'path': unit.path,
        'parent': unit.parent_id,
        'member_count': unit.iam_members.count(),
        'project_count': unit.project_links.count(),
    }


@extend_schema(tags=['Organizations'])
class OrgUnitsAPI(APIView):
    """部门树列表与新建（管理员）。"""

    def get(self, request: Request, pk: int) -> Response:
        _assert_org_admin(request, pk)
        from iam.models import IamOrgUnit

        units = IamOrgUnit.objects.filter(organization_id=pk).order_by('path')
        return Response([_unit_payload(unit) for unit in units])

    def post(self, request: Request, pk: int) -> Response:
        _assert_org_admin(request, pk)
        from iam.units import create_unit

        data = request.data
        parent = None
        if data.get('parent'):
            parent = _get_manageable_unit(request, pk, int(data['parent']))
        unit = create_unit(_org_or_404(pk), data.get('name') or '', parent=parent)
        return Response(_unit_payload(unit), status=status.HTTP_201_CREATED)


@extend_schema(tags=['Organizations'])
class OrgUnitDetailAPI(APIView):
    """部门改名/移动与删除（管理员）。"""

    def patch(self, request: Request, pk: int, unit_id: int) -> Response:
        unit = _get_manageable_unit(request, pk, unit_id)
        data = request.data
        from iam.units import move_unit, rename_unit

        if data.get('name') and data['name'] != unit.name:
            rename_unit(unit, data['name'])
        if 'parent' in data:
            parent = None
            if data['parent'] is not None:
                parent = _get_manageable_unit(request, pk, int(data['parent']))
            move_unit(unit, parent)
        unit.refresh_from_db()
        return Response(_unit_payload(unit))

    def delete(self, request: Request, pk: int, unit_id: int) -> Response:
        unit = _get_manageable_unit(request, pk, unit_id)
        from iam.units import delete_unit

        delete_unit(unit)
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(tags=['Organizations'])
class UnitProjectsAPI(APIView):
    """部门项目挂载列表与新增（管理员；目标项目须属本组织）。"""

    def get(self, request: Request, pk: int, unit_id: int) -> Response:
        unit = _get_manageable_unit(request, pk, unit_id)
        rows = unit.project_links.order_by('pk')
        return Response([{'id': row.pk, 'project': row.project_id} for row in rows])

    def post(self, request: Request, pk: int, unit_id: int) -> Response:
        unit = _get_manageable_unit(request, pk, unit_id)
        data = request.data
        if not data.get('project'):
            raise ValidationError({'detail': 'project 必填'})
        from projects.models import Project

        project = Project.objects.filter(pk=data['project']).first()
        if project is None or project.organization_id != pk:
            raise ValidationError({'detail': '项目不存在或不属于当前组织'})
        from iam.models import IamUnitProjectLink

        row, _ = IamUnitProjectLink.objects.get_or_create(unit=unit, project=project)
        return Response({'id': row.pk, 'project': row.project_id}, status=status.HTTP_201_CREATED)


@extend_schema(tags=['Organizations'])
class UnitProjectDetailAPI(APIView):
    def delete(self, request: Request, pk: int, unit_id: int, project_id: int) -> Response:
        unit = _get_manageable_unit(request, pk, unit_id)
        from iam.models import IamUnitProjectLink

        row = get_object_or_404(IamUnitProjectLink, unit=unit, project_id=project_id)
        row.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


@extend_schema(tags=['Organizations'])
class UnitMembersAPI(APIView):
    """部门成员列表与手工添加（目标用户须为组织活动成员）。"""

    def get(self, request: Request, pk: int, unit_id: int) -> Response:
        unit = _get_manageable_unit(request, pk, unit_id)
        rows = unit.iam_members.select_related('user').order_by('pk')
        return Response([{'user': row.user_id, 'email': row.user.email, 'source': row.source} for row in rows])

    def post(self, request: Request, pk: int, unit_id: int) -> Response:
        unit = _get_manageable_unit(request, pk, unit_id)
        data = request.data
        if not data.get('user_id'):
            raise ValidationError({'detail': 'user_id 必填'})
        from users.models import User

        user = User.objects.filter(pk=data['user_id']).first()
        if user is None or not has_active_membership(user, pk):
            raise ValidationError({'detail': '该用户不是组织成员'})
        from iam.models import IamUnitMember

        row, created = IamUnitMember.objects.get_or_create(unit=unit, user=user)
        payload = {'user': row.user_id, 'email': row.user.email, 'source': row.source}
        return Response(payload, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)


@extend_schema(tags=['Organizations'])
class UnitMemberDetailAPI(APIView):
    def delete(self, request: Request, pk: int, unit_id: int, user_id: int) -> Response:
        unit = _get_manageable_unit(request, pk, unit_id)
        from iam.models import IamUnitMember

        row = get_object_or_404(IamUnitMember, unit=unit, user_id=user_id)
        row.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
