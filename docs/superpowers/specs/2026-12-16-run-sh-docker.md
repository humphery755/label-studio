# run.sh Docker 编排 + `.env.local` 数据库 — 设计（Spec）

日期：2026-12-16
状态：已批准（对话中确认）

## 意图

为 label-studio 仓库提供一个 `run.sh`，用 `docker compose` 完成 `build` / `up` / `down` 三个子命令，数据库改用 `.env.local` 提供的外部 **PostgreSQL（vector）** 配置（`VECTOR_DB_*` 那一组），而非官方 `docker-compose.yml` 里的本地 Postgres 容器。

## 目标 / 非目标

**目标**
- `./run.sh build` / `./run.sh up` / `./run.sh down` 三个子命令可用
- 数据库连接全部来自 `.env.local` 的 `VECTOR_DB_*`，不做本地 MySQL/本地 Postgres 兜底
- `.env.local` 加入 `.gitignore`（防止其中明文密码入库）

**非目标**
- 不补任何数据库驱动（Postgres 驱动 `psycopg[binary]` 已在 `pyproject.toml` 依赖，无需动作）
- 不改官方 `docker-compose.yml`
- 不做 `migrate` 自动化

## 约束

- env 变量名严格对应 `.env.local` → settings：
  - 读取：`VECTOR_DB_HOST` `VECTOR_DB_PORT` `VECTOR_DB_NAME` `VECTOR_DB_USER` `VECTOR_DB_PASSWORD`
  - 导出：`POSTGRE_HOST` `POSTGRE_PORT` `POSTGRE_NAME` `POSTGRE_USER` `POSTGRE_PASSWORD`
  - `DJANGO_DB=postgresql`（settings 里 postgres 即默认 `'default'`，显式设更清晰）
- Label Studio settings（`core/settings/base.py`）期望这些 `POSTGRE_*` 变量
- 关键变量缺失 → `echo` 报错并以非 0 退出（配置缺失即 crash，不静默降级）
- 隐藏本地 `db` 容器：`docker-compose.local.yml` 给 `db` 加 `profiles: ["no-local-db"]`，并覆写 `app.depends_on` 去掉 `db`（否则 compose 因 db 未启动而阻塞）

## 文件清单

| 文件 | 落点 | 责任 |
|---|---|---|
| `run.sh` | 仓库根 | 解析 `.env.local` 的 `VECTOR_DB_*`→导出 `POSTGRE_*`，校验，调用 compose build/up/down |
| `docker-compose.local.yml` | 仓库根 | 覆写 `app` 的 `DJANGO_DB`+`POSTGRE_*`，隐藏 `db` 服务、去掉 `app.depends_on: db` |
| `.gitignore` | 修改，追加 `.env.local` | 防明文密码入库 |

## 运行方式

`./run.sh <build|up|down>`，内部执行：
```
docker compose -f docker-compose.yml -f docker-compose.local.yml <subcommand>
```
（`up` 用 `up -d`；`down` 为 `down`）

## 部署提示（已告知用户，非本特性范围）

`VECTOR_DB_NAME` 当前为 `label-studio`（用户已从 `entity_verification` 改为此），LS 在此库 `migrate` 会新建 LS 自身业务表。这是用户选定的部署决定；如需换库名改 `.env.local` 的 `VECTOR_DB_NAME` 即可。