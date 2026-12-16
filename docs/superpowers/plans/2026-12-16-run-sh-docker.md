# run.sh 编排 + `.env.local` Postgres 数据库 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 提供 `run.sh`（build/up/down），让 Label Studio 在 Docker 里的数据库改用 `.env.local` 提供的 `VECTOR_DB_*`（外部 PostgreSQL），并把 `.env.local` 加入 `.gitignore`。

**Architecture:** 新增 `docker-compose.local.yml` 覆写 `app` 的 `DJANGO_DB=postgresql` + `POSTGRE_*` 变量、隐藏本地 `db` 服务；`run.sh` 用 `source .env.local` 把 `VECTOR_DB_*` 映射为 `POSTGRE_*` 导出后调用 `docker compose -f docker-compose.yml -f docker-compose.local.yml`。

**Tech Stack:** Bash、Docker Compose v2。

**Spec:** `docs/superpowers/specs/2026-12-16-run-sh-docker.md`

## Global Constraints

- env 映射（大小写与原样）：读取 `VECTOR_DB_HOST`→`POSTGRE_HOST`、`VECTOR_DB_PORT`→`POSTGRE_PORT`、`VECTOR_DB_NAME`→`POSTGRE_NAME`、`VECTOR_DB_USER`→`POSTGRE_USER`、`VECTOR_DB_PASSWORD`→`POSTGRE_PASSWORD`；`DJANGO_DB=postgresql`
- 任何 `VECTOR_DB_*` 缺失即 `echo` 报错、退出非 0；禁止静默带默认
- 官方 `docker-compose.yml` 不得修改；新增文件不得带 `version:` 键（compose v2 已弃用）
- `db` 服务加 `profiles: ["no-local-db"]` 且 `app.depends_on` 必须去掉 `db`
- 遵循工程铁律：不 catch-and-swallow、不吞异常、改用 .env.local 的配置时禁止 fallback 兜底

## Review Focus

1. **`.env.local` 缺失或关键变量缺失** → run.sh 立即报错退出非 0，绝不静默用默认值或空值继续。（Task 2 校验）
2. **env 变量名错配/漏映射**（多/少一个 `VECTOR_DB_*`→`POSTGRE_*`，或拼错）→ 由 Task 1 的 `docker compose config` 输出 grep 验证每个 `POSTGRE_*` 都注入且值来自 `.env.local`。（Task 1 校验）
3. **本地 `db` 容器未被排除** → `app.depends_on: db` 残留会让 compose 因 db 未启动而阻塞，或 `db` 被误拉起。Task 1 config 验证 `db` 带 `no-local-db` profile，`app.depends_on` 无 `db`。（Task 1 校验）
4. **非法子命令** 或未传参 → run.sh 打印 usage、退出非 0。（Task 2 校验）
5. **`.env.local` 值含特殊字符**（密码含 `@`、`&`、`:` 等）→ 用 `source`（而非手工 grep）加载以规避转义/拆分破坏。（Task 2 注释说明）

---

### Task 1: `docker-compose.local.yml`（override）

**Files:**
- Create: `docker-compose.local.yml`

**Interfaces:**
- Consumes: 官方 `docker-compose.yml` 的 `app`、`nginx`、`db` 服务；`.env.local` 的 `VECTOR_DB_*`（经 run.sh 导出为 `POSTGRE_*`）
- Produces: compose override，后续 Task 2 的 `run.sh` 以 `-f docker-compose.yml -f docker-compose.local.yml` 调用

- [ ] **Step 1: 创建 `docker-compose.local.yml`**

```yaml
services:
  app:
    environment:
      - DJANGO_DB=postgresql
      - POSTGRE_HOST=${POSTGRE_HOST}
      - POSTGRE_PORT=${POSTGRE_PORT}
      - POSTGRE_NAME=${POSTGRE_NAME}
      - POSTGRE_USER=${POSTGRE_USER}
      - POSTGRE_PASSWORD=${POSTGRE_PASSWORD}
    depends_on: []

  db:
    profiles: [ "no-local-db" ]
```

要点：`depends_on: []` 覆写掉官方 `app.depends_on: [db]`；`db` 加 profile 使其在默认 `up` 时不启动。`POSTGRE_*` 由后续 run.sh 通过环境变量注入（compose 自动读取当前 shell 已导出的同名变量）。

- [ ] **Step 2: 验证合并结果（模拟变量导出）**

```bash
export POSTGRE_HOST=192.168.172.44 POSTGRE_PORT=15432 POSTGRE_NAME=entity_verification POSTGRE_USER=postgres POSTGRE_PASSWORD=dummy
docker compose -f docker-compose.yml -f docker-compose.local.yml config
```
Expected: `app` 的环境块含 `POSTGRE_HOST=192.168.172.44` 等 5 项、`DJANGO_DB=postgresql`；`db` 服务仍在（带 profile），但共享同一镜像栈中 `up` 不启动它。检查输出无 `version:` 、`app.depends_on` 不含 `db`。
另验证 `POSTGRE_PORT` 是字符串 `15432`（非 `5432` 等官方默认，确认覆盖生效）。

