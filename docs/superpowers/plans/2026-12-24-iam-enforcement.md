# IAM 内部强制层（多租户就绪）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 给 LSO 定制分支补上组织角色、准入审批、项目级访问、API 层管理员拦截与多租户上下文，全部新增代码落在 `label_studio/iam/` 与 `web/apps/labelstudio/src/iam/`。

**Architecture:** 走上游为 LSE 预留的 settings 钩子（`PROJECT_MIXIN`/`ANNOTATION_MIXIN`/`USER_MIXIN`/`ACCESSIBLE_PROJECTS_FUNCTION`/`SAVE_USER`/`CREATE_ORGANIZATION`）+ 新 DRF 权限类（激活原本无人执行的 `permission_required`）+ django-rules 规则覆盖；原文件只做接线改动。角色/审批字段加在 `OrganizationMember` 上，判定逻辑只在 `iam` 内。

**Tech Stack:** Django 5 / DRF / django-rules 3.4 / pytest（SQLite）；React 18 + Jotai（`atomWithQuery`）+ TanStack Query + `@humansignal/ui` + bun test。

**Spec:** `docs/superpowers/specs/2026-12-24-iam-enforcement-design.md`（下称 Spec；任务里引用其 §x）

## Global Constraints

- 后端一律 `uv run`；pytest **必须** `DJANGO_DB=sqlite`（默认连 Postgres 会失败）。首次检出先 `uv sync --group test` 与 `uv run python label_studio/core/version.py`。
- 每个任务 TDD：先写失败测试 → 跑并确认失败原因正确 → 最小实现 → 跑通 → 提交。
- 新代码只进 `label_studio/iam/`（后端）与 `web/apps/labelstudio/src/iam/`（前端）；原文件只改 Spec §6.2 清单内文件，每处加 `# [iam] 定制点` 注释。
- `iam` 各模块**不得在模块顶层 import 模型**（`projects.models`/`organizations.models` 等）——`organizations/models.py` 与 `projects/models.py` 会经 settings 钩子反向加载 `iam`；模型 import 一律写在函数体内。
- Python：新代码带类型注解，ruff 格式（单引号、行长 119、py311）。前端：kebab-case 文件 + 同目录 `.module.css`、只用语义 token、优先 `@humansignal/ui` 组件、禁 lodash、全局状态用 Jotai（请求用 `atomWithQuery`）/页面级用 TanStack Query。
- 不新增 Python 依赖；迁移须 SQLite/PostgreSQL 双兼容（无长 DDL）。
- 不得为通过测试改用例断言或数据；既有测试因权限收紧失败时，按根因分类：夹具缺组织/角色上下文 → 补夹具；程序 bug → 修程序。
- 提交：从 `develop` 切分支 `feat/iam-enforcement`；标题 `type: 描述`（本 fork 惯例，见 `git log` 中 run.sh 提交，无 ticket ID）；**每条 commit message 末尾加** `Co-Authored-By: Claude Code <noreply@anthropic.com>`。提交前过 `make fmt-check`。
- 终端是 zsh：glob 参数要加引号（`--include='*.py'`）。GateGuard 钩子会拦截会话内首条 Bash 与每个新路径的首次 Write/Edit——在消息里陈述事实（当前任务、该命令验证什么）后**原样重试**即可。
- 前端验证：`cd web && bun test --dom apps/labelstudio/src/iam`（首次 `make frontend-install`）与 `cd web && bun run lint`。

## Review Focus

Spec 没有逐条写、但最可能伤到使用者的五类输入；每条都已在对应任务里钉了测试：

1. **总闸真的能关**：`IAM_ENFORCEMENT=false` 时规则、对象级、准入门全部回退上游行为（当前部署无超级用户，出错时唯一退路）→ Task 4（规则回退）、Task 6（mixin 回退）。
2. **legacy Token 用户未批准**：token 认证发生在 DRF 层，不过 Django 中间件，准入门必须在 DRF 权限类里生效 → Task 3 集成测试。
3. **最后一个管理员把自己降级/移除**：组织将无人可管 → Task 8（provisioning 保护）与 Task 9（API 保护）。
4. **按 ID 直取对象的跨租户访问**：B 组织管理员访问 A 组织对象必须被拒（类级规则会放行，只能靠对象级 chokepoint）→ Task 6 隔离回归。
5. **前端在 whoami 未加载/失败时**：管理入口不得闪现 → Task 12（空权限默认 false）。

---

### Task 1: 角色枚举、OrganizationMember 字段与迁移

**Files:**
- Create: `label_studio/iam/__init__.py`（空）、`label_studio/iam/roles.py`（仅枚举，无模型 import）
- Modify: `label_studio/organizations/models.py`（`OrganizationMember` 加 3 字段，字段区在 `:35-56`）
- Create: `label_studio/organizations/migrations/0009_organizationmember_role.py`
- Test: `label_studio/iam/tests/__init__.py`（空）、`label_studio/iam/tests/test_member_fields.py`

**Interfaces:**
- Produces: `iam.roles.Role`（`ADMIN='admin'`、`ANNOTATOR='annotator'`，`models.TextChoices`）；`iam.roles.RoleSource`（`MANUAL/OIDC/SAML/SCIM/API`）；`OrganizationMember.role`（默认 annotator）、`.role_source`（默认 manual）、`.approved_at`（可空，None=待批准）；活动行 `(user, organization)` 唯一。

- [ ] **Step 1: 写失败测试** `test_member_fields.py`

```python
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone
from organizations.models import OrganizationMember
from organizations.tests.factories import OrganizationFactory
from users.tests.factories import UserFactory


class MemberFieldsTests(TestCase):
    def test_defaults_are_pending_annotator(self):
        org = OrganizationFactory()
        member = OrganizationMember.objects.create(user=UserFactory(), organization=org)
        assert member.role == 'annotator' and member.role_source == 'manual' and member.approved_at is None

    def test_second_active_membership_rejected(self):
        org = OrganizationFactory()
        user = UserFactory()
        OrganizationMember.objects.create(user=user, organization=org)
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrganizationMember.objects.create(user=user, organization=org)

    def test_soft_deleted_row_does_not_block(self):
        org = OrganizationFactory()
        user = UserFactory()
        first = OrganizationMember.objects.create(user=user, organization=org)
        first.deleted_at = timezone.now()
        first.save(update_fields=['deleted_at'])
        OrganizationMember.objects.create(user=user, organization=org)  # 不应抛异常
```

