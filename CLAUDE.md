# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目概览

Label Studio（HumanSignal 开源数据标注平台）：Django 后端 + React 前端 monorepo。

本仓库是 **Label Studio Community Edition 的定制分支**，增加了企业级功能。定制开发遵循下方「代码规约」的社区定制版策略（尽量少改原文件，能新增则新增为主，方便后续社区版升级同步）。

- **后端**：`label_studio/`（Python ≥3.11，CI 跑 3.11–3.14），依赖管理用 **uv**（`uv.lock`，uv ≥0.13.5）
- **前端**：`web/`（bun + Vite 的类 NX monorepo，React 18 + TypeScript + Tailwind + Biome）
- 生产构建时前端产物（`web/dist`）打进 pip 包由 Django 托管；开发时通过 Vite HMR 与 Django 联调
- `docs/` 是 Hexo 文档站源码（labelstud.io），与代码任务基本无关

## 常用命令

### 环境准备

```bash
uv sync --group test                          # 安装后端依赖（含测试组；复现 CI 用 --frozen）
uv run python label_studio/core/version.py    # 生成版本文件（首次检出后执行；CI 跑测试前也执行）
make frontend-install                         # cd web && bun install --frozen-lockfile
```

### 后端开发（SQLite）

```bash
make run-dev            # Django dev server :8080（DJANGO_DB=sqlite DEBUG=true）
make migrate-dev        # migrate
make makemigrations-dev # makemigrations
make shell-dev          # shell_plus
```

### 前端开发

```bash
# 根目录 .env 设 FRONTEND_HMR=true（默认 HMR server :8010、Django :8080，详见 web/README.md）
make frontend-dev               # cd web && bun run dev（HMR）
make frontend-watch             # 持续构建
make frontend-storybook-serve   # Storybook :4400
make frontend-build             # 生产构建
```

### 测试

```bash
# 后端（pytest + pytest-django；本地务必带 DJANGO_DB=sqlite，默认走 Postgres）
make test                                                  # 排除 integration_tests 标记
DJANGO_DB=sqlite uv run pytest label_studio -n auto        # 全量并行（CI 跑法）
DJANGO_DB=sqlite uv run pytest label_studio/tests/test_export.py -v                          # 单文件
DJANGO_DB=sqlite uv run pytest label_studio/tests/test_export.py::TestClassName::test_name -v # 单用例
# 后端测试位置：各 app 的 tests/ 目录 + label_studio/tests/（API 测试多为 .tavern.yml）

# 前端（在 web/ 目录）
cd web
bun run test:unit                     # 全部；分库：test:unit:editor / datamanager / ui / app-common / labelstudio
bun test --dom libs/editor/src/xx.test.ts   # 单文件
bun test --dom -t "should do something"     # 按用例名过滤
bun run lsf:integration               # 编辑器 Cypress 集成测试（:watch 为交互模式）
bun run ls:e2e                        # 应用 E2E（需后端在跑）
```

### Lint / 格式化

```bash
make fmt           # 对分支改动文件跑 ruff + biome（自动修复）
make fmt-check     # 仅检查（与 pre-push 钩子同款）
make fmt-all       # 全仓库
cd web && bun run lint   # 仅前端 biome
```

### 其他

```bash
make generate-swagger   # 生成 swagger.json
docker compose up       # 完整栈（Nginx + PostgreSQL）
```

## 架构

### 后端（Django）

- 入口：`label_studio/server.py` 提供 `label-studio` CLI；Django 管理入口在 `label_studio/manage.py`。settings 由 `DJANGO_SETTINGS_MODULE=core.settings.label_studio` 选择，配置全走环境变量（`core/settings/base.py`）
- 主要 app：
  - `projects` — Project 与标注配置（label config）
  - `tasks` — Task / Annotation / Prediction 模型与 API
  - `data_import` / `data_export` — 任务导入导出
  - `data_manager` — Data Manager（任务浏览/标注聚合视图 API）
  - `io_storages` — 云存储连接器（s3 / gcs / azure_blob / redis / localfiles 等，import + export 双向），详见其 README
  - `ml` / `ml_models` / `ml_model_providers` — ML 后端集成
  - `organizations` / `users` / `jwt_auth` / `webhooks` / `session_policy` / `fsm`
