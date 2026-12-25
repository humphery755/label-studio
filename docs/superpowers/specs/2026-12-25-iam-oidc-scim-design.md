# IAM 子项目 2/3：OIDC 登录与 SCIM 供给 — 设计文档

**日期**：2026-12-25
**状态**：待 builder check
**前置**：IAM 内部强制层已合入 develop（`e47697893`）；Spec §10 接缝（2026-12-24-iam-enforcement-design.md）
**用户决策（2026-12-25）**：两个都做（先 OIDC 后 SCIM）；库选型 mozilla-django-oidc；每组织一个 IdP 配置（DB 模型）；claim→role 简表映射。

## 1. 意图与动因

企业部署里，用户身份由企业 IdP（Keycloak / Entra AD / Okta 等）统一管理。Label Studio 定制分支要接入这一现实：

- **OIDC（子项目 2）**：用户用企业 IdP 登录，首次登录 JIT 建号并入组织（role_source=oidc、已批准），消除「管理员手工开号」
- **SCIM（子项目 3）**：IdP 侧的人员进出（入职/离职/换组）自动同步为成员资格变更（创建/禁用/角色变更），消除「管理员手工维护成员列表」；离职即自动失去访问

两者共同把「身份 → 组织成员资格」从手工流程变为协议驱动的声明式流程。

## 2. 目标 / 非目标 / 反目标

**目标**
- OIDC Authorization Code + PKCE 登录；**discovery 自实现**（mozilla-django-oidc 无 discovery 能力，端点由我们抓取 `.well-known/openid-configuration` 解析并缓存）
- 每组织独立 IdP 配置（多租户隔离：不同租户可对接不同 IdP）
- JIT 建号：claim→role 映射表决定角色，无映射走组织默认角色；`set_membership` 落地 + **显式设置 `user.active_organization`**（否则下一请求撞 `no_organization` 准入页）
- SCIM 2.0（RFC 7643/7644），Bearer token 鉴权；**含 `GET /Users?filter=userName eq|externalId eq` 精确匹配子集**（Okta/Entra 供给的第一步，缺失则互操作直接失败）
- SCIM Group → ProjectMember 映射表（子项目 3 核心）
- 全程 SQLite/PG 双兼容；`IAM_ENFORCEMENT` 总闸管辖准入/规则层（provisioning 本身不经过总闸——`set_membership` 是模型层 chokepoint）

**非目标**
- SAML 2.0（仅当对接方不支持 OIDC 时再评估，Spec §10.1）
- 机器对机器访问（OAuth Client Credentials / RFC 9068，后续）
- IdP 侧配置界面以外的 IdP 管理功能（组结构浏览等）
- 跨租户身份联邦（一个 IdP 供给多个组织）

**反目标（做了即失败）**
- 绕过 `set_membership` chokepoint 直接写成员行（破坏审批语义与最后管理员保护）
- OIDC/SCIM 建号绕过准入门造成无组织用户堆积（必须同步建成员资格）
- 与上游 HumanSignal 版本的 diff 扩散到无关注入点（沿用 `# [iam] 定制点` 标注 + 新增为主）

## 3. 约束

- **社区定制版策略**：尽量新增文件（`label_studio/iam/` 与 `web/apps/labelstudio/src/iam/` 内），原文件只加最小接线点
- **模型导入纪律**：`iam` 模块顶层禁止 import 模型（settings 钩子反向加载），一律函数体内 import
- **迁移**：常规操作双库兼容；大表长 DDL 无预期（新表皆小表）
- **上游升级**：本仓库 CSRF 由 `core/middleware.py::DisableCSRF` 全局豁免（仅 `@enforce_csrf_checks` 视图开启校验），OIDC 回调**无需 CSRF 豁免**；需对齐的是 `NOINDEX_URL_PATTERNS`（`core/middleware.py:156` 起 `/saml/...` 同款 robots noindex 语义）
- 测试环境陷阱（既有记忆）：pytest 必须 `DJANGO_DB=sqlite` + 清代理变量；本地 ruff 走 `uvx ruff@0.14.9`
- mozilla-django-oidc 的配置项是**全局 settings**（`OIDC_*`），per-org 配置需在请求期覆盖（见 §5.2）

