# IAM 内部强制层（多租户就绪）— 设计（Spec）

日期：2026-12-24
状态：已批准（2026-12-24 用户确认；§12 三项取默认值）
参考实现：`/home/humphery/workspace/humphery755-dev/label-studio-en`（Libyan Whisper 定制，取舍见 §9）
分支：develop

## 1. 意图与动因

本仓库是 Label Studio Community Edition 的定制分支（上游 1.24.0.dev0 基线，LSO 形态）。当前状态：

- `core/permissions.py:84` 把**所有**权限规则映射为 `rules.is_authenticated`，`User.is_organization_admin()` 恒返回 True——任何注册用户即全权管理员，而部署的注册页是开放的；
- `ProjectMixin.has_permission()` 只拒绝被移出组织的成员（`projects/mixins.py:86`，注释明说 "LSO always runs a single organization, so cross-org access does not exist by design"），对象级隔离不存在；
- 视图上到处声明的 `permission_required` 属性**从未被任何代码执行**（DRF 默认权限类只有 `core.api_permissions.HasObjectPermission` 的对象级检查 + `IsAuthenticated`）；
- 多租户数据模型是现成的（所有租户数据挂 `Organization` FK、`OrganizationMember` 多对多），但会话被 `DummyGetSessionMiddleware` 钉死在第一个组织（`organizations/middleware.py:15`），注册流把所有新用户塞进第一个组织。

目标场景：自建的内部标注平台，要对接第三方认证系统（方向已确认：OIDC + SCIM），需要多租户的组织与权限强制层作为承接底座。本设计是三件子项目中的第 1 件：

1. **内部强制层（本文档）**：组织角色、准入审批、项目访问、API 层管理操作拦截、多租户上下文；
2. OIDC 登录 + claim/组 → 角色/租户映射（后续单独设计，见 §10 接缝）；
3. SCIM 2.0 用户/组供给端点（后续单独设计）。

## 2. 已定决策（对话记录）

| 决策 | 内容 |
|---|---|
| 多租户 | 采用。每个租户一个隔离的 Organization |
| 实现路线 | 钩子化定制（方案 B），不用 -en 的逐点改原文件 |
| 协议方向 | OIDC（认证）+ SCIM 2.0（供给）；支持「每租户独立 IdP」与「单 IdP + tenant claim」两种形态（子项目 2 细化） |
| 代码隔离 | 新增定制代码集中放独立目录：后端 `label_studio/iam/`，前端 `web/apps/labelstudio/src/iam/`；原文件只留接线改动（§6.2 清单） |
| -en 的取舍 | 采纳其语义（审批、项目门禁、按角色收窄 UI）；不采纳其业务功能（见 §9）；修复其已知缺陷 |

## 3. 目标 / 非目标 / 反目标

**目标**
1. `OrganizationMember` 带角色（admin / annotator）、角色来源（manual/oidc/scim/…）、准入状态（approved_at）。
2. 项目级访问：非管理员只能看到并进入被分配（`ProjectMember.enabled=True`）的项目；列表与对象两层都拦。
3. 管理类操作在 **API 层**限为组织管理员（不是只藏 UI 按钮）。
4. 标注员在项目内只能看到/修改自己的标注与草稿（own-work 限制）。
5. 准入：本地注册（含邀请链接注册）的成员，在所属组织的管理员批准前无法使用平台。
6. 多租户：用户可属多个组织并切换；管理员可把既有用户加入本组织；组织间对象级隔离；邀请链接按组织解析。
7. 迁移零行为突变：现有成员全部保持现有能力（成为 admin + 已批准）。

**非目标**
- OIDC/SAML/SCIM 的实现（只留接缝，§10）；
- 项目内细粒度角色（reviewer/manager 等 LSE RBAC）——二元角色 + own-work 足够；
- 文件存储按组织目录隔离（可选加固，另立项）；
- 配额/计费/审计报表。

**反目标**
- 把权限判定做成两套并存逻辑（本地一套、协议一套）——判定只有一个出处；
- 靠「前端隐藏」充当权限控制；
- 升级上游社区版时定制 diff 面扩大（原文件只允许 §6.2 列出的接线改动）。

## 4. 约束

- 社区定制版策略：少改原文件、能新增则新增；必须改的保持最小并标注 `# [iam] 定制点`；
- SQLite 与 PostgreSQL 双兼容（迁移全用常规 Django 迁移，无长 DDL）；
- 不新增 Python 依赖（本子项目不需要）；
- 前端遵循仓库规范：Jotai + `atomWithQuery`、`@humansignal/ui` 组件、语义 token、文件 kebab-case 同目录 `.module.css`；
- 不得为通过测试改用例数据；现有测试依赖「组织内人人可见」的，通过工厂/夹具显式赋予 admin 角色保持原语义（§7.12）。

## 5. 方案取舍

### 5.1 总路线（对话中已定）

- **A. 照搬 -en**（逐点改 `has_permission`、queryset、settings）：弃。只藏 UI 不拦 API；单租户；原文件 diff 面大；首用户需手工 shell 提升。
- **B. 钩子化 + 独立 iam app**：选。语义与 -en 一致但更严，全部逻辑集中在一个新目录。
- **C. 项目内完整角色模型（LSE RBAC 复刻）**：弃。过度设计。

