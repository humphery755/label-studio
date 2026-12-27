# IAM 部门层级（Org Units）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在组织内新增平台部门树（IamOrgUnit），落地树变更自动跟随、界面可视化层级、逐级授权审计三项能力，并提供「上级自动可见/标注下级部门项目」的继承语义。

**Architecture:** 新增 iam 自有模型（部门树 + 成员 + 项目挂载），物化路径 `path` 支撑子树判定；enforcement 仅接两处既有判定点（`iam/access.py` 与 `iam/mixins.py`）；SCIM 组行升级为稳定键寻址的组资源注册表（externalId → pk → displayName），displayName 变更自动跟随；OIDC claim 映射可指向部门，登录时 join/demote 部门成员资格；全量供给/管理变更落 IamAuditEvent，explain API 现算访问来源分解。查询时判定、不物化派生行。

**Tech Stack:** Django ORM（SQLite/PG 双兼容）、DRF、React + TanStack Query + `@humansignal/ui`、bun test、Cypress。

**Spec:** `docs/superpowers/specs/2026-12-27-iam-org-units-design.md`（本计划与之同读）

## Global Constraints

- 双 DB 兼容（SQLite/PG）：路径匹配只用 Django ORM `startswith`（自动转义 LIKE 通配符）；子孙路径重写用 Python 前缀拼接，**禁止** SQL `Replace`。
- iam 模块纪律：顶层禁止 import 模型（models.py / migrations 除外），其余模块模型 import 一律函数体内；改原文件处标 `# [iam] 定制点`。
- 单文件 <1000 行；`scim_views.py` 组逻辑拆到 `iam/scim_groups.py`。
- 迁移安全：只新增表 + 小 AddField/AlterField，无数据回填；生成后确认编号 0004（M1）/ 0005（M2）。
- Python：ruff（单引号、行长 119）；前端：biome；UI 复用 `@humansignal/ui` 组件 + 语义 token，禁数字 token。
- 后端测试命令（下文简写 `PYTEST`）：
  `env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY DJANGO_DB=sqlite uv run pytest`
- 提交标题 `type: IAM-U<N>: 描述`（沿用 IAM-M1/M2/M3 先例），结尾加 `Co-Authored-By: Claude Code <noreply@anthropic.com>`。
- 测试夹具：`OrganizationFactory` / `UserFactory` / `ProjectFactory`（各 app tests/factories）；`set_member`（`iam.tests.utils`）；建成员行用 `set_member(user, org, role=...)`。

## Review Focus

1. **被停用组织成员凭陈旧部门行保访问（授权洞）**——`user_has_unit_access` 必须嵌在 `has_active_membership` 子句内；钉住测试：`test_deactivated_member_with_unit_rows_sees_nothing`（Task 4）。
2. **LIKE 通配符部门名破坏子树匹配**（`/研发_部`、`/交付%组`）——ORM `startswith` 需正确转义；钉住测试：`test_subtree_match_with_underscore_and_percent_in_names`（Task 3）。
3. **rename/move 重写误伤兄弟前缀部门**（`/a` 与 `/ab`）——前缀长度拼接而非字符串替换；钉住测试：`test_rename_does_not_touch_sibling_prefix_unit`（Task 2）。
4. **claim 名缺席时误删部门行**（IdP scope 被砍，groups claim 整个消失）——demote 只在 claim 名在场时生效；钉住测试：`test_missing_claim_name_does_not_remove_units`（Task 8）。
5. **SCIM display 改名撞唯一约束 500**（两条注册行显示名互换/同名）——须 409；钉住测试：`test_rename_to_taken_display_returns_409`（Task 7）。

---

### Task 1: 部门树三模型与迁移 0004

**Files:**
- Modify: `label_studio/iam/roles.py`（追加 `UnitMemberSource`）
- Modify: `label_studio/iam/models.py`（追加三个模型）
- Create: `label_studio/iam/migrations/0004_iamorgunit_iamunitmember_iamunitprojectlink.py`（makemigrations 生成）
- Test: `label_studio/iam/tests/test_units_models.py`

**Interfaces:**
- Produces（后续任务依赖的精确形状）：
  - `roles.UnitMemberSource`：TextChoices `scim` / `oidc` / `manual`
  - `IamOrgUnit`：`organization`（FK Organization CASCADE，related_name=`iam_org_units`）、`parent`（FK self **PROTECT**，null=True，related_name=`children`）、`name` CharField(128)、`path` CharField(1024)、`created_at`/`updated_at`；Meta `unique_together = ('organization', 'path')`
  - `IamUnitMember`：`unit`（FK IamOrgUnit CASCADE，related_name=`iam_members`）、`user`（FK AUTH_USER_MODEL **CASCADE**，related_name=`iam_unit_memberships`）、`source`（CharField(16)，choices=UnitMemberSource，default=manual）；Meta `unique_together = ('unit', 'user')`
  - `IamUnitProjectLink`：`unit`（FK CASCADE，related_name=`project_links`）、`project`（FK projects.Project CASCADE，related_name=`iam_unit_links`）；Meta `unique_together = ('unit', 'project')`

- [ ] **Step 1: 写失败测试**（模型可建行、三处唯一约束触发、user 硬删级联清部门行）