## 4. 方案选型（用户已确认）

| 决策 | 选定 | 备选与否决理由 |
|---|---|---|
| OIDC 库 | **mozilla-django-oidc** | django-oauth-toolkit+手写：discovery/PKCE/state 全手写，安全风险高；authlib：Django session 集成弱 |
| IdP 配置形态 | **每组织一个 DB 模型** | 全局单 IdP：租户不隔离，与多租户目标冲突；邮箱域路由：复杂度过高，首版不做 |
| 角色映射 | **claim→role 简表** | IdP 侧全权：信任边界模糊；纯邀请：违背 JIT 目标 |
| 实施顺序 | **先 OIDC 后 SCIM** | OIDC 是登录主路径，价值立现；SCIM 依赖 OIDC 的 IdP 配置模型 |

## 5. 详细设计

### 5.1 数据模型（`label_studio/iam/models.py`，新文件）

```python
class IamIdentityProvider(models.Model):
    """组织级 IdP 配置（OIDC RP + SCIM server 共用）。"""
    organization = models.OneToOneField('organizations.Organization', on_delete=models.CASCADE, related_name='iam_idp')
    discovery_url = models.URLField()
    client_id = models.CharField(max_length=255)
    client_secret = models.CharField(max_length=1024, blank=True)  # PKCE public client 可为空
    scopes = models.CharField(max_length=255, default='openid profile email')
    use_pkce = models.BooleanField(default=True)
    default_role = models.CharField(max_length=16, choices=Role.choices, default=Role.ANNOTATOR)
    jit_enabled = models.BooleanField(default=True)        # False 时未映射用户登录被拒（记录日志）
    scim_token = models.CharField(max_length=128, blank=True)   # SCIM Bearer；空则 SCIM 关闭
    created_at / updated_at
```

```python
class IamClaimRoleMapping(models.Model):
    """claim 值 → 内部角色 映射表（一对多：一个 IdP 多条规则）。"""
    idp = models.ForeignKey(IamIdentityProvider, on_delete=models.CASCADE, related_name='claim_mappings')
    claim_name = models.CharField(max_length=64)    # 如 'groups'
    claim_value = models.CharField(max_length=255)   # 如 'ls-admins'
    role = models.CharField(max_length=16, choices=Role.choices)
    class Meta: unique_together = ('idp', 'claim_name', 'claim_value')
```

```python
class IamScimGroupMapping(models.Model):   # 子项目 3
    """SCIM Group → 本组织项目成员 映射。"""
    idp = models.ForeignKey(IamIdentityProvider, on_delete=models.CASCADE, related_name='group_mappings')
    scim_group_display = models.CharField(max_length=255)   # SCIM Group displayName
    project = models.ForeignKey('projects.Project', on_delete=models.CASCADE, related_name='scim_group_links')
    class Meta: unique_together = ('idp', 'scim_group_display')
```

密钥存储：首版**明文存储 + Django admin 只写不读**（`scim_token` 由部署方定期轮换，`client_secret` 建议配 PKCE public client 规避）。`EncryptedCharField` 需要 `django-cryptography` 新依赖与密钥管理，SQLite 单机部署下复杂度大于收益——标注 TODO，密钥治理归后续安全增强。

迁移：`iam/migrations/0001_initial.py`（iam app 首个自有迁移；现有规则注册不走模型）。

### 5.2 OIDC 登录流（子项目 2）

**URL（`iam/urls.py` 追加）**：
- `oidc/<int:org_pk>/login/` — 发起（重定向 IdP）
- `oidc/<int:org_pk>/callback/` — 回调（state/nonce 校验、code 换 token、建号/登录）