### 5.2 角色字段放哪（设计者决策，用户可否决）

- **字段直接加在 `organizations.OrganizationMember`**（本设计采用）：角色判定在每个请求的热路径上，同表字段零 JOIN、单一事实源、无孤儿行风险。代价：`organizations/models.py` 加 3 个字段（约 10 行，标注定制点）+ 一个新迁移文件。
- 扩展表（iam 里 OneToOne 到 OrganizationMember）：零改原模型，但热路径多一次 JOIN/查询，且存在 profile 行缺失的静默兜底问题（违反「禁止静默降级」）。弃。

### 5.3 管理面放哪（多租户改变了 -en 的选择）

-en 用 Django admin 管审批/成员。多租户下不可行：Django admin 是全局的，给每个组织管理员发 `is_staff` 等于让 A 租户管理员在 /admin/ 里看到 B 租户的数据。因此：**组织管理员的管理面在本应用内（REST API + 前端页面）**；Django admin 只留给平台超级用户作为 break-glass。

### 5.4 类级权限的激活方式（关键发现）

`view.permission_required` 声明在仓库里是死属性（无人执行）。两个选择：

- 在 iam 里加一个 DRF 权限类 `ViewClassPermissionCheck` 并追加到 `REST_FRAMEWORK['DEFAULT_PERMISSION_CLASSES']`（1 行 settings 接线），让全部既有声明一次性生效，再用规则覆盖收紧管理类权限。**选这条**：所有视图已声明 `permission_required`，语义与上游/LSE 一致，增量最小。
- 逐视图加检查：diff 面大。弃。

激活分两步走：先激活（所有规则仍 `is_authenticated`，行为不变），再覆盖规则（行为收紧）——可分别提交、分别验证。

## 6. 架构总览

### 6.1 目录结构（全部新增）

```
label_studio/iam/
  apps.py              # AppConfig；ready() 注册规则覆盖
  config.py            # enforcement_enabled()：IAM_ENFORCEMENT 总闸
  roles.py             # Role/RoleSource 枚举、is_org_admin / active_membership / has_active_membership
  rules.py             # 管理类权限 → 组织管理员 规则覆盖（make_perm overwrite=True）
  drf_permissions.py   # ViewClassPermissionCheck（激活 permission_required + DRF 侧准入门）
  access.py            # accessible_projects（ACCESSIBLE_PROJECTS_FUNCTION 钩子实现）
  mixins.py            # ProjectMixin / AnnotationMixin 子类（settings 钩子）
  middleware.py        # TenantSessionMiddleware + ApprovalRequiredMiddleware
  functions.py         # save_user / create_organization（SAVE_USER / CREATE_ORGANIZATION 钩子实现）
  provisioning.py      # set_membership()：成员创建/角色变更唯一入口（本地注册与后续 OIDC/SCIM 共用）
  tenancy.py           # resolve_signup_organization(token) 等租户解析
  api.py               # 审批/角色/项目成员/切换组织 端点
  urls.py
  management/commands/iam_promote.py   # break-glass：命令行提权
  templates/iam/pending_approval.html
  tests/
web/apps/labelstudio/src/iam/
  hooks.ts             # useIsOrgAdmin / useIamOrganizations（atomWithQuery）
  OrgSwitcher/OrgSwitcher.tsx
  MembershipActions/MembershipActions.tsx   # PeoplePage 用的审批/角色操作
  ProjectMembers/ProjectMembers.tsx         # 项目成员管理 tab
```

（设计文档本身归 `docs/superpowers/specs/`，与本仓库 run.sh spec 的惯例一致。）

### 6.2 原文件改动清单（接线，升级上游时逐一核对）

后端（每处标注 `# [iam] 定制点`）：

