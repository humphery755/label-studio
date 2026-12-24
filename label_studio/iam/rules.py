"""类级权限规则覆盖：管理类权限收紧为活动组织管理员（Spec §7.2）。

由 IamConfig.ready() 在进程启动时注册；IAM_ENFORCEMENT=False 时 ready 不调用 register()，
全部权限保持上游 is_authenticated 语义（§7.11）。谓词在调用时读开关，总闸关闭后放行已认证用户。
"""

from typing import TYPE_CHECKING

import rules

from core.permissions import all_permissions, make_perm
from iam.config import enforcement_enabled
from iam.roles import is_org_admin

if TYPE_CHECKING:
    from django.contrib.auth.models import AnonymousUser
    from users.models import User

# 管理员专属权限清单（Spec §7.2）；organizations.create 仅平台超级用户，单列注册
ADMIN_PERMS: list[str] = [
    all_permissions.projects_create,
    all_permissions.projects_change,
    all_permissions.projects_delete,
    all_permissions.projects_reset_cache,
    all_permissions.tasks_create,
    all_permissions.tasks_change,
    all_permissions.tasks_delete,
    all_permissions.predictions_any,
    all_permissions.labels_create,
    all_permissions.labels_change,
    all_permissions.labels_delete,
    all_permissions.models_create,
    all_permissions.models_change,
    all_permissions.models_delete,
    all_permissions.model_provider_connection_create,
    all_permissions.model_provider_connection_change,
    all_permissions.model_provider_connection_delete,
    all_permissions.webhooks_view,
    all_permissions.webhooks_change,
    all_permissions.organizations_change,
    all_permissions.organizations_delete,
    all_permissions.organizations_invite,
    all_permissions.storages_view,
    all_permissions.storages_change,
    all_permissions.storages_sync,
]


@rules.predicate
def _active_org_admin(user: 'User | AnonymousUser') -> bool:
    if user is None or not user.is_authenticated:
        return False
    if not enforcement_enabled():
        return True
    return user.is_superuser or is_org_admin(user, user.active_organization_id)


@rules.predicate
def _superuser_only(user: 'User | AnonymousUser') -> bool:
    if user is None or not user.is_authenticated:
        return False
    if not enforcement_enabled():
        return True
    return bool(user) and user.is_superuser


def register() -> None:
    """幂等：make_perm(overwrite=True) 覆盖 core/permissions.py 注册的 is_authenticated 基线。"""
    make_perm(all_permissions.organizations_create, _superuser_only, overwrite=True)
    for perm in ADMIN_PERMS:
        make_perm(perm, _active_org_admin, overwrite=True)