**请求期配置覆盖**：mozilla-django-oidc 的 per-org 耦合比「改视图取值」更深——backend 的 `__init__`（auth.py:47-54）与 `verify_token/get_token/get_userinfo/authenticate` 也全部读全局 settings，且 token 交换的 `redirect_uri` 由 `reverse(OIDC_AUTHENTICATION_CALLBACK_URL)` 构造（不含 org_pk，与授权请求不一致会被严格校验的 IdP 以 invalid_grant 拒绝）。做法（builder check 后定稿）：
- **不把 OIDC backend 注册进全局 `AUTHENTICATION_BACKENDS`**（避免 `authenticate()` 每次新建无 org 上下文的实例、SessionRefresh 副作用面）；回调视图按 org_pk 加载 `IamIdentityProvider` 后**直接构造 backend 实例、实例属性注入端点**（client_id/secret/scopes/4 端点/redirect_uri 全部实例化传入），`login(request, user, backend='django.contrib.auth.backends.ModelBackend')`
- redirect_uri 授权/回调两侧统一为 `/oidc/<org_pk>/callback/`（token 交换 payload 显式携带同值）
- **state/nonce/PKCE 复用库的 `session['oidc_states']` 字典**（utils.py `add_state_and_verifier_and_nonce_to_session`）：`state = f'{org_pk}:{库随机串}'` 作键，天然获得 replay 防护与多 state 并发；不自造前缀键
- **discovery 自实现**（`iam/oidc_discovery.py`）：`GET <discovery_url>` → 解析 authorization/token/userinfo/jwks 四端点 → 进程级缓存（TTL 1h，失败不缓存）；登录时使用
- `next` 安全校验复用库的 `get_next_url`（`url_has_allowed_host_and_scheme` + allowed hosts）

**state 编码 org_pk**：`state = f'{org_pk}:{库生成随机串}'` 作为键存入库的 `session['oidc_states']` 字典（见上「请求期配置覆盖」）——回调先解 org_pk 再加载对应 IdP 配置。

**JIT 建号（`iam/oidc_provisioning.py`）**：
```
userinfo 到手（email 必须——无 email 直接拒绝渲染 oidc_denied.html，防止撞 email 唯一约束；
sub 作为 IdP 侧稳定标识，存 session 备用）：
1. User.objects.filter(email=...) 命中 → 复用既有用户
2. 未命中且 jit_enabled → create_user(email)；set_unusable_password()
3. 查 claim 映射表：命中 admin 规则 → role=ADMIN；否则 default_role
4. set_membership(user, org, role, source=RoleSource.OIDC, approved=True)  ← 统一 chokepoint
   （set_membership 不设 active_organization，必须显式补：）
   user.active_organization = org; user.save(update_fields=['active_organization'])
   ← 否则登录后下一请求被 ApprovalRequiredMiddleware 判 no_organization 拦死
   （用户已有活动组织时不覆盖——多组织用户保持其当前选择）
5. django.contrib.auth.login(user, backend='django.contrib.auth.backends.ModelBackend') + 重定向 next
未命中且 jit_enabled=False → 渲染 oidc_denied.html（复用 pending_approval.html 风格）
```

**准入中间件豁免**（`iam/middleware.py` `_EXEMPT_PREFIXES` 追加 `/oidc/`）：未登录用户本来就被放行（anonymous），但回调成功后的 login 落在请求末尾，同请求内不会再撞闸；显式豁免防未来中间件语义漂移。

**robots noindex**（`core/middleware.py` 的 `NOINDEX_URL_PATTERNS` 追加一行，`# [iam] 定制点`，对齐 `/saml/` 模式）：
```
r'^/oidc/[^/]+/(login|callback)/?$',
```
（本仓库 CSRF 由 `DisableCSRF` 全局豁免、回调视图无 `@enforce_csrf_checks`，**无需任何 CSRF 豁免**。）

**登录页入口**（`users/views.py::user_login` + `user_login.html`，各 2-3 行 `[iam] 定制点`）：请求时查询「已配置 IdP 的组织」，渲染「使用企业账号登录」链接（指向 `/oidc/<org_pk>/login/`）。单组织（绝大多数部署）直接渲染链接；多组织多 IdP 渲染选择列表（数据量小，模板内联循环）。