| 文件 | 改动 |
|---|---|
| `core/settings/base.py` | `INSTALLED_APPS` += `'iam'`；`PROJECT_MIXIN='iam.mixins.ProjectMixin'`；`ANNOTATION_MIXIN='iam.mixins.AnnotationMixin'`；`USER_MIXIN='iam.mixins.UserMixin'`；`ACCESSIBLE_PROJECTS_FUNCTION='iam.access.accessible_projects'`；`SAVE_USER='iam.functions.save_user'`；`CREATE_ORGANIZATION='iam.functions.create_organization'`；`REST_FRAMEWORK.DEFAULT_PERMISSION_CLASSES` += `'iam.drf_permissions.ViewClassPermissionCheck'` |
| `core/settings/label_studio.py` | MIDDLEWARE 里 `organizations.middleware.DummyGetSessionMiddleware` 一行替换为 `iam.middleware.TenantSessionMiddleware`，追加 `iam.middleware.ApprovalRequiredMiddleware` |
| `core/urls.py` | +1 行 `include('iam.urls')` |
| `organizations/models.py` | OrganizationMember +3 字段（role / role_source / approved_at，见 §7.1） |
| `organizations/migrations/0009_*.py` | 新文件（字段 + 唯一约束 + 数据回填，见 §7.10）；本 app 现有迁移到 0008 |
| `users/serializers.py` | `BaseWhoAmIUserSerializer.get_permissions` 改为返回用户实际拥有的权限（1 行，前端 `useAuth().permissions` 因此变为真实值） |
| `users/api.py` | `UserAPI` 的 GET 从 `organizations_change` 改为 `organizations_view`（1 行）——否则标注员在 Data Manager 无法解析用户引用（-en 同款修复 46a3f36）；`perform_create` 的 `add_user(instance)` 改为 `iam.provisioning.set_membership(...)`（管理员建用户即已批准） |
| `organizations/api.py` | `OrganizationAPI.permission_required` 从单一字符串改为 `ViewClassPermission(GET=organizations_view, PATCH/PUT=organizations_change)`——普通成员要能 GET 自己的组织（AccountSettings 用到）；`OrganizationMemberDetailAPI.delete()` 增加组织管理员判定——预存漏洞：当前任何成员可软删其他成员（含管理员），只有自删被拦 |
| `users/views.py` | 注册视图里 `Organization.objects.first()` 的邀请 token 校验改为按 token 解析组织（调用 `iam.tenancy.resolve_signup_organization`，2-3 行） |
| `projects/api.py` | `ProjectListAPI.get_queryset` 与 `ProjectCountsListAPI.get_queryset` 的组织过滤改用 `load_func(settings.ACCESSIBLE_PROJECTS_FUNCTION)(user)`（列表可见性收口，2 处小改） |
| `webhooks/api.py` | 删除 `WebhookListAPI`（`:61`）与 `WebhookAPI`（`:134`）的显式 `permission_classes = [IsAuthenticated]`（2 行）——显式覆盖会绕过默认权限类，使 ViewClassPermissionCheck 与准入门失效；恢复后 `Webhook.has_permission` 作为对象级二道检查生效，`webhooks/models.py` 无需改动 |
| `users/tests/factories.py`、`organizations/tests/factories.py`、`tests/utils.py` | 工厂创建的成员默认 admin+已批准（保持既有测试语义）；`make_annotator` 补项目所属组织的成员资格（该工具当前把标注员建在项目组织之外，27 处调用会被成员资格判定拦下）。见 §7.12 |

前端（每处只加 import + 条件渲染，逻辑都在 iam 目录）：

| 文件 | 改动 |
|---|---|
| `web/apps/labelstudio/src/components/Menubar/Menubar.jsx` | Organization 菜单项按 `useIsOrgAdmin()` 显示；挂载 `<OrgSwitcher/>` |
| `web/apps/labelstudio/src/pages/Projects/Projects.jsx` | 创建按钮/空状态/CreateProject 弹窗按管理员显示；非管理员空态文案「未被分配项目」 |
| `web/apps/labelstudio/src/pages/Settings/index.jsx` | menuItems 按管理员过滤；新增 iam 的 ProjectMembers tab（管理员） |
| `web/apps/labelstudio/src/pages/DataManager/DataManager.jsx` | Import/Export 按钮按管理员显示 |
| `web/apps/labelstudio/src/pages/Organization/PeoplePage/*` | 用户详情面板挂 `<MembershipActions/>`（审批/角色/移除） |

## 7. 详细设计

### 7.1 角色模型

`organizations.OrganizationMember` 新增字段：

```python
# [iam] 定制点：组织成员角色与准入（判定逻辑见 label_studio/iam/roles.py）
role = models.CharField(max_length=16, choices=Role.choices, default=Role.ANNOTATOR)
role_source = models.CharField(max_length=16, choices=RoleSource.choices, default=RoleSource.MANUAL)
approved_at = models.DateTimeField(null=True, blank=True)  # None = 待批准
```

- `Role`：`ADMIN` / `ANNOTATOR`（枚举定义在 `iam/roles.py`，`organizations/models.py` 直接导入——无循环依赖）。
- `RoleSource`：`MANUAL / OIDC / SAML / SCIM / API`（对齐上游 RoleSourceEnum 预留：`core/settings/base.py:526`）。
- 字段默认值 = `annotator / manual / 未批准`（安全默认）。测试与迁移显式赋值。
- `approved_at` 为空即待批准；成员移除仍用既有 `deleted_at` 软删。
- 组织「所有者」沿用既有 `Organization.created_by` 语义（`User.own_organization`、`MemberHasOwnerPermission` 继续可用），不新增 owner 角色值。

`iam/roles.py` 判定函数（唯一判定出处，其他模块只调用不重写）：

```python
def active_membership(user, organization_id) -> OrganizationMember | None:
    """未删除、已批准的成员资格。"""

def is_org_admin(user, organization_id) -> bool:
    """平台超级用户 → True；否则 active_membership(...).role == ADMIN。"""

def has_active_membership(user, organization_id) -> bool:
    """仅成员身份（任何角色）。"""
```

`USER_MIXIN` 覆盖，但只改 `has_permission`（见 §7.3）；`get_role`、`is_annotator` 等 LSE 语义方法**不动**：两处 `get_role` 消费点（`ml_model_providers/models.py:141`、`data_manager/serializers.py:79`）都以 `lse_organizations` 是否存在区分 LSE，维持现状避免误伤。

### 7.2 权限规则（类级）

`iam/drf_permissions.py`：

```python
class ViewClassPermissionCheck(BasePermission):
    """激活视图上声明但从未执行的 permission_required；DRF 侧准入门。"""

    def has_permission(self, request, view):
        required = getattr(view, 'permission_required', None)
        if required is None:
            return True
        perm = getattr(required, request.method, None) if isinstance(required, ViewClassPermission) else required
        return perm is None or request.user.has_perm(perm)
```