```python
# test_units_models.py 骨架：SQLite APITestCase 即可
# test_create_unit_with_materialized_path：IamOrgUnit.objects.create(organization=org, name='交付部', path='/交付部')
# test_unit_member_unique：同一 (unit, user) 第二次 create 抛 IntegrityError
# test_project_link_unique：同一 (unit, project) 第二次 create 抛 IntegrityError
# test_user_delete_cascades_unit_members：user.delete() 后该用户 IamUnitMember 行数为 0（设计 §6.2 硬删语义）
```

- [ ] **Step 2: 跑测试确认失败** — Run: `PYTEST label_studio/iam/tests/test_units_models.py -v`，Expected: FAIL（模型不存在）
- [ ] **Step 3: 实现** — `roles.py` 加 `UnitMemberSource`；`models.py` 加三模型（字段如 Interfaces，docstring 中文，`__str__` 返回路径/成员对/挂载对）。不写路径维护逻辑（Task 2）
- [ ] **Step 4: 生成迁移** — Run: `make makemigrations-dev`，确认输出 `iam/migrations/0004_...`；Run: `make migrate-dev` 通过
- [ ] **Step 5: 跑测试通过** — Run: `PYTEST label_studio/iam/tests/test_units_models.py -v`，Expected: PASS
- [ ] **Step 6: Commit** — `git add label_studio/iam && git commit -m "feat: IAM-U1: org unit models and migration 0004"`

---

### Task 2: units.py 路径维护（建/改名/移动/删除）

**Files:**
- Create: `label_studio/iam/units.py`
- Test: `label_studio/iam/tests/test_units_paths.py`

**Interfaces:**
- Produces:
  - `create_unit(organization: 'Organization', name: str, parent: 'IamOrgUnit | None' = None) -> 'IamOrgUnit'`：path = `parent.path + '/' + name`（根 = `'/' + name`）
  - `rename_unit(unit: 'IamOrgUnit', name: str) -> None`：事务内重写自身与全部子孙 path（`new_path + row.path[len(old_path):]`，先取快照再逐行 save）
  - `move_unit(unit: 'IamOrgUnit', parent: 'IamOrgUnit | None') -> None`：防环（`parent.path == unit.path` 或 `startswith(unit.path + '/')` → `ValidationError`）；事务内同款重写
  - `delete_unit(unit: 'IamOrgUnit') -> None`：有 children / `iam_members` / `project_links` 时 `ValidationError`（M2 Task 6 追加组/claim 绑定守卫）
  - 全部校验抛 DRF `ValidationError`：name 空 / 含 `/` → `'部门名不能为空且不能包含斜杠'`；parent 跨组织 → `'父部门不属于当前组织'`；path 撞库（IntegrityError）→ `'同层级已存在同名部门'`
- Consumes: Task 1 模型。

- [ ] **Step 1: 写失败测试**——覆盖：根建/子建 path 正确；rename 级联子孙（`/交付部`→`/交付部X` 后孙辈 `/交付部X/一科/甲组`）；**`test_rename_does_not_touch_sibling_prefix_unit`**（`/a` 与 `/ab` 并存，改 `/a` 名后 `/ab` 原样）；move 到另一父下重写子孙；move 防环 400；move 进自己子孙 400；name 含 `/` 400；同级同名 400；删除守卫（有成员 400、空树正常删除）；parent 跨组织 400
- [ ] **Step 2: 跑测试确认失败** — Run: `PYTEST label_studio/iam/tests/test_units_paths.py -v`，Expected: FAIL（模块不存在）
- [ ] **Step 3: 实现 `iam/units.py`** — 模型 import 全部函数体内；私有辅助 `_rewrite_subtree(unit, old_path: str, new_path: str)`：先 `values_list('pk', 'path')` 取快照（filter `path__startswith=old_path + '/'`），逐行拼接新串后 save（对快照循环，勿在迭代 queryset 时改 path）；rename/move 各自 `transaction.atomic()`
- [ ] **Step 4: 跑测试通过** — Run: `PYTEST label_studio/iam/tests/test_units_paths.py -v`，Expected: PASS
- [ ] **Step 5: Commit** — `git commit -m "feat: IAM-U2: unit path maintenance create rename move delete"`

---

### Task 3: units.py 子树判定

**Files:**
- Modify: `label_studio/iam/units.py`
- Test: `label_studio/iam/tests/test_units_resolution.py`

**Interfaces:**
- Produces:
  - `subtree_unit_ids(organization_id: int, paths: Iterable[str]) -> set[int]`：`Q(path=path) | Q(path__startswith=path + '/')` 的 OR 累加，filter organization 后取 id 集
  - `project_ids_for_user_via_units(user: 'User', organization_id: int) -> set[int]`：用户部门成员行的 unit path 集 → `subtree_unit_ids` → `IamUnitProjectLink.filter(unit_id__in=...)` 取 project_id 集
  - `user_has_unit_access(user: 'User', project: 'Project') -> bool`：同谓词（用 project.organization_id 限定），`IamUnitProjectLink.filter(project=project).filter(unit_id__in=subtree).exists()`
- Consumes: Task 1 模型、Task 2 建树。

