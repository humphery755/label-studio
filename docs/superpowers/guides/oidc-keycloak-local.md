# OIDC 本地验证（Keycloak）

按 Spec §5.5，OIDC 互操作用真实 IdP 本地手测（不进 CI）。推荐 Keycloak。

## 起容器

```bash
docker run -d --name ls-keycloak -p 8180:8080 \
  -e KEYCLOAK_ADMIN=admin -e KEYCLOAK_ADMIN_PASSWORD=admin \
  quay.io/keycloak/keycloak:26.0 start-dev
```

管理台 <http://localhost:8180>（admin/admin）。

## 配置 realm 与 client

1. 建 realm `ls-e2e`
2. 建 client：`ls-e2e-client`，**Client authentication: off**（public client），
   **Valid redirect URIs**: `http://localhost:8080/oidc/<org_pk>/callback/`
3. Client scopes → `ls-e2e-client-dedicated` → Add mapper → **User Property**：
   - `email` → `email` claim（必配——无 email claim 的用户会被 denied 页拒绝）
   - 可选：group mapper（`groups` claim）供角色映射测试

## 配置本平台

1. Django admin（/admin/iam/iamidentityprovider/）或组织 Settings → SSO：
   - discovery_url: `http://localhost:8180/realms/ls-e2e/.well-known/openid-configuration`
   - client_id: `ls-e2e-client`，client_secret 留空（public + PKCE）
2. 在 Keycloak 建测试用户（email 必填）

## 走登录链路

登录页应出现「使用企业账号登录（<组织名>）」→ 点击 → Keycloak 登录 →
回跳 `/projects/`；JIT 建号可在 admin 的成员列表核对（role_source=oidc、已批准）。

## SCIM 供给验证

1. `uv run python label_studio/manage.py iam_scim_token <管理员邮箱>` 取 token
2. Keycloak client 开 Client authentication（confidential），SCIM 相关：
   - Provisioning → SCIM：base URL `http://localhost:8080/scim/v2/`，Bearer token 填上面生成的
3. 在 Keycloak 加/停用用户 → 本平台成员列表应自动出现/软删

（Keycloak 的 SCIM client 功能随版本变化；也可用 curl 直接打 `/scim/v2/Users` 验证端点契约。）

## 部门映射（Org Units）验证

部门树本身与 IdP 无关：先在项目 Settings → 组织结构页建好部门（如 交付部/一科/二科）并挂载项目。

- **SCIM 组→部门**：项目 Settings → SSO 的「SCIM 组映射」添加组名 → 目标选「部门」。IdP 推送组成员后，组织结构页对应部门的成员出现（来源=scim）；IdP 侧把组改名再推（displayName 变化）→ 本平台注册行显示名自动跟随，成员关系不断裂。
- **OIDC claim→部门**：SSO 页「角色映射」添加 claim 行时「部门」选框选部门（如 groups=dept-a → 交付部）。用户登录后自动加入该部门；IdP 挪组（claim 值变化）→ 登录后旧部门行移除、新部门行加入。注意：claim 值改名（如 Keycloak 路径改名）会失配——无稳定 ID 可寻址，属已知局限。
- **逐级审计**：项目 Settings → 访问审计页可看全部供给/管理事件（user/source 过滤）；「访问分解」输入用户 id → 逐项目列出 直接成员 / 本部门 / 继承自（父部门路径）三种来源。