- `HEAD` 按 `GET` 映射，`OPTIONS` 放行。
- DRF `@action(..., permission_required=...)` 的 kwargs 经 router 传给 `as_view()` 成为实例属性，同一读取路径即可覆盖（如 `UserAPI.avatar` 的 `avatar_any`）。
- 该类同时承担 DRF 侧准入门（§7.5）：token/JWT 认证的请求不经过 Django 会话中间件（认证发生在 DRF 层，中间件里是 AnonymousUser），在此补判「当前组织成员资格已批准」，未批准抛 403 `pending_approval`。

`iam/rules.py`（AppConfig.ready 注册；`enforcement_enabled()` 为 False 时不注册，见 §7.11）：

```python
is_org_admin_of_active = rules.predicate(
    lambda user: user.is_superuser or is_org_admin(user, user.active_organization_id)
)
for perm in ADMIN_PERMS:
    make_perm(perm, is_org_admin_of_active, overwrite=True)
make_perm(all_permissions.organizations_create, rules.is_superuser, overwrite=True)
```

类级权限无对象上下文，按**当前活动组织**判定（多租户下管理操作都发生在活动组织内；对象级端点另由 §7.3 保证「对象所在组织」的正确性）。

**管理员专属权限清单**（规则收紧后生效；每条在实现时按视图逐一核对，见 §11 audit）：

| 权限 | 覆盖的视图（示例） |
|---|---|
| `projects.create` | ProjectListAPI POST |
| `projects.change` | ProjectAPI PATCH/PUT、label config 相关、Export 全系列、`ProjectTaskDataColumnAPI` |
| `projects.delete` / `projects.reset_cache` | ProjectAPI DELETE、缓存重置 |
| `tasks.create` / `tasks.delete` / `tasks.change` | 导入、TaskAPI 写删、DM 批量动作（set ground truth 等） |
| `predictions.any` | PredictionAPI、DM 删除预测 |
| `labels.create/change/delete` | labels_manager |
| `models.create/change/delete` | ML 后端管理 |
| `model_provider_connection.create/change/delete` | Provider 连接管理 |
| `webhooks.view` / `webhooks.change` | Webhook 读写（列表会暴露回调地址） |
| `organizations.change/delete/invite` | 组织设置、成员管理、邀请 |
| `storages.view/change/sync` | 云存储 |
| `organizations.create` | 仅平台超级用户（配合既有 `ALLOW_ORGANIZATION_CREATION`） |

**保持开放**（成员可用，作用域由 queryset/对象级控制）：`organizations.view`、`projects.view`、`tasks.view`、`annotations.*`、`views.view/create/change/delete`（DM 个人视图/筛选）、`labels.view`、`models.view`、`avatar.any`、`users.token.any`。

DM 批量动作不经过 `actions.perform`（该权限无人声明）：`perform_action`（`data_manager/actions/__init__.py:158-168`）按每个动作自带的权限调 `user.has_perm`——`tasks_delete`、`tasks_change`+`annotations_delete`、`predictions_any`、`projects_change`，由上表规则收紧；`next_task` 动作用 `projects_view`，标注员保留。

**显式 `permission_classes` 的视图绕过默认权限类**（DRF 语义）：既不受 `ViewClassPermissionCheck` 约束，也不过准入门。已确认并处理：webhooks 两个视图、成员删除视图（§6.2）；其余见 §11 审计清单。

### 7.3 对象级权限

`iam/mixins.py`（经 settings 钩子替换）：

```python
class ProjectMixin(BaseProjectMixin):
    def has_permission(self, user):
        if not enforcement_enabled():
            return super().has_permission(user)
        user.project = self  # 活动日志链接（上游行为）
        if user.is_superuser:
            return True
        return has_active_membership(user, self.organization_id) and (
            is_org_admin(user, self.organization_id)
            or ProjectMember.objects.filter(user=user, project=self, enabled=True).exists()
        )
```

- 成员资格按**对象所在组织**（`self.organization_id`）判定，不是活动组织——这是跨租户对象级隔离的落点；上游约 12 处「按 ID 直取对象 + 对象检查」的端点（`tasks/api.py:586/769/1141`、`ml/api.py` MLBackend 系列、`data_import/api.py` Import/ImportPredictions/FileUpload、`io_storages/api.py` detail/sync）由此一次性封住。
- `Task.has_permission`（`tasks/models.py:412`）、`Annotation.has_permission`（`:858`）、`AnnotationDraft`、`Prediction`、`FileUpload`、Storage、`MLBackend`、`ExportMixin`（`data_export/mixins.py:62`）都委托 `project.has_permission`，随此收口。

```python
class AnnotationMixin(BaseAnnotationMixin):
    @classmethod
    def restricted_to_own_work(cls, user, project):
        if not enforcement_enabled():
            return False
        return not (user.is_superuser or is_org_admin(user, project.organization_id))

    def has_permission(self, user):
        # 对象级 own-work：标注员只能操作自己完成的标注
        if not enforcement_enabled():
            return super().has_permission(user)
        return super().has_permission(user) and (
            not Annotation.restricted_to_own_work(user, self.project) or self.completed_by_id == user.id
        )
```