- [ ] **Step 1: 写失败测试**——建 `/交付部` + `/交付部/一科` + `/交付部/二科`，项目挂一科：本部门成员见（`project_ids_for_user_via_units` 含该 project）；父部门成员继承见；二科成员**不**见；**`test_subtree_match_with_underscore_and_percent_in_names`**（部门名含 `_` 与 `%`，断言兄弟 `/a_b` 不被子树误含、含 `%` 名不被当通配）；user 无部门行返回空集
- [ ] **Step 2: 跑测试确认失败** — Run: `PYTEST label_studio/iam/tests/test_units_resolution.py -v`，Expected: FAIL
- [ ] **Step 3: 实现**（如 Interfaces；ORM `startswith` 自动转义 LIKE，勿手写 SQL）
- [ ] **Step 4: 跑测试通过** — Run: `PYTEST label_studio/iam/tests/test_units_resolution.py -v`，Expected: PASS
- [ ] **Step 5: Commit** — `git commit -m "feat: IAM-U3: subtree resolution and unit project access predicates"`

---

### Task 4: enforcement 接入与全链路继承测试

**Files:**
- Modify: `label_studio/iam/access.py:33`（annotator 分支）
- Modify: `label_studio/iam/mixins.py:50`（`ProjectMixin.has_permission`）
- Test: `label_studio/iam/tests/test_units_enforcement.py`

**Interfaces:**
- Produces: 继承语义上线——annotator 可见 = direct `ProjectMember(enabled)` ∪ unit 子树项目；admin 分支不变；总闸关闭回退上游。
- Consumes: `project_ids_for_user_via_units` / `user_has_unit_access`（Task 3）。
- 精确改动（设计 §6，`# [iam] 定制点` 注释）：
  - `access.py` annotator 返回改为 `Project.objects.filter(organization=organization).filter(Q(members__user=user, members__enabled=True) | Q(id__in=unit_ids)).distinct()`（`unit_ids = project_ids_for_user_via_units(user, organization.id)`）
  - `mixins.py`：`return has_active_membership(...) and (is_org_admin(...) or ProjectMember...exists() or user_has_unit_access(user, self))`——**`or` 必须嵌在 membership 子句内**（Review Focus #1）

- [ ] **Step 1: 写失败测试**（集成级，参照 `test_access.py` 的 APITestCase 风格）：
  - `test_unit_member_lists_linked_project`：annotator ∈ 交付部、项目挂一科 → `reverse('projects:api:project-list')` 结果含该项目
  - `test_sibling_unit_member_does_not_see`：二科成员列表不含一科挂载项目
  - `test_unit_member_opens_project_detail_and_submits_annotation`：**全链路**——GET `/api/projects/<pk>/` 200；项目下建 1 个 task 后 POST `reverse('tasks:api:task-annotations', kwargs={'pk': task.pk})` → 2xx（body 形状参考 `label_studio/tests/` 既有标注创建用例；若 400 按服务端响应调整请求，禁止改程序凑断言）
  - `test_deactivated_member_with_unit_rows_sees_nothing`：部门行保留，软停用后列表无该组织项目、标注请求被拒 —— 钉住授权洞
  - `test_disabled_direct_row_does_not_suppress_unit_access`（设计 §6.1 无例外 OR）：direct 行 enabled=False + 部门继承 → 仍可见
  - `test_kill_switch_delegates_to_upstream`：`IAM_ENFORCEMENT=false` 时 unit 成员不可见（上游无此语义）
- [ ] **Step 2: 跑测试确认失败** — Run: `PYTEST label_studio/iam/tests/test_units_enforcement.py -v`，Expected: FAIL
- [ ] **Step 3: 实现两处接入**（函数体内 import `iam.units`，避免顶层循环）
- [ ] **Step 4: 跑测试通过 + 既有回归** — Run: `PYTEST label_studio/iam -v`，Expected: 全 PASS（既有用例无回归）
- [ ] **Step 5: Commit** — `git commit -m "feat: IAM-U4: unit inheritance wired into accessible_projects and project permission"`

---

### Task 5: 部门管理 API（CRUD / 挂载 / 成员）

**Files:**
- Modify: `label_studio/iam/api.py`（追加 6 个 APIView）
- Modify: `label_studio/iam/urls.py`（6 条路由）
- Test: `label_studio/iam/tests/test_units_api.py`

**Interfaces:**
- Produces（路由名供前端 Task 11 使用）：
  - `GET/POST /api/iam/organizations/<pk>/units/` → name=`org-units`：GET 行 `[{id, name, path, parent, member_count, project_count}]`（`order_by('path')`，annotate 计数）；POST `{name, parent?}` → 201（同形状）
  - `PATCH/DELETE .../units/<unit_id>/` → name=`org-unit-detail`：PATCH `{name?, parent?}`（parent 为 null → 移到根；先 rename 后 move）→ 200；DELETE → 204（守卫 400）
  - `GET/POST .../units/<unit_id>/projects/` → name=`unit-projects`：GET `[{id, project}]`；POST `{project}` → 201；跨租户（project.organization != org）400
  - `DELETE .../units/<unit_id>/projects/<project_id>/` → name=`unit-project-detail` → 204
  - `GET/POST .../units/<unit_id>/members/` → name=`unit-members`：GET `[{user, email, source}]`；POST `{user_id}`（`has_active_membership` 校验，否则 400）→ 存在行 200 否则 201（get_or_create，defaults source=manual，不覆盖既有 source）
  - `DELETE .../units/<unit_id>/members/<user_id>/` → name=`unit-member-detail` → 204（任意 source 可删）
  - 全部端点 `_assert_org_admin`；unit 查询一律 `filter(pk=unit_id, organization_id=pk)`（跨租户 404）
- Consumes: Task 2 `create_unit/rename_unit/move_unit/delete_unit`；`ValidationError` 由 DRF 自动 400。