- [ ] **Step 2: 跑测试确认失败** — `DJANGO_DB=sqlite uv run pytest label_studio/iam/tests/test_member_fields.py -q`；预期 FAIL（`role` 字段不存在 / 无唯一约束）。
- [ ] **Step 3: 建 `iam` 包与枚举** — `roles.py` 只定义两个 `TextChoices`（`Role.ADMIN` label `'Administrator'` 等），不 import 任何模型。
- [ ] **Step 4: 给 `OrganizationMember` 加字段** — 在 `deleted_at` 之后加（带 `# [iam] 定制点：组织成员角色与准入（判定逻辑见 label_studio/iam/roles.py）`）：`role = models.CharField(max_length=16, choices=Role.choices, default=Role.ANNOTATOR)`、`role_source = models.CharField(max_length=16, choices=RoleSource.choices, default=RoleSource.MANUAL)`、`approved_at = models.DateTimeField(null=True, blank=True)`；文件顶部 `from iam.roles import Role, RoleSource`。
- [ ] **Step 5: 生成迁移骨架** — `DJANGO_DB=sqlite LOG_DIR=tmp DEBUG=true LOG_LEVEL=DEBUG DJANGO_SETTINGS_MODULE=core.settings.label_studio uv run python label_studio/manage.py makemigrations organizations -n organizationmember_role`（命令同 `make makemigrations-dev`，加 app 名与 `-n`）。
- [ ] **Step 6: 手工补迁移** — 依赖 `('organizations', '0008_organization_token_expires_at')`；在三个 `AddField` 之后插入两个 `RunPython`（反向均为 noop），再 `AddConstraint`：

```python
def backfill_roles(apps, schema_editor):
    OrganizationMember = apps.get_model('organizations', 'OrganizationMember')
    OrganizationMember.objects.filter(deleted_at__isnull=True).update(role='admin', approved_at=F('created_at'))

def dedupe_active_members(apps, schema_editor):
    OrganizationMember = apps.get_model('organizations', 'OrganizationMember')
    dupes = (OrganizationMember.objects.filter(deleted_at__isnull=True)
             .values('user_id', 'organization_id').annotate(n=Count('id')).filter(n__gt=1)
             .values_list('user_id', 'organization_id'))
    for user_id, org_id in dupes:
        rows = OrganizationMember.objects.filter(user_id=user_id, organization_id=org_id, deleted_at__isnull=True).order_by('pk')
        rows.exclude(pk=rows.first().pk).update(deleted_at=timezone.now())
```
  约束：`migrations.AddConstraint(model_name='organizationmember', constraint=models.UniqueConstraint(fields=('user', 'organization'), condition=models.Q(deleted_at__isnull=True), name='uniq_active_organization_member'))`（`F`/`Count`/`timezone` 从 django 导入）。反向操作：RemoveConstraint + RemoveField ×3。

- [ ] **Step 7: 跑测试确认通过** — 同 Step 2 命令；预期 3 passed。
- [ ] **Step 8: 校验迁移** — `... manage.py makemigrations --check --dry-run`（无输出=干净）且 `... manage.py migrate` 成功。
- [ ] **Step 9: 提交** — `git add label_studio/iam label_studio/organizations && git commit -m "feat: iam add organization member role, source and approval fields"`

---

### Task 2: iam app 注册、角色判定函数、总闸开关、测试夹具默认角色

**Files:**
- Create: `label_studio/iam/apps.py`、`label_studio/iam/config.py`、`label_studio/iam/tests/utils.py`；扩展 `label_studio/iam/roles.py`
- Modify: `label_studio/core/settings/base.py`（`INSTALLED_APPS` 在 `'organizations'` 后加 `'iam'`；`IAM_ENFORCEMENT = get_bool_env('IAM_ENFORCEMENT', True)` 放在 `DISABLE_SIGNUP_WITHOUT_LINK` 附近 `:351`）
- Modify: `label_studio/users/tests/factories.py:17-28`、`label_studio/organizations/tests/factories.py`
- Test: `label_studio/iam/tests/test_roles.py`

**Interfaces:**
- Consumes: Task 1 的 `Role`/`RoleSource` 与字段。
- Produces: `iam.config.enforcement_enabled() -> bool`（读 `settings.IAM_ENFORCEMENT`，缺省 True）；`iam.roles.active_membership(user, organization_id) -> OrganizationMember | None`（未删除且已批准）；`iam.roles.has_active_membership(user, organization_id) -> bool`；`iam.roles.is_org_admin(user, organization_id) -> bool`（超级用户恒 True；否则活动成员 role==ADMIN）；`iam.tests.utils.set_member(user, organization, *, role=Role.ANNOTATOR, approved=True, source=RoleSource.MANUAL) -> OrganizationMember`（`update_or_create`，defaults 含 `deleted_at=None`）。

- [ ] **Step 1: 写失败测试** `test_roles.py` — 用 `set_member` 造五种成员（admin / annotator / 待批准 / 已删除 / 非成员）加超级用户与匿名用户，断言三个函数返回值（定义见 Spec §8「身份」列）；`override_settings(IAM_ENFORCEMENT=False)` 不影响判定函数本身。
- [ ] **Step 2: 跑测试确认失败** — `DJANGO_DB=sqlite uv run pytest label_studio/iam/tests/test_roles.py -q`；预期 FAIL（函数不存在）。
- [ ] **Step 3: 实现** — `apps.py` 定义 `IamConfig(AppConfig)`（`name='iam'`，`verbose_name='IAM'`）；`config.py` 用 `getattr(settings, 'IAM_ENFORCEMENT', True)`；`roles.py` 三个函数，函数体内 `from organizations.models import OrganizationMember`，未认证用户返回 None/False。
- [ ] **Step 4: 跑测试确认通过** — 同 Step 2；预期 passed。
- [ ] **Step 5: 夹具默认 admin+已批准** — `users/tests/factories.py` 的 `active_organization` post_generation 把 `OrganizationMember.objects.create(...)` 换成 `update_or_create(user=self, organization=extracted, defaults={'role': Role.ADMIN, 'role_source': RoleSource.MANUAL, 'approved_at': timezone.now(), 'deleted_at': None})`；`organizations/tests/factories.py` 加一个 post_generation，对 `created_by` 的成员行做同样 `update_or_create`（注释 `# [iam] 测试用户保持历史全权语义`）。
- [ ] **Step 6: 回归** — `DJANGO_DB=sqlite uv run pytest label_studio/users label_studio/organizations -q`；预期全绿（夹具改动不改变行为）。
- [ ] **Step 7: 提交** — `git add label_studio/iam label_studio/core/settings/base.py label_studio/users/tests/factories.py label_studio/organizations/tests/factories.py && git commit -m "feat: iam register app, role predicates and enforcement switch"`

---

### Task 3: 激活类级权限 + DRF 准入门

**Files:**
- Create: `label_studio/iam/drf_permissions.py`
- Modify: `label_studio/core/settings/base.py:306-309`（`REST_FRAMEWORK['DEFAULT_PERMISSION_CLASSES']` 末尾追加 `'iam.drf_permissions.ViewClassPermissionCheck'`）
- Modify: `label_studio/tests/utils.py:400-425`（`make_annotator` 补成员资格与活动组织）
- Test: `label_studio/iam/tests/test_drf_permissions.py`

**Interfaces:**
- Consumes: Task 2 的 `enforcement_enabled`、`has_active_membership`。
- Produces: `iam.drf_permissions.ViewClassPermissionCheck(BasePermission)`；视图可设类属性 `iam_exempt_pending = True` 跳过准入门。