- [ ] **Step 3: 提交**

```bash
git add docker-compose.local.yml
git commit -m "feat: add docker-compose.local.yml override for external postgres db"
```

---

### Task 2: `run.sh`

**Files:**
- Create: `run.sh`

**Interfaces:**
- Consumes: Task 1 的 `docker-compose.local.yml`；`.env.local` 的 `VECTOR_DB_*`
- Produces: 可执行 `./run.sh build|up|down`；供后续无（最终产物）

- [ ] **Step 1: 创建 `run.sh`**（可执行，`chmod +x`）

脚本体（`set -euo pipefail`）：

```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

COMPOSE_FILES="-f docker-compose.yml -f docker-compose.local.yml"

usage() { echo "Usage: $0 <build|up|down>"; exit 1; }
[ $# -eq 1 ] || usage

# 加载 .env.local（source 原样解析，规避密码等特殊字符）
[ -f .env.local ] || { echo "ERR: .env.local missing"; exit 1; }
set -a; . ./.env.local; set +a

# 映射并校验 VECTOR_DB_* -> POSTGRE_*（缺失即报错退出）
for src in VECTOR_DB_HOST VECTOR_DB_PORT VECTOR_DB_NAME VECTOR_DB_USER VECTOR_DB_PASSWORD; do
  [ -n "${!src:-}" ] || { echo "ERR: $src is not set in .env.local"; exit 1; }
done
POSTGRE_HOST="$VECTOR_DB_HOST"
POSTGRE_PORT="$VECTOR_DB_PORT"
POSTGRE_NAME="$VECTOR_DB_NAME"
POSTGRE_USER="$VECTOR_DB_USER"
POSTGRE_PASSWORD="$VECTOR_DB_PASSWORD"
export POSTGRE_HOST POSTGRE_PORT POSTGRE_NAME POSTGRE_USER POSTGRE_PASSWORD

case "$1" in
  build) docker compose $COMPOSE_FILES build ;;
  up)    docker compose $COMPOSE_FILES up -d ;;
  down)  docker compose $COMPOSE_FILES down ;;
  *)     usage ;;
esac
```

要点：`[[ -n ${!src:-} ]]` 用间接展开校验每个 `VECTOR_DB_*`；用 `set -a/.` 的 source 规避值内特殊字符；`docker compose` 自动拾取导出的 `POSTGRE_*` 环境变量，无需显式 `-e`/`env_file`。

- [ ] **Step 2: 验证语法与行为**

```bash
bash -n run.sh && echo "syntax OK"                 # 语法
./run.sh --bad-subcommand; echo "exit=$?"          # 非法子命令 -> usage + exit 1
```
Expected: 语法 OK；非法子命令打印 usage 且 `exit=1`。
（真正的 `up` 依赖 Docker 守护进程与外部 DB 可达，本任务只验证脚本控制流与校验；端到端留给用户在部署环境自验。）

- [ ] **Step 3: 提交**

```bash
git add run.sh
git commit -m "feat: add run.sh wrapper for docker compose with external postgres db"
```

---

### Task 3: `.env.local` 加入 `.gitignore`

**Files:**
- Modify: `.gitignore`

**Interfaces:**
- Consumes: 无
- Produces: `.env.local` 被 git 忽略（最终交付的防泄露项）

- [ ] **Step 1: 追加 `.env.local` 到 `.gitignore`**

在 `.gitignore` 尾部加一行：
```
.env.local
```
（注意：不能改成 `.env*` —— 官方 `docker-compose.override.example.yml` 依赖 `.env` 文件的机制不受影响；只忽略 `.env.local` 这个具体文件，避免误伤 `.env.example` 等）

- [ ] **Step 2: 验证被忽略**

```bash
git check-ignore .env.local && echo "ignored OK"
```
Expected: `git check-ignore` 输出 `.env.local`（即已忽略）。

- [ ] **Step 3: 提交**

```bash
git add .gitignore
git commit -m "chore: gitignore .env.local to avoid committing secrets"
```

---

## Self-Review 结论

- **Spec 覆盖**：三个文件（run.sh / compose override / .gitignore）各自一个 Task；映射、校验、隐藏 db、忽略 .env.local 全在计划中——无缺口。
- **步骤粒度**：每步一个可检查动作（写文件 / 特定命令 + 期望输出 / 提交）。
- **类型一致**：`POSTGRE_*` 五变量在 Task 1（compose 占位）与 Task 2（导出）拼写逐字一致；`VECTOR_DB_*` 六变量是全大写、与 `.env.local` 原文一致。
- **Review Focus**：5 条均落在对应 Task 的校验步骤（Task1 #2 覆盖#2#3，Task2 #2 覆盖#1#4，Task2 注释覆盖#5）。
- **比例**：脚本约 40 行，本计划以签名/校验命令驱动，无整段转发，比例健康。