- [ ] **Step 1: 写失败测试**——CRUD 全流程（建→列→改→删）；非管理员 403；跨组织 unit 访问 404；挂载跨租户项目 400；POST 成员非组织成员 400；成员幂等（重复 POST 200）；管理员可删 scim 来源成员行
- [ ] **Step 2: 跑测试确认失败** — Run: `PYTEST label_studio/iam/tests/test_units_api.py -v`，Expected: FAIL
- [ ] **Step 3: 实现**（沿用 `IdpGroupMappingsAPI` 的内联 dict 响应模式；模型 import 函数体内）
- [ ] **Step 4: 跑测试通过** — Run: `PYTEST label_studio/iam/tests/test_units_api.py -v`，Expected: PASS
- [ ] **Step 5: Commit** — `git commit -m "feat: IAM-U5: org unit management api crud links and members"`

---

### Task 6: 组注册表/claim 扩展 + 审计模型与迁移 0005

**Files:**
- Modify: `label_studio/iam/models.py`（扩展两模型 + 新增 `IamAuditEvent`）
- Modify: `label_studio/iam/units.py`（`delete_unit` 追加守卫）
- Create: `label_studio/iam/migrations/0005_...py`（makemigrations 生成）
- Create: `label_studio/iam/audit.py`
- Test: `label_studio/iam/tests/test_units_models.py`（追加）、`label_studio/iam/tests/test_units_paths.py`（追加守卫用例）

**Interfaces:**
- Produces:
  - `IamScimGroupMapping`：`+ external_id` CharField(255, null=True, blank=True)；`project` → **null=True**；`+ unit` FK IamOrgUnit **SET_NULL** null=True（related_name=`scim_group_links`）；Meta `unique_together = (('idp', 'scim_group_display'), ('idp', 'external_id'))`
  - `IamClaimRoleMapping`：`role` → **null=True, blank=True**；`+ unit` FK IamOrgUnit SET_NULL null=True（related_name=`claim_mappings`）；模型加 `clean()`（role 与 unit 皆空 → ValidationError）
  - `IamAuditEvent`：`organization` FK Organization CASCADE（related_name=`iam_audit_events`）、`idp` FK IamIdentityProvider CASCADE null=True、`user` FK AUTH_USER_MODEL CASCADE null=True、`source` CharField(16)（oidc/scim/manual）、`event` CharField(32)、`rule` CharField(255, blank=True, default='')、`detail` JSONField(default=dict)、`created_at` auto_now_add；Meta `indexes = [models.Index(fields=['organization', '-pk'])]`
  - `iam/audit.py::record(organization_id: int, event: str, *, source: str, user_id: int | None = None, idp_id: int | None = None, rule: str = '', detail: dict | None = None) -> None`（直接 create，不吞异常）
  - `delete_unit` 守卫追加：`IamScimGroupMapping.unit` 或 `IamClaimRoleMapping.unit` 引用该 unit → ValidationError
- Consumes: Task 1-2。

- [ ] **Step 1: 写失败测试**——`external_id` 唯一（同 idp 重复 externalId → IntegrityError）；claim 行 role 可空、unit 可指；`clean()` 双空抛错；`delete_unit` 有组/claim 绑定时 400；`IamAuditEvent` 可写可按 org 倒序查；`record()` 全参写入正确
- [ ] **Step 2: 跑测试确认失败** — Run: `PYTEST label_studio/iam/tests/test_units_models.py label_studio/iam/tests/test_units_paths.py -v`，Expected: 新用例 FAIL
- [ ] **Step 3: 实现模型扩展 + `audit.py` + `delete_unit` 守卫**；`make makemigrations-dev` 确认 0005；`make migrate-dev` 通过
- [ ] **Step 4: 跑测试通过** — Run: `PYTEST label_studio/iam/tests/test_units_models.py label_studio/iam/tests/test_units_paths.py -v`，Expected: PASS
- [ ] **Step 5: Commit** — `git commit -m "feat: IAM-U6: group registry claim unit extension and audit event model"`

---

### Task 7: scim_groups.py 拆分与稳定键寻址

**Files:**
- Create: `label_studio/iam/scim_groups.py`（`ScimGroupsView` 整体迁入）
- Modify: `label_studio/iam/scim_views.py`（移除组视图；保留 `_authenticate`/`_load_user`/`_user_resource` 等，供 users 视图与 scim_groups 共用）
- Modify: `label_studio/iam/urls.py`（`from iam import api, oidc_views, scim_groups, scim_views`；Groups 两路由指向 `scim_groups`；**路由路径与 name 不变**）
- Test: `label_studio/iam/tests/test_scim_groups_registry.py`

**Interfaces:**
- Produces:
  - `resolve_group(idp, *, external_id: str | None = None, ident: str | None = None) -> 'IamScimGroupMapping | None'`：externalId 非空先查 `external_id`；ident 为纯数字查 `pk`；否则查 `scim_group_display`（ident 用前先 `unquote`，沿用现状）
  - POST /Groups：resolve（body `externalId` → `displayName`）→ 命中：display 不同则改名（IntegrityError → `scim_error(409, ...)`），200；未命中：create（display 必填）→ **201**。响应体 `{schemas: [_GROUP_SCHEMA], id: str(pk), displayName, externalId?, members: <echo>}`；随后 `_apply_members`
  - PATCH /Groups/`<ident>`：resolve（body externalId → URL ident）；404 = 未注册；displayName 变化同上改名；Operations Add/Remove 沿 `_parse_operations`（大小写不敏感语义保留）
  - `_toggle` 目标分派：`mapping.project` → ProjectMember 开关（现状）；`mapping.unit` → add: `IamUnitMember.get_or_create(unit, user, defaults={'source': UnitMemberSource.SCIM})`（不覆盖既有 source）、remove: `filter(unit, user, source='scim').delete()`；两者皆空 → no-op（未映射注册行幂等吃下）
  - GET /Groups/ 列表行加 `id`；GET /Groups/`<ident>`：resolve 后按目标返回（unit 目标返回 `{members: [{value: str(user_id), source}]}`）
