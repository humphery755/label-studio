"""IAM 管理 API 路由（挂载于 core/urls.py 根 include，路径含 api/iam 与 api/projects/<pk>/iam 前缀）。

遵循本仓库约定：路由以斜杠结尾，无斜杠请求由 CommonMiddlewareAppendSlashWithoutRedirect 透明改写后分发。
"""

from django.urls import path
from iam import api, oidc_views, scim_groups, scim_views

app_name = 'iam'

urlpatterns = [
    path('api/iam/organizations/<int:pk>/switch/', api.OrganizationSwitchAPI.as_view(), name='org-switch'),
    path('api/iam/organizations/<int:pk>/members/', api.OrganizationMembersAPI.as_view(), name='org-members'),
    path(
        'api/iam/organizations/<int:pk>/members/<int:user_pk>/approve/',
        api.MemberApproveAPI.as_view(),
        name='member-approve',
    ),
    path(
        'api/iam/organizations/<int:pk>/members/<int:user_pk>/revoke/',
        api.MemberRevokeAPI.as_view(),
        name='member-revoke',
    ),
    path(
        'api/iam/organizations/<int:pk>/members/<int:user_pk>/role/',
        api.MemberRoleAPI.as_view(),
        name='member-role',
    ),
    path('api/projects/<int:pk>/iam/members/', api.ProjectMembersAPI.as_view(), name='project-members'),
    path(
        'api/projects/<int:pk>/iam/members/<int:member_pk>/',
        api.ProjectMemberDetailAPI.as_view(),
        name='project-member-detail',
    ),
    # IdP 管理 API（M3 管理界面后端）
    path('api/iam/organizations/<int:pk>/idp/', api.OrganizationIdpAPI.as_view(), name='idp-detail'),
    path('api/iam/organizations/<int:pk>/idp/claims/', api.IdpClaimMappingsAPI.as_view(), name='idp-claims'),
    path(
        'api/iam/organizations/<int:pk>/idp/claims/<int:row_id>/',
        api.IdpClaimMappingDetailAPI.as_view(),
        name='idp-claim-detail',
    ),
    path(
        'api/iam/organizations/<int:pk>/idp/groups/',
        api.IdpGroupMappingsAPI.as_view(),
        name='idp-group-mappings',
    ),
    path(
        'api/iam/organizations/<int:pk>/idp/groups/<int:row_id>/',
        api.IdpGroupMappingDetailAPI.as_view(),
        name='idp-group-mapping-detail',
    ),
    # 部门层级管理 API（Spec §8）
    path('api/iam/organizations/<int:pk>/units/', api.OrgUnitsAPI.as_view(), name='org-units'),
    path(
        'api/iam/organizations/<int:pk>/units/<int:unit_id>/',
        api.OrgUnitDetailAPI.as_view(),
        name='org-unit-detail',
    ),
    path(
        'api/iam/organizations/<int:pk>/units/<int:unit_id>/projects/',
        api.UnitProjectsAPI.as_view(),
        name='unit-projects',
    ),
    path(
        'api/iam/organizations/<int:pk>/units/<int:unit_id>/projects/<int:project_id>/',
        api.UnitProjectDetailAPI.as_view(),
        name='unit-project-detail',
    ),
    path(
        'api/iam/organizations/<int:pk>/units/<int:unit_id>/members/',
        api.UnitMembersAPI.as_view(),
        name='unit-members',
    ),
    path(
        'api/iam/organizations/<int:pk>/units/<int:unit_id>/members/<int:user_id>/',
        api.UnitMemberDetailAPI.as_view(),
        name='unit-member-detail',
    ),
    # 审计与访问来源分解（Spec §5.6/§8）
    path('api/iam/organizations/<int:pk>/audit/', api.OrgAuditAPI.as_view(), name='org-audit'),
    path('api/iam/organizations/<int:pk>/access/', api.OrgAccessExplainAPI.as_view(), name='org-access-explain'),
    # OIDC 组织级登录（Spec §5.2）：发起与回调，回调后即建立会话
    path('oidc/<int:org_pk>/login/', oidc_views.IamOidcLoginView.as_view(), name='iam-oidc-login'),
    path('oidc/<int:org_pk>/callback/', oidc_views.IamOidcCallbackView.as_view(), name='iam-oidc-callback'),
    # SCIM 2.0 供给（Spec §5.3）：Bearer token 定位组织；Groups 视图在 scim_groups.py
    path('scim/v2/Users/', scim_views.ScimUsersView.as_view(), name='scim-users'),
    path('scim/v2/ServiceProviderConfig/', scim_views.ScimServiceProviderConfigView.as_view(),
         name='scim-service-provider-config'),
    path('scim/v2/Users/<int:user_id>/', scim_views.ScimUserDetailView.as_view(), name='scim-user-detail'),
    path('scim/v2/Groups/', scim_groups.ScimGroupsView.as_view(), name='scim-groups'),
    path('scim/v2/Groups/<str:display>/', scim_groups.ScimGroupsView.as_view(), name='scim-group-detail'),
]