**settings 接线**（`core/settings/base.py`，`# [iam] 定制点`）：
```python
INSTALLED_APPS += ['mozilla_django_oidc']   # 仅用其工具函数与常量
OIDC_RP_SIGN_ALGO = 'RS256'
```
（库的其余 `OIDC_*` 全部请求期构造，全局不设值。）

**登出**：首版不做 RP-initiated logout（IdP 差异大、超集）；本平台登出走 `/logout`（清 session），标 TODO。

### 5.3 SCIM 供给（子项目 3）

**端点（`iam/scim_views.py`，RFC 7644 子集）**：
- `POST   /scim/v2/Users` — 创建（Bearer token 定位 org；JIT 同 OIDC 第 1-4 步，source=SCIM；**email 已存在的重复 POST 返回 200 + 既有资源**，幂等）
- `GET    /scim/v2/Users?filter=userName eq "<email>"` **或** `filter=externalId eq "<externalId>"` — **精确匹配子集**（Okta/Entra 供给第一步的刚性需求；不支持其它 filter 语法）。空结果返回 `{"totalResults": 0, "startIndex": 1, "Resources": []}`
- `GET    /scim/v2/Users/<id>` — 按服务器 id 精确查
- `PATCH  /scim/v2/Users/<id>` — 仅支持整体 replace `active`（true/false）
- `DELETE /scim/v2/Users/<id>` — 等价 active=false；**对已软删资源返回 204**（幂等重试）
- `POST/PATCH /scim/v2/Groups` — 组映射：成员增删 → ProjectMember.enabled 开关
- `GET /scim/v2/Groups/<displayName>` — 查组当前映射状态（调试用）

**id 与 externalId 的语义区分（RFC 7643）**：响应里 `id` 是**本平台自有标识**（User.pk 字符串）；`externalId` 是**IdP 侧标识**（POST 时 IdP 传什么就存什么/回什么，不落库——首次供给后 IdP 以 `id` 寻址）。URL 路径参数一律用本平台 `id`。IdP 发来的 `userName`（邮箱）匹配既有用户。

**鉴权**：`Authorization: Bearer <scim_token>`，token → `IamIdentityProvider` 单射（每请求一次查询）；空 `scim_token` 视为 SCIM 关闭（404）。错误响应符合 RFC 7644：`{"schemas": ["urn:ietf:params:scim:schemas:error:2.0"], "status": "401", "detail": ...}`。**scim_token 生成避免 dot 分段结构**（`secrets.token_urlsafe(48)` 的输出即可）——防被 `JWTAuthenticationMiddleware` 误判为 JWT 走错鉴权路径。

**语义决策**：
- `active=false`/DELETE → **软删成员行**（`deleted_at=now`），**不删 User**（账号与历史标注必须保留）——与 IAM 主线「复用成员行 + 软删」语义一致；再 POST 同一用户复活成员行（「离职再入职」）
- 软删/降级前过 `assert_not_last_admin`（保护同样适用于 SCIM；被拦返回 SCIM 400 + detail）
- SCIM 创建用户 → `set_membership(source=SCIM)`；用户不存在时 JIT 建号（unusable password）+ **同 OIDC：显式设 `user.active_organization`**
- **不实现** `/Me`、Bulk、filter 除上述两种 eq 外的语法、SCIM 组完整 CRUD（组只做「成员变更 → 项目成员开关」）；子集范围在 API 文档标注

**Group → ProjectMember**：
```
POST /scim/v2/Groups {displayName, members:[{value:<id>}]}
→ IamScimGroupMapping(displayName) → project
→ members 逐个：校验组织活动成员 → ProjectMember.enabled=True（不存在则建）
PATCH remove members → ProjectMember.enabled=False
未配置映射的 displayName → 忽略（200，幂等）——IdP 侧可能有平台不关心的组
```