- 列表级钩子链自动生效：`tasks/api.py:1159/1276` 的 `restrict_to_own_work`、`tasks/models.py:1105` 的草稿对象检查都调用被覆盖的类方法。

用户对象的写操作（`UserAPI` PATCH 声明 `organizations_view`）原对象检查只验「请求者是其活动组织的成员」（`users/mixins.py:24`），即任何成员可改任何成员的资料。`UserMixin` 子类收紧为「本人或该用户活动组织的管理员」：

```python
class UserMixin(BaseUserMixin):
    def has_permission(self, user):
        if not enforcement_enabled():
            return super().has_permission(user)
        return self.pk == user.pk or is_org_admin(user, self.active_organization_id)
```

（`GET /api/organizations/<pk>/memberships` 保持对成员开放——同组织成员名单可见是既有行为，待批准成员也一并显示；如需隐藏另议。）
- **已知边界（非目标）**：Data Manager 网格的「标注结果/完成人」列走 `data_manager/api.py:514` 自己的取数路径，不在 `restrict_to_own_work` 覆盖内——同项目标注员在 DM 表格里能看到他人标注结果的只读展示（计数、列语义依赖全量标注）。如需隐藏，需单独改 data_manager 取数，风险外溢，默认不做（见 §12 开放问题）。

### 7.4 列表可见性

`iam/access.py`：

```python
def accessible_projects(user):
    if not enforcement_enabled():
        return upstream_accessible_projects(user)  # projects.functions.access.accessible_projects
    if user.is_superuser:
        return Project.objects.all()
    org = user.active_organization
    if org is None or not has_active_membership(user, org.id):
        return Project.objects.none()
    if is_org_admin(user, org.id):
        return Project.objects.filter(organization=org)
    return Project.objects.filter(organization=org, members__user=user, members__enabled=True).distinct()
```

- 消费方：DM（`data_manager/functions.py:30` 经 settings 钩子）、predictions 列表（`filter_accessible`）、`ProjectListAPI`/`ProjectCountsListAPI`（改用此函数，§6.2）。
- 与上游不同点：非管理员按 `ProjectMember.enabled` 过滤；待批准成员返回空集（双保险，中间件已拦）。

### 7.5 准入（审批）

- `iam/middleware.py:ApprovalRequiredMiddleware`（Django 侧）：已认证用户的活动组织成员资格 `approved_at` 为空 → API 返回 403 JSON `{'detail': ..., 'code': 'pending_approval'}`；页面渲染 `iam/templates/iam/pending_approval.html`（含登出链接）。豁免路径：`/user/login/`、`/user/signup/`、`/logout`、`/static/`、`/admin/`、`/api/current-user/whoami`、`/health/`、`/version/`、`/metrics/`、iam 切换组织端点（避免用户卡在无权组织里）。
- `ViewClassPermissionCheck`（DRF 侧）：只对**非 session 认证**补判——legacy Token / X-Api-Key 在 Django 中间件阶段还是 AnonymousUser；Bearer JWT 由 `jwt_auth.middleware.JWTAuthenticationMiddleware` 在我们之前完成认证，中间件闸门已覆盖。超级用户豁免；iam 自身端点（切换组织等）通过视图属性豁免准入门，否则待批准用户无法切回已批准组织。
- 无任何组织成员资格的已登录用户：与待批准同路径，页面文案区分（「账号未加入任何组织」）。
- 审批动作：`POST .../members/<user_pk>/approve/` 与 `POST .../members/<user_pk>/revoke/`（组织管理员或平台超级用户）。

### 7.6 租户上下文

- `iam/middleware.py:TenantSessionMiddleware`（替换 `DummyGetSessionMiddleware`）：把 `session['organization_pk']` 设为用户当前 `active_organization`（而不是全局第一个组织）；`active_organization` 为空时不动。
- 切换组织：`POST /api/iam/organizations/<pk>/switch/` —— 校验 `has_active_membership`（已批准）后更新 `user.active_organization` 并刷新 session；前端切换后 refetch whoami + 当前页数据。
- 登录后组织解析沿用既有 `get_organization_from_request`（`core/utils/common.py:547`，session 兜底）。
- 组织（租户）创建：平台级操作——超级用户在 Django admin 建 Organization，或 `ALLOW_ORGANIZATION_CREATION` 开启后由规则（仅超级用户）放行 API 创建；首个组织由注册流自动创建（§7.7）。

### 7.7 注册与供给

`iam/functions.py` 覆盖 `SAVE_USER` / `CREATE_ORGANIZATION`（settings 钩子，原函数不动）：

- `create_organization(title, created_by, ...)`：与上游 `organizations.functions.create_organization` 相同（含 jwt 设置初始化），但创建者的 OrganizationMember 经 `provisioning.set_membership` 设 `role=ADMIN, approved_at=now`。
- `save_user(request, next_page, user_form)`：与上游 `users.functions.save_user` 相同的表单/通知流程，但：
  - 组织解析改为 `tenancy.resolve_signup_organization(token)`：有邀请 token → 按 token 在**所有**组织里找（多租户邀请链接）；无 token 且仅存在一个组织 → 加入该组织；无组织 → 创建组织（成为管理员）；多组织且无 token → 拒绝（提示需要邀请链接）；
  - 加入既有组织一律 `role=ANNOTATOR, approved_at=None`（邀请链接注册同样待批准，见 §12 开放问题）；
  - 正常 `login()`（含 session 盖章），由中间件渲染待批准页。