- API：DRF + drf-spectacular，每个 app 各自的 `api.py` / `serializers.py` / `urls.py` 挂到 `core/urls.py`
- 异步任务：django-rq + Redis，统一入口 `core.redis.start_job_async_or_sync()`
- **SQLite 与 PostgreSQL 双兼容是硬性要求**；大表长 DDL（建索引等）走异步迁移模式（`atomic=False` + Postgres `CREATE INDEX CONCURRENTLY` + `AsyncMigrationStatus`，见 `core/async_migrations.md` 与 `.cursor/rules/async_migrations.mdc`）
- Feature flags：`from core.feature_flags import flag_set`，flag 定义在 `label_studio/feature_flags.json`；风险较大的改动可能被要求用 flag 门控
- 大 QuerySet 迭代用 `core.utils.iterators.iterate_queryset()` 而非 `.iterator()`（注意：不保序）

### 前端（web/）

- `apps/labelstudio` — 主 SPA，由 Django 托管；`apps/labelstudio-e2e` — 应用级 E2E；`apps/playground` — 组件试验场
- `libs/editor` — LSF 标注编辑器（React + **mobx-state-tree**，历史状态体系，不要用 Jotai 改写）
- `libs/datamanager` — Data Manager 前端
- `libs/ui` — `@humansignal/ui` 设计系统（语义 token + shadcn 封装组件 + Storybook）
- `libs/core` — `@humansignal/core` 工具库（含 lodash 替代封装）
- `libs/app-common` — 跨应用共享组件；`libs/frontend-test` — Cypress 测试 helper
- **依赖方向**：apps → libs 单向；libs 不得 import apps；唯一例外是 app-common 可以引用 apps
- 主应用新代码的全局状态用 **Jotai**（API 请求用 `atomWithQuery`），不用 Context API
- 构建：`bun run build` 产出到 `web/dist`，经 MANIFEST.in 打进 pip 包 + collectstatic 托管

## 代码规约（项目特有）

- **社区定制版策略**：本仓库是 Label Studio 社区版的定制版本。所有定制功能**尽量少改原文件，能新增则新增为主**（新增模块/文件/扩展点），以减少与上游社区版的 diff，方便后续社区版本升级同步。确需修改原文件时，改动保持最小化并明确标注定制点
- Python：ruff lint + format（单引号、行长 119、target py311）；新代码必须带类型注解（mypy 在逐步引入）
- **禁用 lodash**：用 es-toolkit 的 `@humansignal/core` 封装——`@humansignal/core/lib/utils/debounce`、`.../utils/string`（camelCase 等）、`.../utils/lodash-replacements`（throttle/clamp/get/uniqBy 等）；`cloneDeep` 用原生 `structuredClone`
- UI：优先复用 `@humansignal/ui` 现有组件（`<Button>` 而非 `<button>`）；只用语义 token（`p-tight`、`bg-primary-surface`、`text-body-medium`），禁用数字 token（`p-200`、`bg-grape-600`）与硬编码颜色/间距；每屏仅一个 primary 按钮；空状态用 `EmptyState`；组件文件 kebab-case、同目录放 `.module.css` + `.stories.tsx`；canvas 绘制用 `getTokenColor()`（保证暗色模式一致）
- Cypress 测试放 `web/libs/editor/tests/integration/e2e/`（数据在同级 `data/`），helper 从 `@humansignal/frontend-test/helpers/LSF` 导入；禁止 `cy.wait(ms)`，用状态/事件等待；键盘操作用 `Hotkeys` helper（自动处理 Mac/PC 差异）
- 新增云存储 provider：按 `.cursor/rules/storage-provider.mdc` 的清单执行；concrete 模型 Meta 必须写 `app_label = 'io_storages'`；`io_storages` 包内一律相对导入
- 完整前端规范见 `.cursor/rules/`（react / typescript / tailwind / design 等）与根目录 `DESIGN.md`

## 提交与 PR

- 标题格式：`type: TICKET-ID: 描述`，如 `feat: FIT-2966: ...` / `fix: PLT-1796: ...`（CI 用正则 `.*:\s[A-Z0-9]+-[0-9]+:\s.*` 校验；type 限 build/fix/feat/docs/chore/ci/perf/refactor/revert/style/test）
- PR 保持小（改动 ~400 行以内），一个 PR 只做一个功能或一个 bug；bug fix 必须带单元测试