- Consumes: Task 6 列；`scim_views._authenticate` / `_load_user` / `scim_utils.read_json_body` / `scim_error`。

- [ ] **Step 1: 跑既有组测试记录基线** — Run: `PYTEST label_studio/iam/tests/test_scim_views.py -v`，Expected: PASS（拆分前基线）
- [ ] **Step 2: 写失败测试**（Bearer 头沿用 `test_m2_review_fixes.py` 模式）：
  - `test_post_creates_registry_row_with_id_and_201`：新组 POST → 201、`id` 等于 str(pk)、未映射无目标时 members no-op
  - `test_post_idempotent_repush_returns_200`：同 externalId 重推 → 200、不新建行
  - `test_display_rename_follows`：externalId 相同、displayName 变化 → 行 display 更新
  - **`test_rename_to_taken_display_returns_409`**（Review Focus #5）
  - `test_patch_by_numeric_id_and_by_display_both_resolve`；`test_patch_renames_via_display`
  - `test_unit_target_add_remove_toggles_unit_members`：组映射 unit 后 Add/Remove 成员 → `IamUnitMember` 增/删；Add 对已有 manual 行不覆盖 source；Remove 不删 manual/oidc 行
  - `test_capitalized_ops_still_work`（既有大小写语义回归）
- [ ] **Step 3: 跑新测试确认失败** — Run: `PYTEST label_studio/iam/tests/test_scim_groups_registry.py -v`，Expected: FAIL
- [ ] **Step 4: 实现拆分与注册表逻辑**（新文件顶部 `from iam.scim_views import _authenticate, _load_user`，非模型导入可顶层）
- [ ] **Step 5: 全量回归** — Run: `PYTEST label_studio/iam -v`，Expected: 全 PASS（组旧用例因 URL/name 不变应全部沿用通过）
- [ ] **Step 6: Commit** — `git commit -m "feat: IAM-U7: scim group registry stable-key addressing and rename follow"`

---

### Task 8: OIDC claim→部门 join/demote

**Files:**
- Modify: `label_studio/iam/oidc_provisioning.py`
- Test: `label_studio/iam/tests/test_oidc_unit_provisioning.py`

**Interfaces:**
- Produces:
  - `claim_matches(claims: dict, mapping: 'IamClaimRoleMapping') -> bool`：标量/列表成员比较，从现 `resolve_role` 逻辑提取（`resolve_role` 改调用它，行为不变）
  - `resolve_role` 增加**跳过** unit-only 行（`mapping.role` 为空 → continue 扫描后续行）
  - `provision_oidc_user` 在 role 判定后追加部门联动：命中行（claim 名**在场**且 `claim_matches`）→ `get_or_create(unit, user, defaults={'source': OIDC})`（不覆盖既有 source）；在场但不匹配的行 → 其 unit 若不被任何命中行支撑 → 删 `filter(unit, user, source='oidc')` 行；**claim 名缺席的行不参与 demote**（Review Focus #4）。返回值扩为 `(user, created, unit_effect: dict)`（`{'joined': [unit_path...], 'removed': [unit_path...]}`，供 Task 9 审计）
- Consumes: Task 1/6 模型。**注意**：`oidc_views.py` 调用处解包需同步改为三元。

- [ ] **Step 1: 写失败测试**——claim 行指 unit（含 role 或纯 unit）：登录 join 部门；值变化后旧部门行被删、新部门 join；**`test_missing_claim_name_does_not_remove_units`**（groups claim 整个缺席 → 部门行原样）；manual/scim 行永不被 demote 删；unit-only 行不干扰 role 解析（role 走后续行/默认）
- [ ] **Step 2: 跑测试确认失败** — Run: `PYTEST label_studio/iam/tests/test_oidc_unit_provisioning.py -v`，Expected: FAIL
- [ ] **Step 3: 实现**（含 `oidc_views.py` 解包处同步）
- [ ] **Step 4: 回归** — Run: `PYTEST label_studio/iam -v`，Expected: 全 PASS（`test_oidc_provisioning`/`test_m1_review_fixes` 既有断言无回归）
- [ ] **Step 5: Commit** — `git commit -m "feat: IAM-U8: oidc claim to unit join and demote on login"`

---

### Task 9: 审计全落点 + audit/explain API

**Files:**
- Modify: `label_studio/iam/scim_groups.py`（member add/remove、rename 审计）
- Modify: `label_studio/iam/scim_views.py`（ScimUsersView.post → `scim_user_provision` 审计）
- Modify: `label_studio/iam/oidc_provisioning.py`（`login_provision` 审计，detail 含 role/created/joined/removed）
- Modify: `label_studio/iam/api.py`（Task 5 六端点落 manual 审计；新增 `OrgAuditAPI` / `OrgAccessExplainAPI`）
- Modify: `label_studio/iam/units.py`（`explain_user_access`）
- Modify: `label_studio/iam/urls.py`（两条路由：`audit/` name=`org-audit`、`access/` name=`org-access-explain`，均挂 `api/iam/organizations/<pk>/` 下）
- Test: `label_studio/iam/tests/test_audit_and_explain.py`

