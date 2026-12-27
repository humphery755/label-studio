"""组织成员角色枚举与判定函数。

本模块禁止在顶层 import 任何模型：organizations/models.py 与 projects/models.py 会经 settings 钩子反向加载 iam，
模型 import 只能写在函数体内（TYPE_CHECKING 块只供类型检查器解析注解，运行时不会执行）。
"""

from typing import TYPE_CHECKING

from django.db import models

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser
    from organizations.models import OrganizationMember
    from users.models import User


class Role(models.TextChoices):
    ADMIN = 'admin', 'Administrator'
    ANNOTATOR = 'annotator', 'Annotator'


class RoleSource(models.TextChoices):
    MANUAL = 'manual', 'Manual'
    OIDC = 'oidc', 'OIDC'
    SAML = 'saml', 'SAML'
    SCIM = 'scim', 'SCIM'
    API = 'api', 'API'


class UnitMemberSource(models.TextChoices):
    """部门成员行的来源：SCIM/OIDC 供给行随 IdP 联动，manual 行只受管理员管理。"""

    MANUAL = 'manual', 'Manual'
    OIDC = 'oidc', 'OIDC'
    SCIM = 'scim', 'SCIM'


def active_membership(user: 'User | AnonymousUser', organization_id: int | None) -> 'OrganizationMember | None':
    """未删除、已批准的成员资格；未认证用户恒为 None。

    结果缓存在 user 实例上（每个请求的用户实例独立，缓存作用域即请求级）：whoami 的
    permissions 枚举逐权限走 rules 谓词，同一成员查询会被重复触发数十次（N+1）。
    """
    from organizations.models import OrganizationMember

    if not user.is_authenticated:
        return None
    cache = getattr(user, '_iam_membership_cache', None)
    if cache is None:
        cache = {}
        user._iam_membership_cache = cache
    if organization_id not in cache:
        cache[organization_id] = OrganizationMember.objects.filter(
            user=user, organization_id=organization_id, deleted_at__isnull=True, approved_at__isnull=False
        ).first()
    return cache[organization_id]


def has_active_membership(user: 'User | AnonymousUser', organization_id: int | None) -> bool:
    """仅成员身份（任何角色）。"""
    return active_membership(user, organization_id) is not None


def is_org_admin(user: 'User | AnonymousUser', organization_id: int | None) -> bool:
    """平台超级用户恒 True；否则要求活动成员且 role == ADMIN。"""
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    membership = active_membership(user, organization_id)
    return membership is not None and membership.role == Role.ADMIN
