# label-studio 项目记忆

环境与踩坑记录（全局规则要求维护；只记 repo 本身看不出来的事）。

## 环境

- 后端 uv（≥0.13.5）+ Python ≥3.11；前端 bun 1.3.11（packageManager 锁定）。一律 `uv run` / `bun run`，不装全局 pip/npm 依赖。
- 2026-12-16 由 /init 生成 CLAUDE.md。

## 踩坑

- **文档里的 yarn 是过时信息**：部分文档（如 `.cursor/rules/design.mdc` 的 `yarn nx storybook storybook`）仍写 yarn，实际以 Makefile 与 `web/package.json` 的 bun 命令为准（Storybook = `bun run ui:serve`）。
- **本地跑 pytest 必须 `DJANGO_DB=sqlite`**：settings 默认数据库配置指向 Postgres，不带该变量会连接失败。
- 本仓库无 `.codegraph/` 索引，定位代码用 Grep/Glob。
- **docker-compose.local.yml 挂载的 `./mydata` 属主必须是 1001**：容器内 app/nginx 以 uid 1001 运行，目录若归 root（755）则 app 在 `os.makedirs(MEDIA_ROOT)` 处抛 `PermissionError` 并陷入重启循环；表象是"8090/8091 端口冲突"（实为 nginx 容器自身占用）+ app `Restarting`。修复：`sudo chown -R 1001:1001 mydata` 后 `docker restart label-studio-app-1`。首次启动会对空库做全量迁移，需数分钟，期间 nginx 502 属正常。
- **容器未设 `SECRET_KEY`**：每次重启随机生成，已登录会话会失效。持久化方案：写入 `mydata/.env`（容器内 `/label-studio/data/.env` 会被读取）或 compose environment 传入。
- **登录无默认账号**：当前版本 migration 的 `add_users` 已被注释移除（`users/migrations/0001_squashed_*.py:73`），compose 也没设 `DJANGO_USERNAME/DJANGO_PASSWORD`；首次访问 http://localhost:8090 走 Web 注册页自建账号。实际库（外部 Postgres，`.env.local` 的 VECTOR_DB_*，usql 配置别名 `label_studio`，用户表叫 `htx_user` 不叫 `user`）现有两个账号：`yuhui@tydic.com`（id=1，2026-12-16 自注册）与 `humphery@tydic.com`（id=2，主力 API 账号）。忘密码重置：`docker compose -f docker-compose.local.yml exec app label-studio reset_password`（交互式输入邮箱+新密码）。
- **API Token 认证（2026-12-23 打通）**：组织 1 的 `legacy_api_tokens_enabled` 已置 true（`UPDATE jwt_auth_jwtsettings SET legacy_api_tokens_enabled=true WHERE organization_id=1`），DRF Token（`Authorization: Token <40位hex>`）可用；`humphery@tydic.com` 的 Token 经容器内 `python label_studio/manage.py drf_create_token humphery@tydic.com` 生成，值存 cube-studio 仓库 `.env.local` 的 `LABEL_STUDIO_TOKEN`（host 键 `LABEL_STUDIO_HOST=http://127.0.0.1:8090`）。注意：旧 JWT（SECRET_KEY 持久化前签发）会签名失效返回 401；签发长效 JWT 的正路是 `POST /api/token/`（TTL 默认 200 年，需已认证身份）。
- **`.env-usql` 是多行 INI**：提取 DSN 用 `sed -n 's/^DSN=//p' .env-usql`，别用 `grep -A1 '\[别名\]'`（DSN 在别名行后第 3 行，会漏匹配得到空 DSN，报 "not connected"）。
- **建项目报 `Can't find key \`pk\` in data [/projects/:pk]`（2026-12-31）**：表象是前端 Runtime error，根因是 `POST /api/projects` 返回 403（登录账号是 annotator，IAM 规则只放组织管理员建项目）→ 草稿项目未创建 → `projectAtom` 保持空对象 `{}`（truthy，绕过 `!project` 判断）→ 点 Save 时 `updateProject` 拿不到 pk。修复：① `humphery@tydic.com` 提为组织管理员（API token 验证 POST 201）；② `CreateProject.jsx` 改用 `project?.id` 判定草稿就绪（Save 禁用 + create/onSaveName/onDelete 守卫），带单元测试。排查用：`docker logs label-studio-nginx-1 | grep api/projects` 看状态码，`organizations_organizationmember` 表看 role/approved_at。

## IAM（组织与权限定制，2026-12-24 落地）

