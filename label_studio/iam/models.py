"""IAM 自有模型：组织级 IdP 配置与 claim 映射（OIDC/SCIM 共用，Spec §5.1）。

models.py 是 iam 包内唯一允许顶层 import 模型的模块（Django 惯例）；
其余 iam 模块的模型 import 仍一律写在函数体内。
"""

from django.conf import settings
from django.db import models
from iam.roles import Role, UnitMemberSource


class IamIdentityProvider(models.Model):
    """组织级企业 IdP 配置：OIDC RP 参数 + SCIM server 令牌。"""

    organization = models.OneToOneField('organizations.Organization', on_delete=models.CASCADE, related_name='iam_idp')
    discovery_url = models.URLField(help_text='IdP 的 .well-known/openid-configuration 地址')
    client_id = models.CharField(max_length=255)
    # PKCE public client 可为空；明文存储为首版取舍（spec §5.1），admin 不回显
    client_secret = models.CharField(max_length=1024, blank=True)
    scopes = models.CharField(max_length=255, default='openid profile email')
    use_pkce = models.BooleanField(default=True)
    default_role = models.CharField(max_length=16, choices=Role.choices, default=Role.ANNOTATOR)
    # False 时未知用户（IdP 有账号但本平台无）登录被拒，渲染 denied 页
    jit_enabled = models.BooleanField(default=True)
    # SCIM Bearer；空值视为该组织的 SCIM 关闭。生成避免 dot 分段（防 JWT 中间件误判）
    scim_token = models.CharField(max_length=128, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f'IdP#{self.pk}:{self.organization_id}'


class IamOrgUnit(models.Model):
    """组织内部门树节点：物化路径 path 支撑子树判定（Spec §5.1）。"""

    organization = models.ForeignKey(
        'organizations.Organization', on_delete=models.CASCADE, related_name='iam_org_units'
    )
    # PROTECT：删除守卫在 units.delete_unit 做 400 兜底，数据库层防误删带引用的节点
    parent = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='children')
    name = models.CharField(max_length=128, help_text='部门名（禁斜杠）')
    path = models.CharField(max_length=1024, help_text="物化路径，如 '/交付部/一科'；根为 '/交付部'")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('organization', 'path')

    def __str__(self) -> str:
        return self.path


class IamUnitMember(models.Model):
    """部门成员行：source 区分 IdP 供给与手工管理（Spec §5.2）。"""

    unit = models.ForeignKey(IamOrgUnit, on_delete=models.CASCADE, related_name='iam_members')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='iam_unit_memberships')
    source = models.CharField(max_length=16, choices=UnitMemberSource.choices, default=UnitMemberSource.MANUAL)

    class Meta:
        unique_together = ('unit', 'user')

    def __str__(self) -> str:
        return f'{self.user_id}@{self.unit_id}({self.source})'


class IamUnitProjectLink(models.Model):
    """部门↔项目挂载：挂在子树任一节点的项目对树内上级成员可见（Spec §5.3）。"""

    unit = models.ForeignKey(IamOrgUnit, on_delete=models.CASCADE, related_name='project_links')
    project = models.ForeignKey('projects.Project', on_delete=models.CASCADE, related_name='iam_unit_links')

    class Meta:
        unique_together = ('unit', 'project')

    def __str__(self) -> str:
        return f'{self.unit_id} ↔ project#{self.project_id}'


class IamClaimRoleMapping(models.Model):
    """IdP claim 值 → 内部角色/部门映射（命中按 pk 序取首条；无命中落 IdP default_role）。

    role 与 unit 至少其一：role-only 行授予角色，unit-only 行做部门 join/demote（Spec §5.5）。
    """

    idp = models.ForeignKey(IamIdentityProvider, on_delete=models.CASCADE, related_name='claim_mappings')
    claim_name = models.CharField(max_length=64, help_text='如 groups / role')
    claim_value = models.CharField(max_length=255, help_text='如 ls-admins')
    role = models.CharField(max_length=16, choices=Role.choices, null=True, blank=True)
    unit = models.ForeignKey(
        IamOrgUnit, on_delete=models.SET_NULL, null=True, blank=True, related_name='claim_mappings'
    )

    class Meta:
        unique_together = ('idp', 'claim_name', 'claim_value')

    def clean(self) -> None:
        # [iam] 定制点：role/claim 双空行无语义，校验于 full_clean（管理 API 调用）
        if not self.role and self.unit_id is None:
            from rest_framework.exceptions import ValidationError

            raise ValidationError({'detail': 'role 与 unit 至少填一项'})

    def __str__(self) -> str:
        target = f'role:{self.role}' if self.role else ''
        if self.unit_id is not None:
            target = f'{target}+unit:{self.unit_id}' if target else f'unit:{self.unit_id}'
        return f'{self.claim_name}={self.claim_value} → {target}'


class IamScimGroupMapping(models.Model):
    """SCIM Group 资源注册行：display 为当前名，pk/external_id 为稳定寻址键（Spec §5.4）。

    project 与 unit 至多一个非空：group→project（旧语义）或 group→unit；均空 = 未映射注册行。
    """

    idp = models.ForeignKey(IamIdentityProvider, on_delete=models.CASCADE, related_name='group_mappings')
    scim_group_display = models.CharField(max_length=255, help_text='SCIM Group displayName（改名跟随更新）')
    external_id = models.CharField(max_length=255, null=True, blank=True, help_text='IdP 侧组稳定 ID')
    project = models.ForeignKey(
        'projects.Project', on_delete=models.CASCADE, related_name='scim_group_links', null=True, blank=True
    )
    unit = models.ForeignKey(
        IamOrgUnit, on_delete=models.SET_NULL, null=True, blank=True, related_name='scim_group_links'
    )

    class Meta:
        unique_together = (('idp', 'scim_group_display'), ('idp', 'external_id'))

    def __str__(self) -> str:
        if self.unit_id is not None:
            return f'{self.scim_group_display} → unit#{self.unit_id}'
        if self.project_id is not None:
            return f'{self.scim_group_display} → project#{self.project_id}'
        return f'{self.scim_group_display} → 未映射'


class IamAuditEvent(models.Model):
    """审计事件：append-only 历史，路径/规则为字符串快照（Spec §5.6）。"""

    organization = models.ForeignKey(
        'organizations.Organization', on_delete=models.CASCADE, related_name='iam_audit_events'
    )
    idp = models.ForeignKey(IamIdentityProvider, on_delete=models.CASCADE, null=True, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True)
    source = models.CharField(max_length=16, help_text='oidc / scim / manual')
    event = models.CharField(max_length=32)
    rule = models.CharField(max_length=255, blank=True, default='', help_text='命中规则快照')
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['organization', 'id'])]

    def __str__(self) -> str:
        return f'{self.event}[{self.source}] {self.rule}'


class IamScimUserExternalId(models.Model):
    """SCIM externalId ↔ 平台用户的映射（每 IdP 独立；IdP 侧标识寻址用）。"""

    idp = models.ForeignKey(IamIdentityProvider, on_delete=models.CASCADE, related_name='scim_external_ids')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='scim_external_ids')
    external_id = models.CharField(max_length=255)

    class Meta:
        unique_together = (('idp', 'external_id'), ('idp', 'user'))

    def __str__(self) -> str:
        return f'{self.external_id} → user#{self.user_id}'