**Interfaces:**
- Produces:
  - 审计 `record` 落点全集（event 值按设计 §5.6：`login_provision`/`scim_user_provision`/`scim_group_rename`/`scim_group_member_add`/`scim_group_member_remove`/`unit_create`/`unit_rename`/`unit_move`/`unit_delete`/`unit_member_add`/`unit_member_remove`/`unit_project_link`/`unit_project_unlink`；rule 人类可读含稳定 ID，如 `'/交付部(#12) → project#5'`）
  - `GET /api/iam/organizations/<pk>/audit/` → query `?user=&source=&limit=&offset=`（默认 limit 50、max 200）→ `{total, results: [{id, user, email, source, event, rule, detail, created_at}]}`
  - `GET /api/iam/organizations/<pk>/access/`：
    - `?user=<id>` → `{user, is_admin, projects: [{project, direct: bool, units: [{member_path, linked_path, inherited, source}]}]}`（admin：全组织项目、units 空、is_admin=true；inherited = linked unit 是 member unit 的严格子孙）
    - `?project=<id>` → `{project, users: [{user, email, admin, direct, units: [...]}]}`（admin 用户 admin=true；unit 来源用户含路径分解；direct=enabled ProjectMember）
  - `units.explain_user_access(user: 'User', organization_id: int) -> list[dict]`（正向分解，API 层组装反向）
- Consumes: Task 3 判定、Task 6 `record`、Task 7/8 效果元数据。

- [ ] **Step 1: 写失败测试**——SCIM 组 Add/Remove/rename 各落一条（断言 rule 与 detail）；SCIM POST Users 落 `scim_user_provision`；OIDC 登录落 `login_provision`（detail 含 joined/removed 路径）；管理 API 增删/挂载各落 manual 事件；audit 列表 user/source 过滤与分页；explain 正向（direct+本部门+父部门继承三种来源，断言 inherited 与路径）；explain 反向（项目视角列出 admin/direct/unit 三类用户）
- [ ] **Step 2: 跑测试确认失败** — Run: `PYTEST label_studio/iam/tests/test_audit_and_explain.py -v`，Expected: FAIL
- [ ] **Step 3: 实现全落点 + 两个 API**
- [ ] **Step 4: 全量回归** — Run: `PYTEST label_studio/iam -v`，Expected: 全 PASS
- [ ] **Step 5: Commit** — `git commit -m "feat: IAM-U9: audit landing points and access explain api"`

---

### Task 10: IdpClaims/IdpGroups API 的 unit 扩展

**Files:**
- Modify: `label_studio/iam/api.py`（`IdpClaimMappingsAPI` / `IdpGroupMappingsAPI` 及 Detail delete）
- Test: `label_studio/iam/tests/test_idp_api.py`（追加）

**Interfaces:**
- Produces:
  - claim GET 行 `+ unit, unit_path`；POST `{claim_name, claim_value, role?, unit?}`——`role` 与 `unit` 至少其一（400），unit 须属本组织（400）
  - group GET 行 `+ unit, unit_path`；POST `{scim_group_display, project? | unit?}`——project 与 unit **恰一**（双空/双有 400）；沿用跨租户校验
- Consumes: Task 6 模型。

- [ ] **Step 1: 写失败测试**——claim 带 unit 建/查；claim 双空 400；unit 跨组织 400；group 指向 unit 建/查；group 双空与双有各 400
- [ ] **Step 2: 跑测试确认失败** — Run: `PYTEST label_studio/iam/tests/test_idp_api.py -v`，Expected: 新用例 FAIL
- [ ] **Step 3: 实现校验与响应扩展**
- [ ] **Step 4: 跑测试通过** — Run: `PYTEST label_studio/iam/tests/test_idp_api.py -v`，Expected: PASS（含既有用例）
- [ ] **Step 5: Commit** — `git commit -m "feat: IAM-U10: idp claim and group mapping apis accept unit targets"`

---

### Task 11: ApiConfig 映射 + OrgUnitsPage

**Files:**
- Modify: `web/apps/labelstudio/src/config/ApiConfig.js`（iam 段追加）
- Create: `web/apps/labelstudio/src/iam/OrgUnits/OrgUnits.tsx` + `OrgUnits.module.css`
- Test: `web/apps/labelstudio/src/iam/OrgUnits/OrgUnits.test.tsx`

**Interfaces:**
- Produces（ApiConfig 新键，页面与 Task 12 使用）：
  ```
  iamUnits: "/iam/organizations/:pk/units",  iamUnitSave: "PATCH:/iam/organizations/:pk/units/:unitId",
  iamUnitDelete: "DELETE:/iam/organizations/:pk/units/:unitId",
  iamUnitProjects: "/iam/organizations/:pk/units/:unitId/projects",  iamUnitProjectDelete: "DELETE:/iam/organizations/:pk/units/:unitId/projects/:projectId",
  iamUnitMembers: "/iam/organizations/:pk/units/:unitId/members",  iamUnitMemberDelete: "DELETE:/iam/organizations/:pk/units/:unitId/members/:userId",
  iamAudit: "/iam/organizations/:pk/audit",  iamAccess: "/iam/organizations/:pk/access"
  ```
  （无方法前缀 = GET；参照文件内既有写法）
