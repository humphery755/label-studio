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
