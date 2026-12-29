# IAM 部门层级（Org Units）设计 — 树变更自动跟随 / 界面可视化层级 / 逐级授权审计

日期：2026-12-27
状态：已评审（builder check 4 问 + 2 次要全部落回正文，见 §4/§5.1/§6/§7.1/§10/§11）
前置：`2026-12-24-iam-enforcement-design.md`（强制层）、`2026-12-25-iam-oidc-scim-design.md`（OIDC/SCIM）

## 1. 意图与动机

OIDC/SCIM 子项目落地后，层级（部门树）能「传输」进来，但平台消费端是**扁平字符串精确匹配**：

- claim 值（`oidc_provisioning.py::resolve_role`）与 SCIM `displayName`（`scim_views.py::_mapping`）都是易变字符串，**没有稳定 ID**——IdP 侧改名即失配（树变更不跟随）；
- 系统内没有任何层级实体，界面看不到树（不可视化）；
- 每次供给决策不留痕，答不了「用户为何能访问项目 Y、经由哪一级」（无逐级审计）；
- 「上级统管下级」只能靠 IdP 侧把人手工挂进每个子组拼出来（无继承语义）。

本子项目在组织（租户）内新增**平台侧部门树**，一次解决以上四点。

### 用户已确认的两个决定

- **方案一（平台部门树）**而非轻量增强（externalId 跟随 + 字符串伪树 + 审计表）——后者继承不落地、审计答不了逐级。
- **统管范围 v1 = 仅项目访问继承**：部门负责人（annotator）自动可见/标注本部门子树的项目；管理动作仍需 org admin。不引入第三级角色。

## 2. 目标 / 非目标 / 反目标

**目标**

1. **树变更自动跟随**：IdP 组改名/挪动后，平台绑定与成员关系不断裂；SCIM 组以稳定键寻址，displayName 自动跟随更新。
2. **界面可视化层级**：管理员在 Settings「组织结构」页看到部门树、成员数、挂载项目、IdP 组绑定，并可增删改/挂项目/管成员。
3. **逐级授权审计**：每次供给与管理变更落审计事件（命中规则 + 部门路径快照）；explain API 现算「用户 X 为何能访问项目 Y」——直接成员 / 本部门 / 父部门继承，逐级呈现。
4. **统管继承**：人在「交付部」→ 自动获得一科/二科所挂项目的访问权（子树继承）。

**非目标（v1 明确不做）**

- 部门级管理权（三级角色体系）；后续里程碑再议。
- SCIM Group.members 全量镜像存储——只存效果（ProjectMember/IamUnitMember），组行不存成员清单。
- OIDC claim 值改名的自动跟随：claim 是字符串，Keycloak 路径改名必失配（无稳定 ID 可寻址）；Entra GUID claims 天然安全。文档明示该局限。
- 审计保留策略/导出；RP-initiated logout 等既有 deferred minors 不变。

**反目标**

- 不迁移强转旧 `IamScimGroupMapping.project` 语义——旧 group→project 行为保持不变，与 group→unit 共存。
- 不物化派生 ProjectMember 行（查询时判定，根因解决，避免派生行与手工行混淆、变更重算的拆东墙补西墙）。

## 3. 约束

- **双 DB 兼容**（SQLite/PG 硬性要求）：路径匹配用 Django ORM `startswith`（编译时自动转义 LIKE 通配符）；**不用** SQL `Replace` 函数重算路径（同名嵌套会误替换），改为 Python 循环前缀替换（部门树规模小）。
- **迁移安全**（0009 教训：PG pending trigger events）：新迁移只含新表 + AddField/AlterField 小改，不碰 organization/project 大表，无数据回填。
- **iam 模块纪律**：顶层禁止 import 模型（models.py/migrations 除外）；原文件定制点 `# [iam]` 标注；单文件 <1000 行（`scim_views.py` 的组逻辑拆出到新文件 `iam/scim_groups.py`）。
- **SCIM 合规性修复顺带完成**：RFC 7644 要求 POST /Groups 响应含 `id`——现状缺失，Entra 等真实 IdP 会在建组阶段失败；本设计把组行升级为 SCIM Group 资源注册表（返回 `id`、支持按 id 寻址）。