- `OrgUnitsPage`：useQuery `["iam", "units", orgId]`；树渲染按 `path` 排序、深度缩进用 module.css；每行操作：新建子部门（行内 Input + Button，`iamUnits` POST `{name, parent: row.id}`）、改名（`iamUnitSave` PATCH `{name}`）、移动（Select 列出其它部门 + 「移到顶层」）、删除（守卫 400 走 toast 展示 detail）；挂载项目区（Select 本组织项目，`iamUnitProjects` POST）；成员区（展开行内列表 `iamUnitMembers` + email 搜索添加复用 `users` invoke 模式 + 移除）；页面尾部 `OrgUnitsPage.title = "组织结构"; OrgUnitsPage.path = "/org-units";`
- 风格约束：`Button/Input/Select/useToast` from `@humansignal/ui`；useMutation onSuccess invalidate 对应 queryKey；错误 toast 展示服务端 detail。

- [ ] **Step 1: 写失败测试**（参照 `IdpSettings.test.tsx`：mock `getApiInstance().invoke` + `useAuth`）——渲染树（mock 三部门，断言「交付部」「一科」按序出现）；点「新建子部门」调用 `iamUnits` POST；删除调用 `iamUnitDelete`
- [ ] **Step 2: 跑测试确认失败** — Run: `cd web && bun test --dom apps/labelstudio/src/iam/OrgUnits/OrgUnits.test.tsx`，Expected: FAIL
- [ ] **Step 3: 实现 ApiConfig 追加与页面**
- [ ] **Step 4: 跑测试通过** — Run: `cd web && bun test --dom apps/labelstudio/src/iam/OrgUnits/OrgUnits.test.tsx`，Expected: PASS
- [ ] **Step 5: Commit** — `git commit -m "feat: IAM-U11: org units settings page with tree render"`

---

### Task 12: AuditPage（审计列表 + 访问分解）

**Files:**
- Create: `web/apps/labelstudio/src/iam/Audit/Audit.tsx` + `Audit.module.css`
- Test: `web/apps/labelstudio/src/iam/Audit/Audit.test.tsx`

**Interfaces:**
- Produces: `AuditPage`：上方审计列表（`iamAudit` GET，source Select 过滤 oidc/scim/manual、「加载更多」分页；行展示 email/event/rule/created_at）；下方访问分解面板（user_id 输入 → `iamAccess` GET `?user=`，逐项目列出 direct 与 units 来源，`inherited` 显示「继承自 {member_path}」）。
  `AuditPage.title = "访问审计"; AuditPage.path = "/audit";`
- Consumes: Task 11 ApiConfig 键、Task 9 API 形状。

- [ ] **Step 1: 写失败测试**——渲染审计行（mock 两条事件，断言 rule 文本出现）；选 source 过滤后 invoke 带 query；explain 面板输入后渲染「继承自 /交付部」
- [ ] **Step 2: 跑测试确认失败** — Run: `cd web && bun test --dom apps/labelstudio/src/iam/Audit/Audit.test.tsx`，Expected: FAIL
- [ ] **Step 3: 实现页面**
- [ ] **Step 4: 跑测试通过** — Run: `cd web && bun test --dom apps/labelstudio/src/iam/Audit/Audit.test.tsx`，Expected: PASS
- [ ] **Step 5: Commit** — `git commit -m "feat: IAM-U12: audit log and access explain page"`

---

### Task 13: IdpSettings 扩展 + Settings 菜单接线

**Files:**
- Modify: `web/apps/labelstudio/src/iam/IdpSettings/IdpSettings.tsx` + `IdpSettings.test.tsx`
- Modify: `web/apps/labelstudio/src/pages/Settings/index.jsx`
- Test: 上述 test.tsx 内追加用例

**Interfaces:**
- Produces:
  - claim 行渲染 `→ 部门 {unit_path}`（role 空时显示部门，两者都有都显示）；claim draft 增加「部门」Select（`iamUnits` 拉列表、可空占位「不映射部门」），`iamIdpClaimAdd` body 带 `unit`
  - 组映射新增添加表单（现状只有列表+删除，无 UI 添加——补齐该占位）：`{scim_group_display, project? | unit?}` 二选一 Select；组行渲染 `→ 部门 /路径` 或 `→ 项目 #id`
  - Settings `menuItems` 追加 `isAdmin && OrgUnitsPage, isAdmin && AuditPage`，`pages` 表同步（`# [iam] 定制点` 注释更新）
- Consumes: Task 11/12 页面、Task 10 API。

- [ ] **Step 1: 写失败测试**——claim 行显示部门目标；组添加表单提交带 unit；页面注册（沿现有测试断言方式）
- [ ] **Step 2: 跑测试确认失败** — Run: `cd web && bun test --dom apps/labelstudio/src/iam/IdpSettings/IdpSettings.test.tsx`，Expected: 新用例 FAIL
- [ ] **Step 3: 实现三处修改**
- [ ] **Step 4: 跑 iam 全部前端测试** — Run: `cd web && bun test --dom apps/labelstudio/src/iam`，Expected: PASS（含既有用例）
- [ ] **Step 5: Commit** — `git commit -m "feat: IAM-U13: idp settings unit targets and settings menu wiring"`

