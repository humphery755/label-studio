"""项目列表可见性：按组织成员资格、角色与项目分配返回用户可见项目。"""

from typing import TYPE_CHECKING

from iam.config import enforcement_enabled
from iam.roles import has_active_membership, is_org_admin

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser
    from django.db.models import QuerySet
    from projects.models import Project
    from users.models import User


def accessible_projects(user: 'User | AnonymousUser') -> 'QuerySet[Project]':
    """用户可见的项目集合；总闸关闭时回退上游实现。"""
    if not enforcement_enabled():
        from projects.functions.access import accessible_projects as upstream_accessible_projects

        return upstream_accessible_projects(user)

    from projects.models import Project

    if not user.is_authenticated:
        return Project.objects.none()
    if user.is_superuser:
        return Project.objects.all()
    organization = user.active_organization
    if organization is None or not has_active_membership(user, organization.id):
        return Project.objects.none()
    if is_org_admin(user, organization.id):
        return Project.objects.filter(organization=organization)
    # [iam] 定制点：annotator 可见 = 直接成员 ∪ 部门子树继承（Spec §6）
    from django.db.models import Q
    from iam.units import project_ids_for_user_via_units

    unit_ids = project_ids_for_user_via_units(user, organization.id)
    return (
        Project.objects.filter(organization=organization)
        .filter(Q(members__user=user, members__enabled=True) | Q(id__in=unit_ids))
        .distinct()
    )