- `iam/provisioning.py:set_membership(user, org, *, role, source, approved)`：成员创建/角色变更的唯一写入口（含「最后一个 admin 不可降级/移除」保护），本地注册、管理 API、以及子项目 2/3 的 OIDC JIT / SCIM 供给都走它。
- `users/views.py` 的注册视图 token 预校验改为按 token 解析组织（§6.2）。
- **管理员把既有用户加入本组织**（多租户下用户加入第二个组织的唯一路径）：`POST /api/iam/organizations/<pk>/members/`，按 email 或 user_id；管理员操作即视为批准（`approved_at=now`、`role_source='api'`、默认 annotator）。注册流拒绝已登录用户，不能复用来加入第二组织。
- `POST /api/users/`（管理员建新用户）改走 `set_membership`，同样即批准。
- **命令行引导用户**（`server.py`，置 `is_staff`/`is_superuser`）：超级用户豁免准入闸门，不会被锁。
- 被移除后重新加入：`set_membership` 复用既有成员行（清 `deleted_at`、重设角色与批准状态），不为同一 (user, org) 建第二行（`find_by_user` 用 `.get()`，重复行会抛异常；`add_user` 对已存在的软删行会直接早退）。

### 7.8 管理 API（全部在 `iam/api.py`，挂 `iam/urls.py` → `/api/iam/`）

| 端点 | 方法 | 权限 |
|---|---|---|
| `/api/iam/organizations/<pk>/switch/` | POST | 已批准成员（本人） |
| `/api/iam/organizations/<pk>/members/` | GET/POST | 该组织管理员（按对象所在组织判定，非活动组织）；POST 按 email/user_id 添加**既有用户**，立即生效 |
| `/api/iam/organizations/<pk>/members/<user_pk>/approve/` | POST | 同上 |
| `/api/iam/organizations/<pk>/members/<user_pk>/revoke/` | POST | 同上 |
| `/api/iam/organizations/<pk>/members/<user_pk>/role/` | PATCH | 同上（admin/annotator） |
| `/api/projects/<pk>/iam/members/` | GET/POST | 该项目所属组织管理员 |
| `/api/projects/<pk>/iam/members/<member_pk>/` | DELETE | 同上（软禁用 enabled=False） |

- 保护：不能降级/移除组织内最后一个 admin；`Organization.created_by` 不可被移除（与上游 `UserAPI` 的 owner 语义一致）。
- 既有端点不动：`GET /api/organizations/`（列出我的组织，切换器数据源）、`GET /api/organizations/<pk>/memberships`（人员列表，前端 PeoplePage 继续用）、`OrganizationMemberDetailAPI` 删除成员（owner-only，语义保留）。

### 7.9 前端

- `hooks.ts`：`useIsOrgAdmin()` = `useAuth().permissions.can('projects.change')`（whoami 的 `permissions` 已真实化）；`useIamOrganizations()` = `atomWithQuery` 调 `GET /api/organizations/`。
- `OrgSwitcher`：挂 Menubar 用户区，列出组织、当前组织高亮、切换后 refetch whoami 与当前页查询。
- `MembershipActions`：挂 PeoplePage 用户详情面板（管理员可见）：批准/撤销、角色下拉、移除；待批准状态显示徽标。
- `ProjectMembers`：Settings 新 tab（管理员可见）：成员列表、从组织用户里搜索添加（`GET /api/users/`）、移除。
- 门控（§6.2 前端清单）：Menubar Organization 项、Projects 创建、Settings 各 tab、DM Import/Export——统一用 `useIsOrgAdmin()`。
- 待批准页：服务端模板渲染，SPA 不加载，无需前端路由。
- 用户类型 `APIUser.permissions` 已存在（`web/libs/core/src/types/user.ts`），无需新增字段。

### 7.10 迁移

`organizations/migrations/0009_organizationmember_role.py`（本 app 现有 0001–0008）：

1. AddField ×3（见 §7.1）；
2. RunPython 回填：**所有未删除成员**置 `role='admin'`、`approved_at=created_at`（今天人人全权，迁移后零行为突变——管理员可再逐个降级）；已删除成员不动；
3. AddConstraint：`UniqueConstraint(fields=['user', 'organization'], condition=Q(deleted_at__isnull=True), name='uniq_active_organization_member')`——只约束未删除行（历史软删行可并存），执行前先去重活动行（若存在）；
4. 反向：RemoveConstraint、RemoveField（回填 noop）。

**租户（组织）创建 runbook**：`Organization.created_by` 是 `OneToOneField`（`organizations/models.py:124`），同一用户只能是一个组织的创建者；`POST /api/organizations/` 的序列化器不含 `created_by`。因此租户 #2+ 的建立流程：超级用户在 Django admin 建 Organization（`created_by` 留空）→ `iam_promote <email> --org <pk>` 设首个管理员。「所有者不可移除」保护对这类组织为空，真正的兜底是「最后一个 admin 不可降级/移除」。

无其他迁移；iam app 本子项目无自有模型。SQLite/PG 均为常规操作（部分唯一索引需 SQLite ≥ 3.9）。