---

### Task 14: e2e seed 扩展与继承用例

**Files:**
- Modify: `web/apps/labelstudio-e2e/seed/seed_iam.py`（幂等追加：交付部/一科/二科 + 项目「uma-e2e」最小 label config + 1 task + 挂载一科 + annotator ∈ 交付部 manual）
- Modify: `web/apps/labelstudio-e2e/src/e2e/iam.cy.ts`（追加用例）
- Test: 运行 e2e（环境要点：`COLLECT_ANALYTICS=false`、`FRONTEND_HMR=true` Django + Vite :8010、8080 被占则 8082 + `CYPRESS_BASE_URL` 覆盖）

**Interfaces:**
- Produces: e2e 断言：
  - `组织结构页渲染部门树`：admin 登录 → `/settings/org-units` 出现「交付部」「一科」「二科」
  - `annotator 继承可见并可标注`：annotator（∈ 交付部）登录 → `/projects/` 出现「uma-e2e」；`cy.request` GET `/api/projects/<pk>/` 200；POST `/api/tasks/<task_id>/annotations/` → 2xx（标注提交，不只是列表可见）
- Consumes: Task 11 页面路由、Task 4 继承。seed 里的 id（org/project/unit/task）打印 stdout 供用例定位，或用例内 `cy.request` 查询。

- [ ] **Step 1: 扩展 seed**（幂等 `get_or_create`；label config 抄 `label_studio/projects/tests/fixtures/` 中最简配置；`Task.objects.create(project=..., data={'text': 'e2e'}))`
- [ ] **Step 2: 追加 e2e 用例并跑全流程** — Django：`COLLECT_ANALYTICS=false FRONTEND_HMR=true uv run python label_studio/manage.py runserver 8080`（被占则 8082）；`cd web && bun run dev`；seed：`DJANGO_DB=sqlite uv run python web/apps/labelstudio-e2e/seed/seed_iam.py`；e2e：`cd web && CYPRESS_BASE_URL=http://localhost:8080 bun run ls:e2e -- --spec 'src/e2e/iam.cy.ts'`，Expected: 新旧用例全 PASS（断言失败先查根因，区分程序 bug 与数据问题，禁止改程序凑用例）
- [ ] **Step 3: Commit** — `git commit -m "test: IAM-U14: e2e org unit tree render and inherited labeling"`

---

### Task 15: 文档、lint 门禁与全量回归

**Files:**
- Modify: `MEMORY.md`（仓库根，IAM 小节追加部门层级要点）
- Modify: `docs/superpowers/guides/oidc-keycloak-local.md`（追加「部门映射」小节：SCIM 组→部门绑定与改名跟随的手测步骤）
- Modify: `~/.claude/projects/-home-humphery-workspace-humphery755-dev-label-studio/memory/iam-enforcement-landed.md`（追加本子项目条目）

**Interfaces:**
- Consumes: 全部任务。

- [ ] **Step 1: 更新文档**（上列三处；MEMORY.md 记录：unit path 语义、SCIM 组注册表稳定键、explain API、e2e 运行命令）
- [ ] **Step 2: lint 门禁** — Run: `make fmt-check`（改动文件 ruff + biome），Expected: PASS；不过则 `make fmt` 后复跑
- [ ] **Step 3: 后端全量** — Run: `PYTEST label_studio -n auto`（CI 跑法，排除 integration 标记），Expected: 全 PASS
- [ ] **Step 4: 前端全量** — Run: `cd web && bun run test:unit`，Expected: PASS
- [ ] **Step 5: e2e 全量** — Run: Task 14 环境 + `cd web && CYPRESS_BASE_URL=... bun run ls:e2e`，Expected: 全 PASS
- [ ] **Step 6: Commit** — `git commit -m "docs: IAM-U15: org units runbook and guides"`；随后走独立评审（requesting-code-review）再议合并

---

## Self-Review 记录

- **Spec 覆盖**：§5 模型→Task 1/6；§6 判定与接入→Task 3/4（§6.1 无例外 OR、§6.2 生命周期均有对应测试）；§7.1→Task 7；§7.2→Task 8；§7.3→Task 9（scim_user_provision）；§8→Task 5/9/10；§9→Task 11/12/13；§10→各测试任务 + Task 14；§11 里程碑→任务分组一致；§12 留给实施者项未越界。
- **设计修正（交付时向用户说明）**：设计 §6.2「硬移除（如 MembersAPI.remove）清除部门行」与现实不符——`OrganizationMemberDetailAPI.delete` 实为 `member.soft_delete()`（与 SCIM 停用同 chokepoint，数据层无法区分临时/永久移除）；真硬删只发生在 org/user 行删除，由 `on_delete=CASCADE` 天然覆盖（Task 1 `test_user_delete_cascades_unit_members` 钉住）。故无清理钩子代码，软删一律保留部门行（与设计「软停用保留」自洽，且复活场景=组织重新加回，部门关系随之恢复属预期）。
- **中间件**：新管理 API 全在 `/api/iam/` 豁免前缀下，无需改 `middleware.py`。
- **类型一致**：`record(organization_id, event, *, source, ...)`、`resolve_group(idp, *, external_id, ident)`、`claim_matches(claims, mapping)`、`explain_user_access(user, organization_id)` 跨任务引用已对齐；`provision_oidc_user` 返回三元与 `oidc_views` 解包同步已标注。