- [ ] **Step 1: 写失败测试** — 单元测试用 `RequestFactory` + 假视图（`APIView` 子类，带 `permission_required = ViewClassPermission(POST=all_permissions.projects_create)` 与不带的两类），直接调 `ViewClassPermissionCheck().has_permission(request, view)`：
  - 无 `permission_required` → True；单字符串 `permission_required` 按该权限判定；`ViewClassPermission` 按方法取（HEAD→GET，OPTIONS 放行）；
  - `override_settings(IAM_ENFORCEMENT=False)` → 一律 True；
  - 准入门：待批准成员 + `request.successful_authenticator` 为 `TokenAuthentication` 实例 → 抛 `PermissionDenied`（`code='pending_approval'`）；`SessionAuthentication` → 不抛（中间件负责）；超级用户 → 不抛；`iam_exempt_pending=True` → 不抛；`active_organization_id is None` → 抛。
  集成测试：`Token.objects.create(user=待批准成员)`，`self.client.credentials(HTTP_AUTHORIZATION=f'Token {key}')`，`GET /api/projects/` → 403；已批准成员同法 → 200；session 登录的待批准用户 `GET /api/current-user/whoami` → 200（该视图自带 `permission_classes`，不受默认类影响）。
- [ ] **Step 2: 跑测试确认失败** — `DJANGO_DB=sqlite uv run pytest label_studio/iam/tests/test_drf_permissions.py -q`；预期 FAIL（模块不存在）。
- [ ] **Step 3: 实现 `ViewClassPermissionCheck.has_permission`**

```python
def has_permission(self, request, view):
    if not enforcement_enabled():
        return True
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return True  # IsAuthenticated 负责拒绝
    if not user.is_superuser and not getattr(view, 'iam_exempt_pending', False):
        org_id = user.active_organization_id
        if not has_active_membership(user, org_id) and not self._session_authenticated(request):
            raise PermissionDenied('Your account is not approved for this organization.', code='pending_approval')
    required = getattr(view, 'permission_required', None)
    if required is None:
        return True
    if isinstance(required, ViewClassPermission):
        perm = getattr(required, 'GET' if request.method == 'HEAD' else request.method, None)
    else:
        perm = required
    return perm is None or user.has_perm(perm)
```
  `_session_authenticated(request)`：`getattr(request, 'successful_authenticator', None)` 是 `SessionAuthentication` 实例。

- [ ] **Step 4: 接线 settings** — 追加默认权限类（1 行，`# [iam] 定制点`）。
- [ ] **Step 5: 跑测试确认通过** — 同 Step 2。
- [ ] **Step 6: `make_annotator` 补成员资格与活动组织** — 在 `project.add_collaborator(user)` 之后加（import `OrganizationMember`、`Role`、`RoleSource`、`timezone`）：`OrganizationMember.objects.update_or_create(user=user, organization=project.organization, defaults={'role': Role.ADMIN, 'role_source': RoleSource.MANUAL, 'approved_at': timezone.now(), 'deleted_at': None})`，并 `user.active_organization = project.organization; user.save(update_fields=['active_organization'])`。legacy 夹具保持历史全权语义与确定的组织上下文（不再依赖中间件的首组织兜底）；新权限语义由 iam 自有测试覆盖。
- [ ] **Step 7: 全量回归** — `DJANGO_DB=sqlite uv run pytest label_studio -n auto -q`；有失败按 Global Constraints 的 triage 规则处理（此步规则尚未收紧，预期只有夹具缺已批准成员导致的失败）。
- [ ] **Step 8: 提交** — `git add label_studio/iam label_studio/core/settings/base.py label_studio/tests/utils.py && git commit -m "feat: iam enforce view permission_required and pending-approval gate"`

---

### Task 4: 规则覆盖（管理类权限 → 活动组织管理员）

**Files:**
- Create: `label_studio/iam/rules.py`；Modify: `label_studio/iam/apps.py`（`ready()` 注册）
- Test: `label_studio/iam/tests/test_rules.py`

**Interfaces:**
- Consumes: `enforcement_enabled`、`is_org_admin`。
- Produces: `iam.rules.ADMIN_PERMS: list[str]`（Spec §7.2 表中权限名，去掉 `actions.perform`，含 `webhooks.view`）；`iam.rules.register() -> None`（幂等）。

- [ ] **Step 1: 写失败测试** — `user.has_perm(...)` 矩阵：`projects.create` 对 annotator=False、org admin=True、超级用户=True、待批准=False；`annotations.create`/`projects.view` 对已批准 annotator=True；`organizations.create` 仅超级用户 True；`override_settings(IAM_ENFORCEMENT=False)` 时 annotator 的 `projects.create`=True。成员用 `set_member` 造，用户 `active_organization` 指向该组织。
- [ ] **Step 2: 跑测试确认失败** — `DJANGO_DB=sqlite uv run pytest label_studio/iam/tests/test_rules.py -q`；预期 FAIL（全部为 is_authenticated，annotator 拿到 True）。
- [ ] **Step 3: 实现** — `ADMIN_PERMS` 取 `all_permissions.*` 属性名；谓词在**调用时**读开关（保证 `override_settings` 可测）：

```python
@rules.predicate
def _active_org_admin(user):
    if user is None or not user.is_authenticated:
        return False
    if not enforcement_enabled():
        return True
    return user.is_superuser or is_org_admin(user, user.active_organization_id)

@rules.predicate
def _superuser_only(user):
    return bool(user) and user.is_superuser

def register() -> None:
    make_perm(all_permissions.organizations_create, _superuser_only, overwrite=True)
    for perm in ADMIN_PERMS:
        make_perm(perm, _active_org_admin, overwrite=True)
```
  `apps.py` 的 `ready()` 内 `from iam import rules as iam_rules; iam_rules.register()`。

- [ ] **Step 4: 跑测试确认通过** — 同 Step 2。
- [ ] **Step 5: 全量回归 + triage** — `DJANGO_DB=sqlite uv run pytest label_studio -n auto -q`；类级权限首次收紧，legacy 用例（尤其用 `make_annotator` 客户端做管理类操作）会失败：按根因补夹具上下文或修 bug，不改断言。
- [ ] **Step 6: 提交** — `git add label_studio/iam && git commit -m "feat: iam restrict admin permissions to organization admins"`

---

### Task 5: 列表可见性 `accessible_projects`

**Files:**
- Create: `label_studio/iam/access.py`
- Modify: `label_studio/core/settings/base.py:1183`（`ACCESSIBLE_PROJECTS_FUNCTION = 'iam.access.accessible_projects'`）；`label_studio/projects/api.py`（`ProjectListAPI.get_queryset` 与 `ProjectCountsListAPI.get_queryset` 两处）
- Test: `label_studio/iam/tests/test_access.py`

**Interfaces:**
- Consumes: `enforcement_enabled`、`has_active_membership`、`is_org_admin`。
- Produces: `iam.access.accessible_projects(user) -> QuerySet[Project]`。

