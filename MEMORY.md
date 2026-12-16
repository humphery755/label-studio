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
- **登录无默认账号**：当前版本 migration 的 `add_users` 已被注释移除（`users/migrations/0001_squashed_*.py:73`），compose 也没设 `DJANGO_USERNAME/DJANGO_PASSWORD`；首次访问 http://localhost:8090 走 Web 注册页自建账号。实际库（外部 Postgres，`.env.local` 的 VECTOR_DB_*，usql 配置别名 `label_studio`，用户表叫 `htx_user` 不叫 `user`）中唯一账号为 `yuhui@tydic.com`（2026-12-16 自注册）。忘密码重置：`docker compose -f docker-compose.local.yml exec app label-studio reset_password`（交互式输入邮箱+新密码）。
- **`.env-usql` 是多行 INI**：提取 DSN 用 `sed -n 's/^DSN=//p' .env-usql`，别用 `grep -A1 '\[别名\]'`（DSN 在别名行后第 3 行，会漏匹配得到空 DSN，报 "not connected"）。
