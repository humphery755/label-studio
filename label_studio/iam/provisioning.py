"""成员资格 provisioning：把用户编排进组织并设置角色与准入。

组合复用既有行（含软删行），经上游 add_user 的幂等 chokepoint 落库；降级最后一名管理员被拒绝。
"""

from typing import TYPE_CHECKING

from django.utils import timezone
from iam.roles import Role, RoleSource
from rest_framework.exceptions import ValidationError

if TYPE_CHECKING:
    from organizations.models import Organization, OrganizationMember
    from users.models import User


def assert_not_last_admin(
    organization: 'Organization', member: 'OrganizationMember', message: str = '不能降级组织内最后一名管理员'
) -> None:
    """最后一名管理员保护：member 是组织仅剩的已批准管理员时抛 ValidationError。"""
    from organizations.models import OrganizationMember

    admins = OrganizationMember.objects.filter(
        organization=organization,
        role=Role.ADMIN,
        deleted_at__isnull=True,
        approved_at__isnull=False,
    )
    if not admins.filter(pk=member.pk).exists():
        return
    if admins.count() == 1:
        raise ValidationError(message)


def set_membership(
    user: 'User',
    organization: 'Organization',
    *,
    role: Role = Role.ANNOTATOR,
    source: RoleSource = RoleSource.MANUAL,
    approved: bool = True,
) -> 'OrganizationMember':
    """把 user 在 organization 的成员行编排为指定状态并返回该行。

    先走上游 add_user 的 chokepoint（幂等 + 已关闭身份守卫），再按「活动行 → 最早的软删行（复活）
    → 新建」选择行；新建与并发插入撞部分唯一约束时重取活动行。
    """
    from django.db import IntegrityError, transaction
    from organizations.models import OrganizationMember

    added = organization.add_user(user)
    member = OrganizationMember.objects.filter(user=user, organization=organization, deleted_at__isnull=True).first()
    if member is None:
        member = OrganizationMember.objects.filter(user=user, organization=organization).order_by('pk').first()
    if member is None:
        # add_user 返回 None 且无任何成员行：只可能是「已关闭身份」被拒（有行时上面的选择必已命中）
        if added is None:
            raise ValidationError('该账号已被关闭，无法加入组织')
        try:
            with transaction.atomic():
                member = OrganizationMember.objects.create(user=user, organization=organization)
        except IntegrityError:
            member = OrganizationMember.objects.filter(
                user=user, organization=organization, deleted_at__isnull=True
            ).first()
            if member is None:
                raise

    was_admin = member.role == Role.ADMIN
    member.role = role
    member.role_source = source
    member.approved_at = timezone.now() if approved else None
    member.deleted_at = None
    if was_admin and role != Role.ADMIN:
        assert_not_last_admin(organization, member)
    member.save()
    return member