- [ ] **Step 1: 写失败测试** — 单元：超级用户→全部项目（含他组织）；org admin→本组织全部、不含他组织；annotator→仅 `ProjectMember.enabled=True` 的项目（`enabled=False` 的排除）；待批准成员→空；`active_organization=None`→空；开关关→与上游 `projects.functions.access.accessible_projects` 结果一致。集成：annotator `GET /api/projects/` 只返回被分配项目，org admin 返回本组织全部。委托：`data_manager.functions.accessible_projects(annotator)` 与 iam 结果一致（同一钩子）。
- [ ] **Step 2: 跑测试确认失败** — `DJANGO_DB=sqlite uv run pytest label_studio/iam/tests/test_access.py -q`；预期 FAIL。
- [ ] **Step 3: 实现** — 函数体内 import 模型；开关关时委托上游函数；超级用户 `Project.objects.all()`；非成员 `Project.objects.none()`；admin `filter(organization=org)`；否则 `filter(organization=org, members__user=user, members__enabled=True).distinct()`。
- [ ] **Step 4: 接线** — settings 一行；`projects/api.py` 两处把 `.filter(organization=self.request.user.active_organization)` 换成 `.filter(pk__in=load_func(settings.ACCESSIBLE_PROJECTS_FUNCTION)(self.request.user).values('id'))`（`# [iam] 定制点`，按需补 `load_func`/`settings` import），其余（排序/计数/FSM/prefetch）不动。
- [ ] **Step 5: 跑测试确认通过** — 同 Step 2。
- [ ] **Step 6: 提交** — `git add label_studio/iam label_studio/core/settings/base.py label_studio/projects/api.py && git commit -m "feat: iam scope project lists to assigned memberships"`

---

### Task 6: 对象级权限 mixins + 跨租户隔离回归

**Files:**
- Create: `label_studio/iam/mixins.py`
- Modify: `label_studio/core/settings/base.py:845,854,856`（`PROJECT_MIXIN='iam.mixins.ProjectMixin'`、`ANNOTATION_MIXIN='iam.mixins.AnnotationMixin'`、`USER_MIXIN='iam.mixins.UserMixin'`）
- Test: `label_studio/iam/tests/test_mixins.py`、`label_studio/iam/tests/test_cross_tenant.py`

**Interfaces:**
- Consumes: 判定函数与开关。
- Produces: `iam.mixins.ProjectMixin`（子类化 `projects.mixins.ProjectMixin`）、`iam.mixins.AnnotationMixin`（子类化 `tasks.mixins.AnnotationMixin`）、`iam.mixins.UserMixin`（子类化 `users.mixins.UserMixin`）。

- [ ] **Step 1: 写失败测试 `test_mixins.py`** — `project.has_permission(user)` 矩阵：超级用户 True；本组织 admin（无 ProjectMember）True；annotator + enabled 成员 True；enabled=False False；同组织非成员 False；**他组织成员 False**；待批准 False；已删除 False；并断言 `user.project == project`；开关关→上游结果（组织内未删除用户 True）。own-work：`Annotation.restricted_to_own_work(annotator, project)` True、admin/超级用户 False；`Annotation.has_permission`：annotator 自己的 True、他人 False、admin 任意 True；`Annotation.restrict_to_own_work(qs, annotator, project)` 只留自己。`User` 对象：本人 True；目标用户活动组织的管理员 True；其他成员 False。
- [ ] **Step 2: 写失败测试 `test_cross_tenant.py`** — 造 A 组织（项目、任务、标注、草稿、预测、MLBackend、FileUpload、S3 存储）与 B 组织管理员 `b_admin`。对下列端点逐一断言 `response.status_code in (403, 404)`（**严禁 2xx**）：

```
GET    /api/tasks/<pk>/                    GET    /api/tasks/<pk>/annotations/
PATCH  /api/annotations/<pk>/              GET    /api/tasks/<pk>/drafts
GET    /api/drafts/<pk>/                   GET    /api/predictions/<pk>/
GET    /api/ml/<pk>                        GET    /api/ml/<pk>/versions
POST   /api/projects/<pk>/import           POST   /api/projects/<pk>/import/predictions
GET    /api/import/file-upload/<pk>        GET    /api/storages/s3/<pk>
POST   /api/storages/s3/<pk>/sync
```
  同时断言 A 组织管理员对同一批端点不被误伤（状态码非 403/404）。
- [ ] **Step 3: 跑测试确认失败** — `DJANGO_DB=sqlite uv run pytest label_studio/iam/tests/test_mixins.py label_studio/iam/tests/test_cross_tenant.py -q`；预期 FAIL（`has_permission` 仍是弱检查，跨组织 2xx）。
- [ ] **Step 4: 实现** — 三个子类，方法体内 import 模型：
  - `ProjectMixin.has_permission`：`user.project = self`；超级用户 True；否则 `has_active_membership(user, self.organization_id) and (is_org_admin(user, self.organization_id) or ProjectMember.objects.filter(user=user, project=self, enabled=True).exists())`；开关关→`super().has_permission(user)`。
  - `AnnotationMixin.restricted_to_own_work`（classmethod）：开关关→False；否则 `not (user.is_superuser or is_org_admin(user, project.organization_id))`。`AnnotationMixin.has_permission(self, user)`：开关关→`super()`；`if not type(self).restricted_to_own_work(user, self.project): return True`；`return self.completed_by_id == user.id`（项目检查由模型层 `and self.project.has_permission(user)` 完成）。
  - `UserMixin.has_permission`：`self.pk == user.pk or is_org_admin(user, self.active_organization_id)`；开关关→`super()`。
- [ ] **Step 5: 接线 settings** — 三行指向 `iam.mixins.*`。
- [ ] **Step 6: 跑测试确认通过** — 同 Step 3。
- [ ] **Step 7: 全量回归 + triage** — `DJANGO_DB=sqlite uv run pytest label_studio -n auto -q`；对象级首次收紧，预期 legacy 失败集中在「组织内非项目成员访问项目」类夹具。
- [ ] **Step 8: 提交** — `git add label_studio/iam label_studio/core/settings/base.py && git commit -m "feat: iam enforce project membership and own-work at object level"`

---

### Task 7: 中间件（租户会话 + 准入）与待批准页

**Files:**
- Create: `label_studio/iam/middleware.py`、`label_studio/iam/templates/iam/pending_approval.html`
- Modify: `label_studio/core/settings/label_studio.py:15-17`（`DummyGetSessionMiddleware` 一行替换为 `iam.middleware.TenantSessionMiddleware`，其后追加 `iam.middleware.ApprovalRequiredMiddleware`）
- Test: `label_studio/iam/tests/test_middleware.py`

**Interfaces:**
- Consumes: `enforcement_enabled`、`has_active_membership`。
- Produces: `iam.middleware.TenantSessionMiddleware`、`iam.middleware.ApprovalRequiredMiddleware`。

