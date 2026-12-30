"""OIDC 登录的 JIT 供给：claim→role 判定与建号落库（Spec §5.2）。

统一走 iam.provisioning.set_membership chokepoint；模型 import 一律函数体内。
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from iam.models import IamClaimRoleMapping, IamIdentityProvider
    from users.models import User


class ProvisioningDenied(Exception):
    """JIT 拒绝（无 email / 未知用户且 jit 关闭）；reason 供 denied 页分支文案。"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def claim_matches(claims: dict, mapping: 'IamClaimRoleMapping') -> bool:
    """claim 值匹配（标量/列表成员），claim 名缺席返回 False。"""
    value = claims.get(mapping.claim_name)
    if value is None:
        return False
    if isinstance(value, list):
        return mapping.claim_value in [str(item) for item in value]
    return str(value) == mapping.claim_value


def resolve_role(idp: 'IamIdentityProvider', claims: dict) -> str:
    """按 pk 序遍历 IdP 的 claim 映射，命中返回该行角色；无命中返回 IdP default_role。

    unit-only 行（role 为空）不参与角色解析，继续扫描后续行（Spec §7.2）。
    """
    for mapping in idp.claim_mappings.order_by('pk'):
        if not mapping.role:
            continue
        if claim_matches(claims, mapping):
            return mapping.role
    return idp.default_role


def _sync_units(idp: 'IamIdentityProvider', claims: dict, user: 'User') -> dict:
    """claim→部门 join/demote：命中行 join（oidc 来源），在场但不匹配的行 demote 其 oidc 行。

    claim 名缺席（如 scope 被砍）的行不参与 demote——防误删（Spec §7.2）。
    返回 {'joined': [unit_path...], 'removed': [unit_path...]} 供审计。
    """
    from iam.models import IamUnitMember
    from iam.roles import RoleSource

    rows = [row for row in idp.claim_mappings.order_by('pk') if row.unit_id is not None]
    joined: list[str] = []
    removed: list[str] = []
    hit_unit_ids: set[int] = set()
    for row in rows:
        if claim_matches(claims, row):
            _, created = IamUnitMember.objects.get_or_create(
                unit_id=row.unit_id, user=user, defaults={'source': RoleSource.OIDC}
            )
            hit_unit_ids.add(row.unit_id)
            if created:
                joined.append(row.unit.path)
    for row in rows:
        # claim 名在场（claims 含该键）但值不匹配 → demote 该 unit 的 oidc 行（manual/scim 不动）
        if row.unit_id in hit_unit_ids:
            continue
        if row.claim_name in claims:
            member = IamUnitMember.objects.filter(unit_id=row.unit_id, user=user, source=RoleSource.OIDC).first()
            if member is not None:
                removed.append(row.unit.path)
                member.delete()
    return {'joined': joined, 'removed': removed}


def provision_oidc_user(userinfo: dict, idp: 'IamIdentityProvider') -> 'tuple[User, bool, dict]':
    """按 IdP 配置把 userinfo 供给为组织成员，返回 (user, created, unit_effect)。

    复用既有用户（按 email）或 JIT 新建（unusable password）→ set_membership
    （source=OIDC，已批准）→ 仅当用户无活动组织时设置 active_organization
    （多组织用户保持其当前选择，防登录后被 no_organization 准入页拦死）。
    unit_effect = {'joined': [...], 'removed': [...]}：claim→部门 join/demote 的结果，供审计。
    """
    from iam.provisioning import set_membership
    from iam.roles import RoleSource
    from users.models import User

    email = userinfo.get('email')
    if not email:
        raise ProvisioningDenied('no_email')
    # iexact：IdP 返回的大小写变体必须复用既有账号（上游 filter_users_by_claims 同款语义），
    # 否则 Jane.Doe@x.com 会绕过 jane.doe@x.com 生成影子账号
    user = User.objects.filter(email__iexact=email).first()
    created = False
    if user is None:
        if not idp.jit_enabled:
            raise ProvisioningDenied('jit_disabled')
        user = User(email=email, username=email)
        user.set_unusable_password()
        user.save()
        created = True
    set_membership(user, idp.organization, role=resolve_role(idp, userinfo), source=RoleSource.OIDC, approved=True)
    unit_effect = _sync_units(idp, userinfo, user)
    from iam.audit import record

    record(
        idp.organization_id,
        'login_provision',
        source='oidc',
        user_id=user.pk,
        idp_id=idp.pk,
        rule=f'email={email}',
        detail={
            'created': created,
            'role': resolve_role(idp, userinfo),
            **{
                'joined_units': unit_effect['joined'],
                'removed_units': unit_effect['removed'],
            },
        },
    )
    if user.active_organization_id is None:
        user.active_organization = idp.organization
        user.save(update_fields=['active_organization'])
    return user, created, unit_effect


def provision_scim_user(payload: dict, idp: 'IamIdentityProvider') -> 'tuple[User, bool, str | None]':
    """SCIM POST /Users 的供给：返回 (user, created, external_id)。

    与 OIDC JIT 同语义（email 必填、iexact 复用、source=SCIM、已批准、
    active_organization 兜底），但角色恒为 IdP default_role（SCIM payload 无 claim）。
    """
    from iam.provisioning import set_membership
    from iam.roles import RoleSource
    from users.models import User

    email = payload.get('userName')
    if not email:
        raise ProvisioningDenied('no_email')
    external_id = payload.get('externalId')
    user = User.objects.filter(email__iexact=email).first()
    created = False
    if user is None:
        user = User(email=email, username=email)
        user.set_unusable_password()
        user.save()
        created = True
    # 既有成员行保持原角色与 role_source：重复供给（IdP 重试/每日同步）不得降级管理员
    from organizations.models import OrganizationMember

    existing = OrganizationMember.objects.filter(user=user, organization=idp.organization).order_by('pk')
    member = existing.filter(deleted_at__isnull=True).first() or existing.first()
    if member is not None and member.role:
        role = member.role
    else:
        role = idp.default_role
    source = (
        member.role_source
        if (member is not None and member.role_source in ('oidc', 'scim', 'saml'))
        else RoleSource.SCIM
    )
    set_membership(user, idp.organization, role=role, source=source, approved=True)
    if user.active_organization_id is None:
        user.active_organization = idp.organization
        user.save(update_fields=['active_organization'])
    if external_id:
        from iam.models import IamScimUserExternalId

        # externalId 是 IdP 侧稳定键：已存在行（可能绑在旧账号上，如映射切换
        # userName 从 username 变 email 的场景）时迁移 user 绑定，避免撞
        # (idp, external_id) 唯一约束
        row = IamScimUserExternalId.objects.filter(idp=idp, external_id=str(external_id)).first()
        if row is not None:
            if row.user_id != user.pk:
                row.user = user
                row.save(update_fields=['user'])
        else:
            IamScimUserExternalId.objects.update_or_create(
                idp=idp, user=user, defaults={'external_id': str(external_id)}
            )
    return user, created, external_id
