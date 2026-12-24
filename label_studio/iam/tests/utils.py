"""测试夹具：按 (user, organization) 幂等设置成员角色与准入状态。"""

from typing import TYPE_CHECKING

from django.utils import timezone
from iam.roles import Role, RoleSource

if TYPE_CHECKING:
    from organizations.models import Organization, OrganizationMember
    from users.models import User


def set_member(
    user: 'User',
    organization: 'Organization',
    *,
    role: Role = Role.ANNOTATOR,
    approved: bool = True,
    source: RoleSource = RoleSource.MANUAL,
) -> 'OrganizationMember':
    """把成员行置为指定状态：优先更新活动行，没有活动行时恢复最早的软删行，都没有才新建。"""
    from organizations.models import OrganizationMember

    members = OrganizationMember.objects.filter(user=user, organization=organization)
    member = members.filter(deleted_at__isnull=True).first() or members.order_by('pk').first()
    if member is None:
        member = OrganizationMember.objects.create(user=user, organization=organization)
    member.role = role
    member.role_source = source
    member.approved_at = timezone.now() if approved else None
    member.deleted_at = None
    member.save()
    return member