- [ ] **Step 1: 写失败测试** — `force_login` 各类用户后：`GET /projects/`（待批准）→ 403 且 `assertTemplateUsed(response, 'iam/pending_approval.html')`；`GET /api/projects/`（待批准）→ 403 JSON 含 `pending_approval`；无组织成员→ 403 且文案不同（`no_organization`）；超级用户/已批准→非 403；豁免路径（`/user/login/`、`/api/current-user/whoami`）→非 403。租户会话：用户 active_organization 为第二个组织时 `client.session['organization_pk'] == 该组织 id`（不是全局第一个）。开关关→不拦。
- [ ] **Step 2: 跑测试确认失败** — `DJANGO_DB=sqlite uv run pytest label_studio/iam/tests/test_middleware.py -q`；预期 FAIL。
- [ ] **Step 3: 实现** — `TenantSessionMiddleware`：开关关→委托 `organizations.middleware.DummyGetSessionMiddleware`（保持上游行为）；否则已认证且 `active_organization_id` 非空→`request.session['organization_pk'] = user.active_organization_id`。`ApprovalRequiredMiddleware`：开关关/未认证/超级用户→放行；豁免前缀 `('/user/login/', '/user/signup/', '/logout', '/static/', '/admin/', '/api/current-user/whoami', '/health/', '/version/', '/metrics/', '/api/iam/')`；未批准→API（`request.path.startswith('/api/')`）返回 `JsonResponse({'detail': ..., 'code': 'pending_approval'}, status=403)`，否则 `render(request, 'iam/pending_approval.html', {'code': 'pending_approval' | 'no_organization'}, status=403)`。模板：独立 HTML（不加载 SPA），文案「账号待管理员批准」/「账号尚未加入任何组织」，含 `/logout` 链接。
- [ ] **Step 4: 接线 settings** — 替换与追加（`# [iam] 定制点`）。
- [ ] **Step 5: 跑测试确认通过** — 同 Step 2。
- [ ] **Step 6: 提交** — `git add label_studio/iam label_studio/core/settings/label_studio.py && git commit -m "feat: iam tenant session and approval middleware"`

---

### Task 8: 注册、租户解析与 provisioning

**Files:**
- Create: `label_studio/iam/tenancy.py`、`label_studio/iam/provisioning.py`、`label_studio/iam/functions.py`
- Modify: `label_studio/core/settings/base.py:816-817`（`CREATE_ORGANIZATION='iam.functions.create_organization'`、`SAVE_USER='iam.functions.save_user'`）；`label_studio/users/views.py:75-83`；`label_studio/users/api.py:179-181`
- Test: `label_studio/iam/tests/test_tenancy_provisioning.py`、`label_studio/iam/tests/test_signup.py`

**Interfaces:**
- Consumes: `Role`/`RoleSource`、Task 2 判定函数。
- Produces: `iam.tenancy.invite_token_organization(token) -> Organization | None`（按 token 查所有组织 + 未过期）；`iam.tenancy.resolve_signup_organization(token) -> Organization | None`（None=库中无组织，调用方新建；非法 token / 多组织且无 token → `django.core.exceptions.PermissionDenied`）；`iam.provisioning.set_membership(user, organization, *, role=Role.ANNOTATOR, source=RoleSource.MANUAL, approved=True) -> OrganizationMember`（复用既有行，含软删行；降级最后一个 admin → `rest_framework.exceptions.ValidationError`）；`iam.provisioning.assert_not_last_admin(organization, member) -> None`；`iam.functions.create_organization(title, created_by, legacy_api_tokens_enabled=False, **kwargs)`；`iam.functions.save_user(request, next_page, user_form)`。

- [ ] **Step 1: 写失败测试** — provisioning：`set_membership` 新建行；已有软删行时复用（行数不变、`deleted_at=None`、角色更新）；把唯一 admin 降为 annotator → `ValidationError`；有两个 admin 时可降级。注册（表单数据照 `label_studio/users/tests/test_views.py` 既有注册用例构造，POST `/user/signup/`）：无组织→创建者 admin+已批准，302 到项目页且 `GET /api/projects/` 200；单组织无 token→annotator 待批准，登录后 `GET /projects/` 403；两个组织 + B 的 token→加入 B 待批准；两个组织无 token→403；无效/过期 token→403；`DISABLE_SIGNUP_WITHOUT_LINK=True` + 有效 token→放行。`POST /api/users/`（org admin 建用户）→ 新用户成员已批准（`approved_at` 非空）。
- [ ] **Step 2: 跑测试确认失败** — `DJANGO_DB=sqlite uv run pytest label_studio/iam/tests/test_tenancy_provisioning.py label_studio/iam/tests/test_signup.py -q`；预期 FAIL。
- [ ] **Step 3: 实现 `tenancy.py` 与 `provisioning.py`** — `set_membership` 流程：先 `organization.add_user(user)`（保留上游「已关闭身份」chokepoint 与幂等），再取 `OrganizationMember.objects.filter(user=user, organization=organization).order_by('pk').first()`，设置 `role/role_source/approved_at/deleted_at=None` 并保存；降级保护：若原行是 admin、新 role 非 admin，先过 `assert_not_last_admin`。`assert_not_last_admin`：统计该组织 `role=admin, deleted_at__isnull=True, approved_at__isnull=False` 行数，若该成员是其中之一且计数为 1 → `ValidationError`。
- [ ] **Step 4: 实现 `functions.py`** — `create_organization` 照抄上游 `label_studio/organizations/functions.py`（含 jwt 设置初始化），创建者成员经 `set_membership(..., role=Role.ADMIN, approved=True)`。`save_user` 照抄上游 `label_studio/users/functions/common.py:save_user`，改动：组织来自 `resolve_signup_organization(request.GET.get('token'))`（None→`Organization.create_organization(created_by=user, title='Label Studio')`，创建者已是 admin+已批准）；加入既有组织用 `set_membership(..., role=Role.ANNOTATOR, approved=False)`；其余（`advanced_json`、`login()`、重定向）不变。
- [ ] **Step 5: 接线** — settings 两行；`users/views.py` 把 `organization = Organization.objects.first()` 与 `token_is_valid = ...` 三行替换为 `organization = iam.tenancy.invite_token_organization(token)` 与 `token_is_valid = organization is not None`（保留其后的 if/else 结构）；`users/api.py` 的 `perform_create` 把 `add_user(instance)` 换成 `iam.provisioning.set_membership(instance, self.request.user.active_organization, role=Role.ANNOTATOR, approved=True)`。
- [ ] **Step 6: 跑测试确认通过** — 同 Step 2。
- [ ] **Step 7: 提交** — `git add label_studio/iam label_studio/core/settings/base.py label_studio/users && git commit -m "feat: iam tenant-aware signup and membership provisioning"`

---

### Task 9: 管理 API、成员删除门禁、用户列表权限

**Files:**
- Create: `label_studio/iam/serializers.py`、`label_studio/iam/api.py`、`label_studio/iam/urls.py`
- Modify: `label_studio/core/urls.py`（`include` 区加 1 行 `re_path(r'^', include('iam.urls'))`）；`label_studio/organizations/api.py`（`OrganizationAPI.permission_required` 改 `ViewClassPermission(GET=organizations_view, PATCH=organizations_change, PUT=organizations_change)`；`OrganizationMemberDetailAPI.delete()` 加管理员判定）；`label_studio/users/api.py:131`（`UserAPI` GET → `all_permissions.organizations_view`）
- Test: `label_studio/iam/tests/test_api.py`

