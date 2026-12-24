"""注册时的组织租户解析。

按邀请 token 定位组织；无 token 时依赖组织库基数决定创建首组织 / 加入唯一组织 / 拒绝。
"""

from typing import TYPE_CHECKING

from django.core.exceptions import PermissionDenied

if TYPE_CHECKING:
    from organizations.models import Organization


def invite_token_organization(token: str | None) -> 'Organization | None':
    """按 token 查所有组织并校验未过期；无 token / 查无 / 过期 → None。"""
    from organizations.models import Organization

    if not token:
        return None
    org = Organization.objects.filter(token=token).first()
    if org is None or org.is_invite_token_expired:
        return None
    return org


def resolve_signup_organization(token: str | None) -> 'Organization | None':
    """解析注册归属组织。

    有效 token → 对应组织；给的 token 非法/过期 → PermissionDenied；
    无 token → 组织库为空返回 None（调用方新建首组织）、单组织返回该组织、多组织拒绝。
    """
    org = invite_token_organization(token)
    if org is not None:
        return org
    if token:
        raise PermissionDenied('邀请链接无效或已过期')
    from organizations.models import Organization

    org_count = Organization.objects.count()
    if org_count == 0:
        return None
    if org_count == 1:
        return Organization.objects.first()
    raise PermissionDenied('注册需要组织邀请链接')