### 7.11 运维通道（enforcement 开关 + break-glass）

- `IAM_ENFORCEMENT` 环境变量（默认 `true`），`iam/config.py:enforcement_enabled()` 读取。为 False 时：规则不覆盖（全部回到 `is_authenticated`）、`ViewClassPermissionCheck` 直接放行、mixin/access 委托上游实现、中间件直通。部署出错时的总闸（当前部署没有超级用户，必须留此通道）。
- 超级用户（`is_superuser`）在所有闸门（规则、对象级、准入门）一律放行——命令行引导用户与 break-glass 修复都依赖这一点。
- `python label_studio/manage.py iam_promote <email> [--org <pk>]`：把成员提为 admin 并批准（无成员资格时创建）；`--revoke` 反向。容器内 `docker compose -f docker-compose.local.yml exec app label-studio iam_promote ...` 可用。

### 7.12 测试策略

- 新增 `label_studio/iam/tests/`：
  - 角色判定与规则矩阵（§8 全表）；
  - 对象级跨租户隔离回归：对 §7.3 列出的既有无组织过滤端点，断言 B 组织用户访问 A 组织对象 403/404；
  - own-work：标注员列表/对象只见自己；管理员见全部；
  - 准入中间件 + DRF 侧（token 请求也被拦）；
  - 注册三分支（首组织创建 / 邀请 token 按组织解析 / 多组织无 token 拒绝）；
  - 管理 API（审批、角色、项目成员、切换、最后管理员保护）。
- 既有测试兼容：工厂改动（§6.2）使测试用户默认 admin+已批准，保持原语义；`tests/utils.py:make_annotator`（27 处调用）当前把标注员建在项目组织之外（`create_business` 是空操作、`add_collaborator` 只写 ProjectMember），需补项目所属组织的成员资格。跑全量 `DJANGO_DB=sqlite uv run pytest label_studio -n auto`，失败按根因分类（依赖「人人可见」的用例 → 夹具显式补成员/角色；暴露真 bug → 修代码）。
- 前端：hooks 与组件单测（bun）；e2e 留给后续（§11）。

## 8. 权限矩阵（验收基准）

| 身份 | 登录/whoami | 看项目列表 | 进被分配项目 | 进未分配项目（同组织） | 跨组织对象 | 标注（自己的） | 标注（他人的） | 建项目/改设置/导入删除 | 存储/ML/webhook/导出 | 成员管理与审批 | 切换组织 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 平台超级用户 | ✅ | 全部 | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| 组织管理员 | ✅ | 本组织全部 | ✅ | ✅ | ❌（403） | ✅ | ✅ | ✅ | ✅ | ✅ | 已批准的组织 |
| 标注员（已批准） | ✅ | 仅被分配 | ✅ | ❌ | ❌ | ✅ | ❌（列表/对象/改写均拦） | ❌ | ❌ | ❌ | 已批准的组织 |
| 待批准成员 | whoami 可用，其余 403/待批准页 | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | 可切回已批准组织 |
| 被移除成员 | ✅（无组织提示） | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ | ❌ |

（DM 网格他人标注结果列的只读展示为已知边界，见 §7.3。）

## 9. 与 -en 参考实现的有意差异

| 项 | -en | 本设计 | 理由 |
|---|---|---|---|
| 管理员身份 | 全局 `is_staff` | 组织成员角色（多租户必须按组织） | is_staff 在多租户下会跨租户泄漏 |
| 审批 | `User.is_approved`（全局） | `OrganizationMember.approved_at`（按组织） | 同一身份可属多组织，准入按租户 |
| API 层拦截 | 无（UI 隐藏而已） | 类级权限激活 + 规则覆盖 | UI 隐藏不是权限控制 |
| own-work | 无（靠审核状态的只读规则） | `restricted_to_own_work` 全链路 | 不引入审核工作流也有防篡改 |
| 管理面 | Django admin | App 内 REST + 页面 | 多租户下 Django admin 全局可见，不能发给组织管理员 |
| 迁移 | 仅批准 staff（老用户被锁） | 全员保权（admin+已批准） | 零行为突变 |
| 首用户 | 手工 shell 提升 | 注册自动成为管理员+已批准 | 修掉已知坑 |
| 采纳的语义 | — | 审批、项目门禁、按角色收窄 UI | 同源 |

## 10. 为子项目 2/3 预留的接缝

### 10.1 标准协议清单

| 能力 | 协议 | 标准归属 |
|---|---|---|
| 认证 | OIDC（OpenID Connect Core 1.0），基于 OAuth 2.0（RFC 6749/6750）+ PKCE（RFC 7636）+ JWT（RFC 7519） | OpenID Foundation / IETF |
| 供给 | SCIM 2.0（RFC 7643 schema、RFC 7644 protocol） | IETF |
| 企业 IdP 备选 | SAML 2.0（仅当对接方不支持 OIDC 时） | OASIS |
| 机器访问（后续） | OAuth 2.0 Client Credentials / JWT Access Token Profile（RFC 9068） | IETF |