**Interfaces:**
- Consumes: `is_org_admin`、`has_active_membership`、`set_membership`、`assert_not_last_admin`。
- Produces: URL 名（`app_name='iam'`）：`iam:org-switch`、`iam:org-members`、`iam:member-approve`、`iam:member-revoke`、`iam:member-role`、`iam:project-members`、`iam:project-member-detail`。响应形状：`MembershipSerializer`（`user, email, first_name, last_name, role, role_source, approved_at, deleted_at`，只读）；`ProjectMemberSerializer`（`id, user, email, enabled, created_at`）。

- [ ] **Step 1: 写失败测试** — 端点与矩阵（Spec §7.8）：org admin 对本组织成功；annotator 403；他组织 admin 403；超级用户成功。逐项：切换组织（切到已批准组织 200 且 `user.active_organization_id` 更新；切到待批准组织 403）；成员列表；按 email 添加既有用户（立即生效 `approved_at` 非空；用户不存在 404；重复添加幂等 200）；approve/revoke（自撤销 400）；role PATCH（非法值 400；最后一个 admin 降级 400）；项目成员 GET/POST/DELETE（添加非本组织用户 400；DELETE 后 `enabled=False`）。成员删除：`DELETE /api/organizations/<pk>/memberships/<user_pk>/` 由 annotator 调用 → 403（预存漏洞修复），org admin 调用 → 成功（2xx）。`GET /api/organizations/<pk>` 普通成员 200；`GET /api/users/` 普通成员 200。
- [ ] **Step 2: 跑测试确认失败** — `DJANGO_DB=sqlite uv run pytest label_studio/iam/tests/test_api.py -q`；预期 FAIL。
- [ ] **Step 3: 实现 API** — 路径与权限照 Spec §7.8；每个组织端点先 `if not (request.user.is_superuser or is_org_admin(request.user, pk)): raise PermissionDenied`；切换端点设 `iam_exempt_pending = True`，校验 `has_active_membership`，更新 `active_organization` 并写 `request.session['organization_pk']`；项目成员端点按项目所属组织判管理员；POST 项目成员校验目标用户是该组织活动成员。
- [ ] **Step 4: 接线原文件** — `core/urls.py` include；`organizations/api.py` 两处（`delete()` 在取到 `org`/`member` 后加 `if not (request.user.is_superuser or is_org_admin(request.user, org.pk)): raise PermissionDenied`，并在 `_delete_member` 前 `assert_not_last_admin(org, member)`，再 `self.check_object_permissions(request, member)`）；`users/api.py` GET 权限改 `organizations_view`。
- [ ] **Step 5: 跑测试确认通过** — 同 Step 2。
- [ ] **Step 6: 提交** — `git add label_studio/iam label_studio/core/urls.py label_studio/organizations/api.py label_studio/users/api.py && git commit -m "feat: iam management API for approvals, roles and project members"`

---

### Task 10: whoami 权限真实化 + webhooks 接线

**Files:**
- Modify: `label_studio/users/serializers.py:195-197`（`BaseWhoAmIUserSerializer.get_permissions`）；`label_studio/webhooks/api.py:61,134`（删两行 `permission_classes = [IsAuthenticated]`，若 import 变未用则清理）
- Test: `label_studio/iam/tests/test_whoami_webhooks.py`

**Interfaces:**
- Consumes: 规则（Task 4）与准入门（Task 3）。

- [ ] **Step 1: 写失败测试** — whoami：annotator 的 `permissions` 不含 `projects.change`、含 `annotations.create`；org admin 含 `projects.change`；超级用户含全部。webhooks：annotator `GET/POST /api/webhooks/` → 403；org admin `GET` 200、`POST` 201；待批准成员用 legacy Token 调 `GET /api/webhooks/` → 403（准入门经默认权限类生效）。
- [ ] **Step 2: 跑测试确认失败** — `DJANGO_DB=sqlite uv run pytest label_studio/iam/tests/test_whoami_webhooks.py -q`；预期 FAIL。
- [ ] **Step 3: 实现** — `get_permissions` 改为 `return [perm for _, perm in all_permissions if user.has_perm(perm)]`（`# [iam] 定制点`）；删 webhooks 两行显式权限类（`# [iam] 定制点：恢复默认权限类，使 permission_required 与准入门生效`）。
- [ ] **Step 4: 跑测试确认通过** — 同 Step 2。
- [ ] **Step 5: 提交** — `git add label_studio/users/serializers.py label_studio/webhooks/api.py label_studio/iam && git commit -m "fix: iam expose real permissions in whoami and enforce webhook permissions"`

---

### Task 11: `iam_promote` 运维命令

**Files:**
- Create: `label_studio/iam/management/__init__.py`、`label_studio/iam/management/commands/__init__.py`、`label_studio/iam/management/commands/iam_promote.py`
- Test: `label_studio/iam/tests/test_command.py`

**Interfaces:**
- Produces: `python label_studio/manage.py iam_promote <email> [--org <pk>] [--revoke]`。

- [ ] **Step 1: 写失败测试** — `call_command('iam_promote', email)`：已有待批准成员→admin+已批准；无成员资格→创建并提权；`--org <pk>` 指定组织；`--revoke`→annotator 且 `approved_at=None`；未知 email→`CommandError`。
- [ ] **Step 2: 跑测试确认失败** — `DJANGO_DB=sqlite uv run pytest label_studio/iam/tests/test_command.py -q`；预期 FAIL。
- [ ] **Step 3: 实现** — 定位用户（`User.objects.get(email=...)`，`DoesNotExist` → `CommandError`）；组织 = `--org` 或 `user.active_organization` 或库中第一个；调 `set_membership`（`role=Role.ADMIN`；`--revoke` 时 `role=Role.ANNOTATOR, approved=False`）；成功输出 `self.style.SUCCESS(...)`。
- [ ] **Step 4: 跑测试确认通过** — 同 Step 2。
- [ ] **Step 5: 提交** — `git add label_studio/iam && git commit -m "feat: iam add iam_promote break-glass command"`

---

### Task 12: 前端 API 声明与 hooks

**Files:**
- Create: `web/apps/labelstudio/src/iam/hooks.ts`、`web/apps/labelstudio/src/iam/hooks.test.ts`
- Modify: `web/apps/labelstudio/src/config/ApiConfig.js`（加 iam 端点描述符）
- Test: `web/apps/labelstudio/src/iam/hooks.test.ts`