- **定制目录**：`label_studio/iam/`（后端 Django app）与 `web/apps/labelstudio/src/iam/`（前端）。原文件的接线点清单见 `docs/superpowers/specs/2026-12-24-iam-enforcement-design.md` §6.2，每处标注 `# [iam] 定制点`（前端 `// [iam] 定制点`）。升级上游时逐一核对这些接线点。
- **总闸**：环境变量 `IAM_ENFORCEMENT`（默认 `true`）。置 `false` 时规则/对象级/准入门全部回退上游「登录即全权」行为（部署出错时的逃生通道；注意规则注册在进程启动时判定，切换开关需重启）。
- **运维命令**：`python label_studio/manage.py iam_promote <email> [--org <pk>] [--revoke]`——把成员提为管理员并批准（`--revoke` 反向）。容器内：`docker compose -f docker-compose.local.yml exec -T app python label_studio/manage.py iam_promote <email> ...`（注意：`label-studio iam_promote` 子命令**未**在 `core/argparser.py` 注册，只有 `iam_scim_token` 注册了；直接跑 CLI 会报 invalid choice）。
- **租户（组织）创建 runbook**：`Organization.created_by` 是 OneToOne，第二个租户起不要填它——超级用户在 Django admin 建 Organization（`created_by` 留空）→ `iam_promote <email> --org <pk>` 设首个管理员。组织的兜底保护是「最后一名管理员不可降级/移除」。
- **迁移语义**：`organizations/0009` 把存量未删除成员全部置为 `admin` + 已批准（零行为突变）——上线后按需用管理界面逐个降级。
- **关键行为**：新注册（含邀请链接注册）一律待批准；标注员只看到被分配的项目、只能改自己的标注；管理类 API（建项目/存储/ML/webhook/导出/成员管理）仅组织管理员；跨组织对象按「对象所在组织」判定。
- **部门层级（Org Units，2026-12-28 落地）**：`IamOrgUnit` 物化路径树（`path` 如 `/交付部/一科`，rename/move 事务内前缀重写，禁 SQL Replace）；annotator 可见 = 直接 ProjectMember ∪ 部门子树继承（判定在 `iam/units.py`，接入点仅 `iam/access.py` + `iam/mixins.py` 两处，`or` 必须嵌在活动成员资格子句内——放外层是授权洞）；SCIM 组行是注册表（externalId→pk→displayName 稳定键寻址，displayName 变更自动跟随、撞名 409，POST 新建 201/重推 200）；claim 行可指部门（登录时 join/demote，claim 名缺席不 demote）；`IamUnitMember.source` 三源（scim/oidc/manual，SCIM Remove 只删 scim 行）；审计 `IamAuditEvent` 落全部供给/管理变更，explain API（`/api/iam/organizations/<pk>/access/?user=|?project=`）现算来源分解。设计 `docs/superpowers/specs/2026-12-27-iam-org-units-design.md`。
- **根级 /settings 路由不存在**：Settings 是**项目级**页签（`/projects/<pid>/settings/*`，Django 容器路由 `projects:project-settings`）——管理页面 URL 都以项目 id 开头；e2e 访问管理页须先 `/api/projects/` 拿 pk。

## Docker 构建环境（2026-12-29 踩坑）

- **`docker.xuanyuan.me` mirror 是坏的**：对任何仓库伪造 HEAD `200 + docker-content-digest: sha256:8996e3b1…`（固定值），GET 却返回 403 页（239 字节）→ containerd 提交 manifest 时报 `failed size validation: 28536 != 239`。它必须排在 `/etc/docker/daemon.json` registry-mirrors **最后**（已验证可用：`docker.m.daocloud.io`、`docker.1ms.run`；列表里其余 20+ 个基本已死）。诊断法：`curl -sI https://<mirror>/v2/docker/dockerfile/manifests/1` 看 HEAD 是否伪造 200。
- **构建容器内 git clone github.com 必失败**（135s 超时/early EOF；小 GET 通、clone 数据流被干扰，宿主机同样复现），但**走 mihomo 代理（127.0.0.1:10086）clone 成功**。修复链路（已持久化）：
  - `docker-compose.local.yml` 两个 service 的 build 段注入 `HTTP_PROXY/HTTPS_PROXY=http://172.17.0.1:10086` + `NO_PROXY=…,pypi.org,…,registry.tydic.com`（BuildKit 自动把代理 build args 转为 RUN 环境变量，git/uv 生效）
  - 容器访问宿主代理：`/etc/sysctl.d/99-docker-proxy-localnet.conf`（`net.ipv4.conf.all.route_localnet=1`，否则 DNAT 到 127.0.0.1 被内核静默丢包）+ `docker-proxy-nat.service`（PREROUTING DNAT `172.16.0.0/12:10086→127.0.0.1:10086` + INPUT SNAT 源伪装 127.0.0.1——绕开 mihomo `allow-lan: false` 的源地址过滤，容器连 172.17.0.1:10086 即可用代理）
- **Dockerfile 本地定制（已提交）**：frontend-builder 基础镜像前缀参数化为 `${IMAGE_REGISTRY}`（ARG 无默认值），compose 的 image/NO_PROXY/build args 走 `${IMAGE_REGISTRY:?...}`（缺失即报错），run.sh 校验 `.env.local` 的 `IMAGE_REGISTRY`（当前值 `registry.tydic.com`，仅存在于 .env.local，代码/配置中禁止出现该域名）。内部仓库直连（insecure-registry），不经 docker.io mirror。
- **docker daemon 是 containerd 镜像存储 + k3s 节点**：docker 29.4.1 overlayfs containerd snapshotter，镜像在 daemon 内嵌 containerd（不在系统 containerd 的 ns 里，`ctr ns ls` 查不到）；`docker images --digests` 不显示 digest。restart dockerd 会短暂中断容器（unless-stopped 自动恢复）。
- **BuildKit 会缓存坏的 resolve 结果**：mirror 修好后 build 仍报旧错误，需 `docker builder prune -af` 清缓存。
- **本机直连 github 小请求通但 clone 断**：宿主机 `git clone` 也失败（曾误读管道退出码误判成功，验证要用 `ls .git` 而非 `$?`）；`git -c http.proxy=http://127.0.0.1:10086 clone` 可通。容器内测代理用 git，别用 busybox wget（其 https-over-proxy CONNECT 实现残缺，会误报 502）。