## 4. 方案取舍记录

| 决定点 | 选项 | 结论 |
|---|---|---|
| 部门树载体 | 新 `IamOrgUnit` 自引用树 vs 复用 Organization 多级 | **新表**：不动上游 Organization 语义，符合社区版定制策略 |
| 继承生效方式 | 查询时判定 vs 物化 ProjectMember 行 | **查询时判定**（见反目标） |
| SCIM 组寻址 | displayName vs 我方 `id` + IdP `externalId` 稳定键 | **稳定键优先**：externalId → 我方 id → displayName（向后兼容） |
| 旧 group→project 映射 | 保留共存 vs 迁移强转 | **共存**：`project` 改 nullable，新增 `unit` nullable，一行至多指一个目标 |
| OIDC claim 是否接部门 | 接 vs 不接 | **接**：纯 OIDC（无 SCIM）场景部门树才不是死功能 |
| 部门成员来源冲突 | — | `source`（scim/oidc/manual）三源；SCIM Remove 只删 scim 来源行，手工成员不被 IdP 移组误删 |
| disabled 直接行 vs 继承 | OR 不设例外 vs 例外压制 | **无例外 OR**（见 §6.1） |
| 部门行与组织成员生命周期 | — | 软停用保留、硬移除清除（见 §6.2） |
| SCIM POST /Groups 返回码 | 恒 200 vs RFC 区分 | **新建 201 / 幂等重推 200**，均含 `id`（RFC 7644 §3.3） |

## 5. 数据模型（`iam/models.py` + 迁移 0004）

### 5.1 IamOrgUnit — 部门树

```
organization  FK(organizations.Organization, CASCADE)  related_name='iam_org_units'
parent        FK('self', PROTECT, null=True)            related_name='children'
name          CharField(128)          # 禁 '/'
path          CharField(1024)         # 物化路径 '/交付部/一科'；根 = '/交付部'
created_at / updated_at
unique_together: ('organization', 'path')   # 蕴含同级同名唯一
```