**Interfaces:**
- Produces:
  - `ORG_ADMIN_PERMISSION = 'projects.change'`；`hasOrgAdminPermission(permissions?: AuthPermissions): boolean`（纯函数；空/未加载→false）；
  - `useIsOrgAdmin(): boolean`（= `hasOrgAdminPermission(useAuth().permissions)`）；
  - `iamOrganizationsAtom`（`atomWithQuery`，`queryKey: ['iam', 'organizations']`，`getApiInstance().invoke('iamOrganizations')`）；类型 `IamOrganization = { id: number; title: string }`；
  - `useSwitchOrganization()`（TanStack `useMutation`，调 `iamSwitchOrganization`，成功后 `window.location.assign('/projects')` 整页重载，避免跨组织缓存残留）；
  - ApiConfig 新增（路径相对 `/api`）：`iamOrganizations: "/organizations"`、`iamSwitchOrganization: "POST:/iam/organizations/:pk/switch"`、`iamOrgMembers: "/iam/organizations/:pk/members"`、`iamAddOrgMember: "POST:/iam/organizations/:pk/members"`、`iamMemberApprove: "POST:/iam/organizations/:pk/members/:userPk/approve"`、`iamMemberRevoke: "POST:/iam/organizations/:pk/members/:userPk/revoke"`、`iamMemberRole: "PATCH:/iam/organizations/:pk/members/:userPk/role"`、`iamRemoveMember: "DELETE:/organizations/:pk/memberships/:userPk"`、`iamProjectMembers: "/projects/:pk/iam/members"`、`iamAddProjectMember: "POST:/projects/:pk/iam/members"`、`iamDeleteProjectMember: "DELETE:/projects/:pk/iam/members/:memberPk"`。
  - 约定：iam 前端统一用 `getApiInstance()`（来自 `@humansignal/core`）+ TanStack Query/Jotai，**不用** `useAPI()`；测试用 `spyOn(coreModule, 'getApiInstance')` / `spyOn(authProviderModule, 'useAuth')`（参照 `src/providers/ApiProvider.test.tsx` 的 `spyOn(uiModule, 'useToast')` 写法）。

- [ ] **Step 1: 写失败测试** — `hasOrgAdminPermission`：`undefined`/空权限（`makePermissionChecker([])`）→ false；含 `projects.change` → true；含 `*` → true；仅含 `-projects.change`（否定）→ false。`useIsOrgAdmin`：`spyOn` `useAuth` 返回 `{ permissions: makePermissionChecker(['projects.change']) }` → 渲染读 hook 的探针组件断言文本。
- [ ] **Step 2: 跑测试确认失败** — `cd web && bun test --dom apps/labelstudio/src/iam`；预期 FAIL（模块不存在）。
- [ ] **Step 3: 实现** — `hooks.ts` 按 Interfaces；`ApiConfig.js` 在 organizations 段后加 iam 段（`// [iam] 定制点` 注释）。
- [ ] **Step 4: 跑测试确认通过** — 同 Step 2；再 `cd web && bun run lint`。
- [ ] **Step 5: 提交** — `git add web/apps/labelstudio/src/iam web/apps/labelstudio/src/config/ApiConfig.js && git commit -m "feat: iam frontend api descriptors and permission hooks"`

---

### Task 13: 组织切换器 + Menubar 接线

**Files:**
- Create: `web/apps/labelstudio/src/iam/OrgSwitcher/OrgSwitcher.tsx`、`web/apps/labelstudio/src/iam/OrgSwitcher/OrgSwitcher.module.css`、`web/apps/labelstudio/src/iam/OrgSwitcher/OrgSwitcher.test.tsx`
- Modify: `web/apps/labelstudio/src/components/Menubar/Menubar.jsx:258-260`（Organization 菜单项按 `useIsOrgAdmin()` 显示；在用户账号区挂 `<OrgSwitcherContainer />`）
- Test: `web/apps/labelstudio/src/iam/OrgSwitcher/OrgSwitcher.test.tsx`

**Interfaces:**
- Consumes: Task 12 的 `useIsOrgAdmin`、`iamOrganizationsAtom`、`useSwitchOrganization`。
- Produces: 展示组件 `OrgSwitcher({ organizations, currentId, onSwitch, isSwitching })`（纯 props）；容器 `OrgSwitcherContainer`（`useAtomValue(iamOrganizationsAtom)` + `useAuth().user.active_organization` + `useSwitchOrganization()`）；仅一个组织时不渲染。

- [ ] **Step 1: 写失败测试** — 渲染展示组件（两个组织、当前高亮）：点击另一组织项 → `onSwitch` 以该组织 id 被调用一次；当前组织项带选中态（`aria-current` 或 `aria-selected`）；单个组织时不渲染下拉。
- [ ] **Step 2: 跑测试确认失败** — `cd web && bun test --dom apps/labelstudio/src/iam/OrgSwitcher`；预期 FAIL。
- [ ] **Step 3: 实现** — 下拉用 Menubar 现有 `Dropdown` 用法或 `@humansignal/ui` 的等价组件（不引新依赖），样式只用语义 token；容器失败时用 `useToast` 提示。
- [ ] **Step 4: Menubar 接线** — import `useIsOrgAdmin` 与 `OrgSwitcherContainer`；Organization 菜单项包 `{isOrgAdmin && (<Menu.Item .../>)}`；账号区加 `<OrgSwitcherContainer />`（`// [iam] 定制点`）。
- [ ] **Step 5: 验证** — `cd web && bun test --dom apps/labelstudio/src/iam && bun run lint`；预期通过。
- [ ] **Step 6: 提交** — `git add web/apps/labelstudio/src/iam web/apps/labelstudio/src/components/Menubar/Menubar.jsx && git commit -m "feat: iam organization switcher in menubar"`

---

### Task 14: 成员审批/角色操作 + PeoplePage 接线

**Files:**
- Create: `web/apps/labelstudio/src/iam/MembershipActions/MembershipActions.tsx`、`.../MembershipActions.module.css`、`.../MembershipActions.test.tsx`
- Modify: `web/apps/labelstudio/src/pages/Organization/PeoplePage/SelectedUser.jsx`（用户详情面板挂 `<MembershipActions />`）
- Test: `web/apps/labelstudio/src/iam/MembershipActions/MembershipActions.test.tsx`

**Interfaces:**
- Consumes: Task 12 的 hooks 与 ApiConfig 端点；`useQueryClient` 做成功后失效（键含 `['iam', 'org-members', organizationId]` 与既有成员列表键）。
- Produces: `MembershipActions({ organizationId, member })`，`member` 形状 `{ user: number, email: string, role: 'admin'|'annotator', approved_at: string|null, deleted_at: string|null }`。

- [ ] **Step 1: 写失败测试** — 用 `QueryClientProvider` + `spyOn(core, 'getApiInstance')` 返回 `{ invoke: mock() }`，`spyOn` `useAuth` 返回管理员：待批准成员显示「批准」按钮，点击调 `invoke('iamMemberApprove', { pk, userPk })`；已批准成员显示角色下拉与「撤销批准」，切换角色调 `invoke('iamMemberRole', { pk, userPk }, { body: { role } })`；「移除」调 `invoke('iamRemoveMember', { pk, userPk })`；非管理员（`useIsOrgAdmin` false）不渲染任何按钮。
- [ ] **Step 2: 跑测试确认失败** — `cd web && bun test --dom apps/labelstudio/src/iam/MembershipActions`；预期 FAIL。
- [ ] **Step 3: 实现** — 组件用 `@humansignal/ui` 的 `Button`/`Select`（或现有等价），按钮文案中文；成功后 `queryClient.invalidateQueries`；失败 `useToast`。
- [ ] **Step 4: PeoplePage 接线** — 读 `SelectedUser.jsx` 的 props 与详情面板结构，在面板操作区渲染 `<MembershipActions organizationId={...} member={...} />`（数据来自 iam 成员列表查询：`useQuery(['iam','org-members', orgId], () => invoke('iamOrgMembers', { pk: orgId }))`，在 PeoplePage 里取，传入 SelectedUser；`// [iam] 定制点`）。
- [ ] **Step 5: 验证** — `cd web && bun test --dom apps/labelstudio/src/iam && bun run lint`。
- [ ] **Step 6: 提交** — `git add web/apps/labelstudio/src/iam web/apps/labelstudio/src/pages/Organization && git commit -m "feat: iam member approval and role actions on people page"`