**不是标准、也不打算当成标准的部分**：内部角色（admin/annotator）、项目成员、审批状态是应用自身的授权模型——没有通行的开放标准能表达「某人是项目 X 的标注员」。做法是**标准协议传输 + 映射表落地**：IdP 的 group/claim → 内部角色与项目成员（SCIM Group → ProjectMember）。XACML、UMA 等授权标准不采用（与主流 IdP 互操作性差，成本高于收益）。子项目 2/3 的验收标准包含协议符合性测试（OIDC Conformance Suite、SCIM 互操作用例）。

### 10.2 接缝

- `OrganizationMember.role / role_source / approved_at` + `provisioning.set_membership()`：OIDC JIT 与 SCIM 供给统一落点（role_source=oidc/scim，approved_at 由 IdP 供给时即置）。
- `iam.tenancy`：租户解析入口（子项目 2 的 tenant claim → Organization 映射在此扩展；`Organization` 的外部键字段/slug 归子项目 2 的迁移）。
- 类级规则 + `ViewClassPermissionCheck`：子项目 2 的 claim→角色映射只改规则谓词的数据来源，不改判定结构。
- SCIM Group → ProjectMember 的映射表归子项目 3（新模型，落在 iam）。
- OIDC/SAML 登录回调需豁免 CSRF 的路径，沿用 `core/middleware.py:156` 既有 `/saml/...` 模式追加。

## 11. 留给实现者（plan 阶段逐项核对）

1. **权限声明审计（防误伤）**：对 §7.2 的每条管理员权限，grep 声明它的全部视图，确认没有标注员必需的端点被误伤（重点：`tasks.change` 的 DM 动作用途；单字符串 `permission_required` 的视图逐个检查 GET 是否需要放行）。
2. **无声明视图补漏**：找出既无 `permission_required`、又依赖弱对象检查的管理端点，补对象级判定（候选：`organizations/api.py` 部分视图、storage validate/form-layout 等辅助端点）。
3. **反向审计（防过松）**：找声明了开放权限但对象检查过弱的端点。已知并已处理：`PATCH /api/users/<pk>`（§7.3）、成员删除（§6.2）、webhooks（§6.2）。候选：`projects/api.py:537` 的 `LabelConfigValidateAPI` 为 `AllowAny`（上游既有设计，评估是否保留）。
4. **显式 `permission_classes` 清单**（绕过默认权限类与准入门，逐个确认是否应保持绕过）：`data_import/api.py:1010/1066`、`io_storages/proxy_api.py:422/450`、`io_storages/react_code_proxy.py:110/140`、`users/product_tours/api.py:16`、`users/api.py:390`、`projects/api.py:537`、`core/views.py:85`。
5. **`ml_model_providers/models.py:137`**：`has_permission` 无条件 import `lse_organizations`（LSO 下会 ImportError）——确认其端点在类级规则拦截后是否仍会走到对象检查；若会，加 try/except 或改用 iam 判定。
6. **前端入口点清点**：DM 页头的 Settings 入口、各页 Settings 链接等是否需要门控。
7. **tavern/API 测试夹具**：`.tavern.yml` 用例的用户成员资格补齐。
8. e2e（Cypress）范围与用例数。

## 12. 开放问题（已定：2026-12-24 用户确认取默认）

1. DM 网格「他人标注结果列」对标注员：**不隐藏**（保持 §7.3 的已知边界）。
2. 邀请链接注册：**同样待批准**。
3. app 命名：**`iam`**。

## 13. 评审记录（builder check，2026-12-24）

独立评审对照代码核查。**确认无误**：settings 钩子（`PROJECT_MIXIN`/`ANNOTATION_MIXIN`/`ACCESSIBLE_PROJECTS_FUNCTION`/`SAVE_USER`/`CREATE_ORGANIZATION`/`ALLOW_ORGANIZATION_CREATION`）齐全；`permission_required` 确为未执行属性；`ProjectMixin.has_permission` 是 Task/Annotation/AnnotationDraft/Storage/FileUpload/MLBackend/ExportMixin 的共同收口；中间件顺序、URL 与前端挂点、whoami permissions 通路均如设计所述。

**评审提出的问题与处置**（均属设计内可决，无须用户输入）：

| # | 问题 | 处置 |
|---|---|---|
| 1 | 显式 `permission_classes` 的视图绕过默认权限类（webhooks、成员删除） | 接线清单扩充（§6.2）；其余入审计（§11.4） |
| 2 | 既有用户加入第二个组织无路径 | 新增管理员添加成员端点（§7.7/§7.8） |
| 3 | 非注册路径创建的成员是否待批准 | 管理员动作即批准；超级用户豁免；CLI 引导用户不会被锁（§7.7/§7.11） |
| 4 | `created_by` 是 OneToOne，租户 #2+ 无所有者 | 不改 schema；租户创建 runbook + 最后管理员保护（§7.10） |
| 5 | 被移除成员重新加入的语义 | 复用成员行 + 活动行部分唯一约束（§7.7/§7.10） |
| 6 | 过松端点（成员互改资料等） | `UserMixin` 收紧为本人或管理员；其余入审计（§7.3/§11.3） |

**评审的事实修正**：`actions.perform` 无人使用，已从表里删除，DM 动作实际在 `perform_action` 按动作权限检查；JWT 中间件先于追加的中间件完成认证，DRF 闸门只需覆盖 legacy Token；`make_annotator` 不在项目组织内，需补成员资格；organizations 迁移编号是 0009 而非 0040。