- 路径维护：create → `parent.path + '/' + name`（根 = `'/' + name`）；rename/move → 事务内 Python 循环，自身与所有子孙按前缀长度拼接重写（`new_prefix + old[len(old_prefix):]`）。
- 移动防环：候选父的 `path` 以自身 `path` 开头 → 400。
- 删除守卫：有子部门/成员/项目挂载/**组或 claim 绑定**（含 `IamClaimRoleMapping.unit` 引用，SET_NULL 会让 role 也为空的行变成两个目标皆空）时 400（`PROTECT` 仅作数据库兜底）。

### 5.2 IamUnitMember — 部门成员

```
unit   FK(IamOrgUnit, CASCADE)  related_name='iam_members'
user   FK(User, CASCADE)        related_name='iam_unit_memberships'
source CharField(16) choices: scim / oidc / manual   default='manual'
unique_together: ('unit', 'user')
```

### 5.3 IamUnitProjectLink — 部门↔项目挂载

```
unit     FK(IamOrgUnit, CASCADE)   related_name='project_links'
project  FK('projects.Project', CASCADE)  related_name='iam_unit_links'
unique_together: ('unit', 'project')
```

挂载校验：project.organization 必须 == unit.organization（跨租户守卫，同组映射）。

### 5.4 IamScimGroupMapping → 组资源注册表（就地扩展，不换表）

```
+ external_id  CharField(255, null=True, blank=True)   # IdP 侧组稳定 ID
~ project      → null=True
+ unit         FK(IamOrgUnit, SET_NULL, null=True)      # 二选一目标
unique_together 追加: ('idp', 'external_id')            # 两引擎 NULL 均不参与唯一
（保留 ('idp', 'scim_group_display') 唯一——display 即组名，一行一组）
```

行 = 一个 SCIM Group 资源：`str(pk)` 即返回给 IdP 的 `id`；`scim_group_display` 为当前显示名（改名跟随的更新对象）；`external_id`/我方 `pk` 为稳定寻址键；`project`/`unit` 至多一个非空（均空 = 未映射的注册行，幂等吃下 IdP 推送的无关组）。

### 5.5 IamClaimRoleMapping → 可选部门目标

```
~ role  → null=True, blank=True
+ unit  FK(IamOrgUnit, SET_NULL, null=True)
```

一行 claim 值可指 role、unit 或两者都有；`clean()` 校验至少其一。既有行不受影响。

### 5.6 IamAuditEvent — 审计事件

```
organization  FK(organization)
idp           FK(IamIdentityProvider, null=True)
user          FK(User, null=True)        # 涉及用户
source        CharField(16): oidc / scim / manual
event         CharField(32): login_provision / scim_user_provision /
              scim_group_rename / scim_group_member_add / scim_group_member_remove /
              unit_create / unit_rename / unit_move / unit_delete /
              unit_member_add / unit_member_remove /
              unit_project_link / unit_project_unlink
rule          CharField(255, blank=True) # 命中规则快照，如 'claim groups=/交付部 → /交付部'
detail        JSONField(default=dict)    # 快照：unit_path、role、project、display、external_id…
created_at    auto_now_add
索引: (organization, id) —— Django Index.fields 不支持方向前缀；审计列表 order_by('-pk') 的反向扫描即覆盖（§5.6 实施修正）
```

审计是 append-only 历史（路径/规则以字符串快照存，后续改名不改写历史）；「当前生效关系」由 explain API 现算，不读审计。

## 6. 解析与判定（新模块 `iam/units.py`）

```python
subtree_unit_ids(org_id, paths) -> set[int]      # Q(path=path) | Q(path__startswith=path + '/')
project_ids_for_user_via_units(user, org) -> set[int]
user_has_unit_access(user, project) -> bool     # 与上同一谓词，explain 复用
explain_user_access(user, org) -> list[dict]     # 每个可见项目 → {project, direct, units: [{member_path, linked_path, inherited, source}]}
```

**Enforcement 接入点（仅两处，均为 iam 自有文件）**：

- `iam/access.py::accessible_projects`：annotator 分支追加 `| Q(id__in=via_units)`；
- `iam/mixins.py::ProjectMixin.has_permission`：**嵌在活动成员资格子句内**追加 `or user_has_unit_access(user, self)`——完整式：`has_active_membership(...) and (is_org_admin(...) or ProjectMember...exists() or user_has_unit_access(...))`。放外层会让被停用用户凭陈旧部门行保访问（授权洞）。

总闸 `enforcement_enabled()` 语义不变。admin 分支不动（本就全见）。

**继承方向**：用户 ∈ U → 可见 U 及其全部子孙所挂项目。一科成员不见二科项目；交付部成员（负责人）见一科+二科项目。

### 6.1 判定点充分性与继承/直接关系语义（builder check 裁决）

**两处判定点覆盖完整标注链路——已用代码证据核验**（unit 用户与今天的 ProjectMember 用户走的是**同一组门**）：

- 提交标注的作者校验 `check_annotation_author`（`tasks/api.py:70`）查的是 `project.organization.has_user(...)`（组织成员），不查 ProjectMember；
- 批量导入的标注归属（`tasks/serializers.py:767` 一带）读组织 `members`，不查 ProjectMember；
- `Project.annotators()`（`projects/models.py:1028`）= 组织团队 ∪ 项目直邀，unit 用户在团队侧天然计入（next_task 的随机化计数、统计口径均不缺人）；
- 任务取数走 data manager `ACCESSIBLE_PROJECTS_FUNCTION`（即 `iam.access.accessible_projects`，已有测试 `test_data_manager_accessible_projects_matches_iam` 钉住）。

**已知展示局限（文档明示）**：项目 Members 标签页列的是显式 ProjectMember 行，unit 继承用户不出现在那里——完整来源分解由 explain API + 组织结构页承担（后续可作 deferred minor 改进）。

**直接 enabled=False 行不压制继承（无例外 OR）**：直接「移除成员」只撤销直接来源；部门来源的撤销杠杆在部门成员管理里。理由：`enabled=False` 行会被旧 SCIM 组→项目同步在**移组时副作用产生**（`_toggle(enabled=False)`）——若视为显式 deny，一条机制会毒化另一条机制的授权。每个授权来源有且只有一个匹配的撤销入口，explain API 让管理员知道从哪里切断。

### 6.2 部门行与组织成员生命周期

- **软停用**（SCIM active=false、撤销批准、member.soft_delete）：保留 IamUnitMember 行——临时停用不应清掉部门归属；重新启用/IdP 再同步后关系自洽恢复。门控不受影响（`has_active_membership` 已在子句外层把关）。
- **硬移除**（组织成员行被删除，如 MembersAPI.remove）：事务内连带清除该用户在该组织的全部 IamUnitMember 行——防止「再加回来时旧部门悄悄复活」。

## 7. 供给联动

### 7.1 SCIM Groups（逻辑拆至新文件 `iam/scim_groups.py`，URL/视图名不变）

寻址解析（稳定键优先）：`externalId`（body 内）→ URL 段为数字 → 按 `pk` → 按 `scim_group_display`（兼容现状）。

- **POST /Groups**：解析或建组行——**新建返回 201、幂等重推（按 externalId/display 命中存量）返回 200**，两个响应体都含完整资源与 `id: str(pk)`（补 RFC 7644 §3.3 合规；`meta.location` 为可选项不提供）；body displayName 与存量不同 → 更新 display（**改名跟随**）；members 逐个套用目标效果。
- **PATCH /Groups/\<id 或 display\>**：body displayName 变化 → 同上；Operations Add/Remove（op 大小写不敏感语义保留）。
- 目标效果：`project` → ProjectMember.enabled 开关（现状语义）；`unit` → IamUnitMember 增删（add 用 get_or_create 不覆盖既有 source；remove 仅删 `source='scim'` 行）。
- display 改名撞唯一约束 → 409（陈旧重复行，提示管理员清理）。
- 每次组操作落审计：`scim_group_member_add/remove`（rule=`'<display>(#pk) → <target>'`）、`scim_group_rename`（detail 存新旧名）。

### 7.2 OIDC 登录（`provision_oidc_user` 扩展）

- role 判定不变（unit-only 行不参与 role 解析，继续扫描后续行）。
- **部门 join**：遍历 unit 非空的 claim 行，命中（与 resolve_role 同匹配语义）→ `get_or_create(unit, user, source='oidc')`（不覆盖既有 source）。
- **部门 demote（精确语义）**：claim 名**在场**但其值不匹配的行 → 其目标部门中，若用户存在 `source='oidc'` 成员行，且该部门不被其它命中行支撑 → 删除该行。claim 名缺席（如 scope 被砍）→ 不动作，防误删。
- 落审计 `login_provision`：role、joined_units、removed_units、命中规则，一次一条。

### 7.3 SCIM Users

`provision_scim_user` 不变；补一条 `scim_user_provision` 审计。

## 8. 管理 API（`iam/api.py` + `iam/urls.py`，均 `_assert_org_admin`）

```
GET    /api/iam/organizations/<pk>/units/                       列表（含 member_count/project_count）
POST   /api/iam/organizations/<pk>/units/                       {name, parent?}
PATCH  /api/iam/organizations/<pk>/units/<unit_id>/             {name?, parent?}  改名/移动
DELETE /api/iam/organizations/<pk>/units/<unit_id>/             空树守卫
GET/POST      /units/<id>/projects/                             挂载（跨租户守卫）
DELETE        /units/<id>/projects/<project_id>/
GET/POST      /units/<id>/members/                              手工加成员（须为组织成员）
DELETE        /units/<id>/members/<user_id>/                     管理员删除（任意 source）
GET    /api/iam/organizations/<pk>/audit/                        ?user=&source=&limit=&offset
GET    /api/iam/organizations/<pk>/access/                       ?user= 现算全量来源分解
GET    /api/iam/organizations/<pk>/access/                       ?project= 反向：谁能访问此项目、为何
```

管理操作（含手工成员/挂载）落 `manual` 审计事件。IdpClaims/IdpGroups 既有 CRUD 扩展：claim 行可带 `unit`；组行 `project`/`unit` 二选一校验。

## 9. 前端（`web/apps/labelstudio/src/iam/`）

1. **OrgUnitsPage**（`OrgUnits/OrgUnits.tsx`）：树按 path 排序、缩进渲染；行内操作：新建子部门/改名/移动/删除/挂载项目/成员查看与手工增删；显示成员数、项目数、绑定组。风格与 IdpSettings 一致（useQuery + invoke + 原生 form + module.css + 语义 token）。
2. **AuditPage**（`Audit/Audit.tsx`）：审计列表（user/source 过滤）+ access-explain 面板（选用户 → 项目来源分解：直接成员 / 本部门（路径）/ 父部门继承（路径链））。
3. **IdpSettings 扩展**：claim 映射行加可选部门选择；组绑定加部门目标选项（与项目二选一）。
4. **Settings 菜单**：新增「组织结构」「访问审计」（isAdmin 门控）。
5. ApiConfig.js 增补端点映射；页面级 isAdmin 门控沿 IdpSettings 现状（deferred minor 不变）。

## 10. 测试与 e2e

- **后端**（pytest，`iam/tests/`）：路径维护（建/改/挪/防环/同级同名）、子树解析、accessible_projects/has_permission 继承集成（**含 unit 用户 GET 项目详情 + 提交标注全链路**）、SCIM 组注册表（返回 id 与 201/200 状态码、按 id 寻址、改名跟随、display 撞名 409、externalId upsert）、claim join/demote 精确语义、审计落点全覆盖、explain 两种模式、跨租户守卫、管理 API CRUD、生命周期（软停用保留/硬移除清除部门行）。
- **前端**：OrgUnitsPage/AuditPage 单测（沿 IdpSettings.test.tsx 模式）。
- **e2e**（`labelstudio-e2e`）：seed 建部门树（交付部/一科/二科）+ 挂载；断言：组织结构页树渲染；**annotator ∈ 交付部 → /projects/ 列表出现一科所挂项目，且能打开项目并完成一次标注提交（继承不只是可见）**——统管语义的浏览器级证据。运行要点沿用：COLLECT_ANALYTICS=false、seed_iam.py 扩展。

## 11. 里程碑

| 里程碑 | 内容 |
|---|---|
| M1 模型与继承 | 5.1-5.3 模型迁移、`iam/units.py` 解析、enforcement 两处接入、管理 API（units/links/members）、生命周期清理、测试 |
| M2 供给联动与审计 | 组注册表扩展（5.4/5.5）、`scim_groups.py` 拆分与稳定键寻址、claim→unit、审计模型与全落点、IdpClaims/IdpGroups API 的 unit 扩展（随组注册表同批，避免列不存在时 API 先行）、测试 |
| M3 界面与 e2e | 两页面 + IdpSettings 扩展 + 菜单、前端单测、seed/e2e（含继承项目标注提交）、运维文档（MEMORY.md/Keycloak 指南补章节） |

## 12. 留给实施者的事项

- `explain_user_access` 的 per-project 来源分解数据形状（前端好读即可）；
- 审计 `rule` 字符串的具体格式（保证人类可读 + 含稳定 ID）；
- OrgUnitsPage 树交互细节（先缩进列表，不做拖拽）；
- claim 行 role 变 nullable 后，`IdpClaimsAPI.post` 的参数校验顺序。