---

### Task 15: 项目成员管理 tab + Settings 接线

**Files:**
- Create: `web/apps/labelstudio/src/iam/ProjectMembers/ProjectMembers.tsx`、`.../ProjectMembers.module.css`、`.../ProjectMembers.test.tsx`
- Modify: `web/apps/labelstudio/src/pages/Settings/index.jsx`（menuItems 与 `pages` 注册）
- Test: `web/apps/labelstudio/src/iam/ProjectMembers/ProjectMembers.test.tsx`

**Interfaces:**
- Consumes: Task 12 hooks/端点；`users: "/users"`（组织用户搜索）。
- Produces: `ProjectMembers` 页面对象，导出形状与 `Settings/index.jsx` 里其他 Settings 页面对象一致（先读 `pages/Settings/GeneralSettings` 的实际导出形状照此办理）；组件 `ProjectMembersPage({ projectId })`。

- [ ] **Step 1: 写失败测试** — 列表渲染（成员邮箱/启用状态）；搜索框输入后调 `invoke('users', { search })`（防抖 300ms）；选择用户后调 `invoke('iamAddProjectMember', { pk: projectId }, { body: { user_id } })`；点击移除调 `invoke('iamDeleteProjectMember', { pk: projectId, memberPk })`；成功后列表查询失效重取。
- [ ] **Step 2: 跑测试确认失败** — `cd web && bun test --dom apps/labelstudio/src/iam/ProjectMembers`；预期 FAIL。
- [ ] **Step 3: 实现** — 成员列表 `useQuery(['iam','project-members', projectId], ...)`；空态用 `EmptyState`（`@humansignal/ui`）。
- [ ] **Step 4: Settings 接线** — `Settings/index.jsx`：import `ProjectMembers` 与 `useIsOrgAdmin`；menuItems 里管理类 tab（MachineLearning/Predictions/Storage/Webhook/DangerZone + 新增 ProjectMembers）用 `isAdmin && X` 过滤（`.filter(Boolean)` 已有）；`pages` 对象加入 ProjectMembers（`// [iam] 定制点`）。
- [ ] **Step 5: 验证** — `cd web && bun test --dom apps/labelstudio/src/iam && bun run lint`。
- [ ] **Step 6: 提交** — `git add web/apps/labelstudio/src/iam web/apps/labelstudio/src/pages/Settings && git commit -m "feat: iam project members tab and admin-only settings menu"`

---

### Task 16: 前端门控（项目创建、导入导出）

**Files:**
- Modify: `web/apps/labelstudio/src/pages/Projects/Projects.jsx`（`:115` 创建按钮、`:134-136` 空态与弹窗）、`web/apps/labelstudio/src/pages/DataManager/DataManager.jsx`（Import/Export 按钮渲染处）
- Test: 无新增单测（条件渲染复用 `useIsOrgAdmin`，已由 Task 12 覆盖）；以 lint + 构建验证

**Interfaces:**
- Consumes: `useIsOrgAdmin`。

- [ ] **Step 1: Projects 门控** — 组件内 `const isAdmin = useIsOrgAdmin();`；`setContextProps({ openModal, showButton: isAdmin && projectsList.length > 0 })`；非管理员且无项目时渲染文案「你尚未被分配任何项目，请联系管理员」（用语义 token 样式，不用内联硬编码颜色）；`{isAdmin && modal && <CreateProject .../>}`（`// [iam] 定制点`）。
- [ ] **Step 2: DataManager 门控** — 找到 `ImportModal` / `ExportPage` 的触发按钮，`{isAdmin && (...)}` 包裹（`// [iam] 定制点`）。
- [ ] **Step 3: 验证** — `cd web && bun run lint && bun run build`（产出 `web/dist`，确认类型与打包通过）；后端无改动。
- [ ] **Step 4: 提交** — `git add web/apps/labelstudio/src/pages && git commit -m "feat: iam hide project creation and import/export from non-admins"`

---

### Task 17: 全量回归、格式化与运维文档

**Files:**
- Modify: `MEMORY.md`（仓库根，项目规则要求维护）

**Interfaces:**
- Consumes: 全部前序任务。

- [ ] **Step 1: 后端全量** — `DJANGO_DB=sqlite uv run pytest label_studio -n auto -q`；必须全绿；若有失败按根因处理（此步是最终门禁，不接受「先记着」）。
- [ ] **Step 2: 前端全量** — `cd web && bun test --dom apps/labelstudio/src && bun run lint`。
- [ ] **Step 3: 格式门禁** — `make fmt-check`；失败则 `make fmt` 后复跑。
- [ ] **Step 4: 迁移自检** — 全新 SQLite 库上 `... manage.py migrate` 成功（回填逻辑把未删除成员置 admin+已批准，已由测试库覆盖）。
- [ ] **Step 5: 更新 `MEMORY.md`** — 新增「IAM」小节，写入：`label_studio/iam/` 与 `web/apps/labelstudio/src/iam/` 是定制目录（原文件接线点见 Spec §6.2）；`IAM_ENFORCEMENT` 总闸；`label-studio iam_promote <email> [--org <pk>]` 用法（容器内 `docker compose -f docker-compose.local.yml exec app label-studio iam_promote ...`）；租户创建 runbook（Django admin 建 Organization → `iam_promote` 设首个管理员）；迁移后所有既有成员为 admin+已批准，需按需降级。
- [ ] **Step 6: 提交** — `git add MEMORY.md && git commit -m "docs: record iam operations in project memory"`

---

## 自检记录（写完计划后对照 Spec）

- **覆盖**：Spec §7.1→T1/T2；§7.2→T3/T4/T10；§7.3→T6；§7.4→T5；§7.5→T3/T7；§7.6→T7/T9；§7.7→T8；§7.8→T9；§7.9→T12–T16；§7.10→T1；§7.11→T2/T4/T6/T7/T11；§7.12→各任务测试 + T17；§8 矩阵→T2/T3/T4/T5/T6/T9 测试；§6.2 接线清单→T1/T2/T3/T5/T6/T7/T8/T9/T10/T13/T14/T15/T16 逐一落点。
- **Spec §11 留给实现者的审计项**在 T3 Step 7、T4 Step 5、T6 Step 7、T17 Step 1 的全量回归里按 triage 规则消化；Spec §11.4 的显式 `permission_classes` 清单不属本次改动范围，仅在回归出现相关失败时核对。
- **未纳入**：Spec §11.8 的 e2e（Cypress）——Spec §7.12 明确留给后续。