### 5.4 前端（最小面）

- **登录页**：SSO 链接（§5.2，模板内联，无新 React 组件）
- **管理 UI**：组织 IdP 配置（表单：discovery_url/client_id/secret/scim_token/默认角色/JIT 开关）+ claim 映射表 CRUD + SCIM 组映射表 CRUD。放 `web/apps/labelstudio/src/iam/IdpSettings/`，挂到 Organization → Settings（仅管理员可见，复用 `useIsOrgAdmin` 门控）；API 走 `ApiConfig.js` `[iam]` 端点风格（`iamIdp*`）
- 组件风格：`@humansignal/ui` 语义 token；每屏一个 primary 按钮；新组件同目录 `.module.css` + `.stories.tsx`

**管理入口（§8 开放问题 1 默认）**：React 界面为主 + Django admin 注册作兜底（超管应急通道）。

### 5.5 测试策略

**单元/集成（pytest，`iam/tests/`）**：
- claim 映射判定：命中 admin / 落 default / jit 关闭拒绝 / 多条命中取 pk 序首条
- JIT 建号：复用既有用户 vs 新建；set_membership 落点断言（role_source=oidc/scim、approved_at 非空）
- SCIM：Bearer 鉴权（错 token 401、无 token 404）、Users CRUD、active=false 软删 + 最后管理员保护拦截、Group→ProjectMember 开关、未映射 displayName 幂等
- SCIM error 响应符合 RFC 7644 error schema
- OIDC 回调：state 解析 org_pk、配置加载、（mock 库的 code→token 交换层，不 mock 落地逻辑）
- 迁移双库（sqlite 本地全跑；PG 由 CI pgsql-migrations 覆盖）

**协议符合性**：SCIM 用 pytest 直接断言 RFC 7644 响应形状（仓库测试栈无 conformance suite，标为后续 CI 任务）；OIDC 互操作用 Keycloak 容器本地手测（记入 MEMORY，不进 CI）。

**e2e**：OIDC 全流程需真实 IdP——Keycloak docker 本地手测 + 记录；e2e 套件只加「登录页 SSO 链接可见性」（不依赖 IdP 运行）。

## 6. 接线点清单（对上游的 diff 面）

| 文件 | 改动 | 标注 |
|---|---|---|
| `pyproject.toml` | + `mozilla-django-oidc`（pin 5.0.x；依赖 pyjwt/cryptography/requests，无供应链风险） | — |
| `core/settings/base.py` | INSTALLED_APPS + 2 个 `OIDC_*` 默认 | `[iam] 定制点` |
| `core/middleware.py` | `NOINDEX_URL_PATTERNS` 追加 1 行（robots 语义；无 CSRF 豁免需求） | `[iam] 定制点` |
| `users/views.py` + `user_login.html` | 登录页 SSO 入口（2-3 行 + 模板块） | `[iam] 定制点` |
| `web/.../ApiConfig.js` | `iamIdp*` 端点声明 | `[iam] 定制点` |
| `web/.../Settings` | IdpSettings tab（管理员） | `[iam] 定制点` |

其余全部为 `label_studio/iam/` 与 `web/apps/labelstudio/src/iam/` 新增文件（models/oidc_discovery/oidc_views/oidc_provisioning/scim_views/serializers/管理 UI）。

**注意**：`AUTHENTICATION_BACKENDS` 不动——OIDC backend 不做全局注册（回调视图直接构造实例 + `login(backend=...)`），避免 `user_login` 密码 POST 与 SessionRefresh 的全局副作用面。

## 7. 留给实现者（plan 阶段核对）

