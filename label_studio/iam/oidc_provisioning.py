"""OIDC 登录的 JIT 供给：claim→role 判定与建号落库（Spec §5.2）。

统一走 iam.provisioning.set_membership chokepoint；模型 import 一律函数体内。
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from iam.models import IamIdentityProvider


def resolve_role(idp: 'IamIdentityProvider', claims: dict) -> str:
    """按 pk 序遍历 IdP 的 claim 映射，命中返回该行角色；无命中返回 IdP default_role。"""
    for mapping in idp.claim_mappings.order_by('pk'):
        value = claims.get(mapping.claim_name)
        if value is None:
            continue
        if isinstance(value, list):
            if mapping.claim_value in [str(item) for item in value]:
                return mapping.role
        elif str(value) == mapping.claim_value:
            return mapping.role
    return idp.default_role