1. mozilla-django-oidc 5.0.x 的实例注入面精确清单：backend `__init__`（auth.py:47-54）与 `verify_token/get_token/get_userinfo/authenticate` 中所有 `get_settings` 调用点——plan 阶段逐个映射到「实例属性 override」，凡不能实例化的（模块级常量）记录并绕开
2. SCIM PATCH `path` 子集（首版仅整体 replace `active`；`path` filter 表达式不支持）
3. Keycloak 本地验证的 compose 片段（docs/ 记录）
4. IdP 配置 Django admin 注册（只写不读 secret 的 ModelAdmin 形态）
5. claim 多条命中取 pk 序首条（可预测、可审计）
6. discovery/JWKS 进程级缓存（TTL 1h，失败不缓存）——`iam/oidc_discovery.py` 首版即做（每次登录两次外呼可接受但没必要）
7. scim_token 生成器与轮换命令（`iam_scim_token` management command 生成/重置，输出一次后不再可读）
8. SCIM Users 端点的列表响应形状（`totalResults/schemas/Resources` 按 RFC 7644 §3.4 逐字段对齐）

## 8. 开放问题（已定默认，无需回复除非有异议）

1. **IdP 配置管理入口**：React 界面为主（主线风格）+ Django admin 兜底。
2. **claim 映射匹配**：仅精确匹配（claim 名 + 值字符串），不做子串/正则。

## 9. 里程碑

1. **M1（OIDC 核心）**：模型 + 迁移 + 配置加载 + 登录/回调 + JIT 建号 + 登录页入口 + 测试 → 可独立交付
2. **M2（SCIM）**：SCIM 端点 + 组映射 + 测试 → 依赖 M1 的 IdP 模型
3. **M3（管理 UI + 打磨）**：React 配置界面 + e2e + Keycloak 实测记录

每里程碑独立 spec→plan→实现→合并（M1 先行，M2/M3 可与其并行设计）。

## 10. 评审记录（builder check，2026-12-25）

独立评审对照代码与 mozilla-django-oidc 5.0.2 源码核查。**确认无误**：模型/枚举/chokepoint/软删语义/中间件豁免/前端锚点全部属实；库版本依赖（pyjwt/cryptography/requests）与 CI Python 版本兼容。

**评审发现并已修正**（全部落入正文）：

| # | 问题 | 修正 |
|---|---|---|
| 1 | 「CSRF 豁免沿用 /saml/ 模式」是事实错误——`core/middleware.py:156` 的 /saml/ 清单是 `NOINDEX_URL_PATTERNS`（robots），且本仓库 CSRF 由 `DisableCSRF` 全局豁免 | §3/§5.2/§6 改为 noindex 追加，明确无 CSRF 豁免需求 |
| 2 | 「支持 discovery」与所选库矛盾——mozilla-django-oidc 无任何 discovery 能力 | §2/§5.2 明确 discovery 自实现（`iam/oidc_discovery.py`），§7 补缓存 |
| 3 | JIT 流程漏设 `user.active_organization` → 登录后撞 `no_organization` 准入页 | §5.2 第 4 步显式补设（多组织用户不覆盖既有选择） |
| 4 | SCIM 缺 `GET /Users?filter=` → Okta/Entra 供给第一步即失败；`id` vs `externalId` 语义错位 | §5.3 补 `userName eq`/`externalId eq` 精确匹配子集 + id/externalId 区分 + 幂等返回码 |
| 5 | token 交换 `redirect_uri` 不含 org_pk → 严格校验的 IdP 拒（invalid_grant） | §5.2 明确两侧统一 `/oidc/<org_pk>/callback/` |
| 6 | settings 耦合集中在 auth.py（backend `__init__`/verify_token 等）而非视图层；全局注册 `AUTHENTICATION_BACKENDS` 会产生无 org 上下文的实例 | §5.2 明确「不注册全局 backend，回调视图构造实例注入 + `login(backend=...)`」；§7.1 改为逐调用点映射 |
| 7 | state/session 键形状设想与库实际（`session['oidc_states']` 字典）不符 | §5.2 复用库的 state 字典与 replay 防护 |
| 8 | scim_token 可能被 `JWTAuthenticationMiddleware` 误判 | §5.3 生成避免 dot 分段结构 |
| 9 | `next` 校验不必自造 | §5.2 复用库 `get_next_url` |
