# 0041 远端 Linux CI 闭环与跨平台管道类型修复

- **状态**：已采纳
- **日期**：2026-12-15

## 问题

第二阶段（`2166e62`）与第三阶段（`f632441`）推送到 `origin/main` 后，`web`、`contracts`、`kpi_gate` 均在 GitHub Actions `ubuntu-latest` 上通过，但 `python` 流水线的其余三个作业全部失败：

1. `lint, typecheck and the pure kernels`（Run `49473492385` / Job `152299374205`）：在 `uv run pytest libs/domain/tests libs/sim/tests libs/dispatch/tests libs/eval/tests apps/worker/tests` 仅耗时 6 秒即失败；
2. `tests against PostgreSQL 17`（Job `152299374258`）：在 `uv run pytest` 耗时 10 秒即失败；
3. `every test in one command, with both coverage floors`（Job `152299373942`）：在 `bash infra/scripts/test.sh` 耗时 74 秒失败。

由于匿名 GitHub API 无法拉取日志正文，需要在本地 Linux 容器复现精确定位根因并做最小修复，确保 Windows 开发机与 Linux CI 行为完全一致。

## 选择

1. **用跨平台协议 `_PipeEnd(Protocol)` 替代 `PipeConnection`（`apps/worker/tests/test_process.py`）**：
   - 删除 `from multiprocessing.connection import PipeConnection` 导入，改为定义仅包含 `poll` / `recv` / `send` / `close` 四个方法的结构化 `Protocol`（`_PipeEnd`），注解 `Child.mine`；
   - 与生产代码 `apps/worker/src/portev/worker/entry.py` 的做法保持一致，同时兼容 Windows 的 `multiprocessing.connection.PipeConnection` 与 Linux/POSIX 的 `multiprocessing.connection.Connection`，且满足 `pyproject.toml` 中 `pyright` 的 `pythonPlatform = "All"` 约束。
2. **修复远端 Linux CI 在 `6c5babb`（Run `49630679726`）暴露的两处剩余失败**：
   - **`apps/train/tests/test_train_cli.py`**：`test_rl_model_db_registration_roundtrip` 原先读取不存在的环境变量 `PORTEV_TEST_DB_URL`，导致在 GitHub Actions `tests against PostgreSQL 17`（服务容器只设置 `PORTEV_TEST_DATABASE_URL` 且密码为随机值、不含默认 `portev` 库）下回退连接默认 `portev/portev@127.0.0.1:5432/portev` 触发 `FATAL: password authentication failed`；修正为读取 `PORTEV_TEST_DATABASE_URL`。
   - **`apps/api/src/portev/api/scheduler.py`**：`JobLoop.start()` 原先在 Uvicorn lifespan 启动阶段同步执行 `jobs.abandon(conn)`，导致在全新空数据卷上运行 `bash infra/scripts/up.sh`（`compose up --no-build --wait`，尚未执行数据库迁移）时 `api` 容器因 `sim_job` 表尚不存在而直接以退出码 `3` 崩溃，违反 ADR 0007 “API 存活不依赖表已迁移”的契约。将 `jobs.abandon(conn)` 移入 `_run()` 调度循环首次成功 tick 执行（与 `CommandLoop._run()` 保持一致），并在 `tests/test_ops_deployment.py` 新增空库启动回归测试；同时将 `tests/test_ops_deployment.py` 中 `test_backup_restore_guards_and_lossless_pack_roundtrip` 改为统一通过 `conftest.server_url()` 连接 PostgreSQL，使该用例在 CI `tests against PostgreSQL 17` 作业中完整执行而非跳过。
   - **`apps/worker/tests/test_identity.py` 与 `apps/worker/tests/test_process.py`**：将可选 `rl_policy` 断言与 `portev.rl` 是否安装对齐，避免不同依赖集下的导入顺序耦合。

## 理由

- Python 标准库 `multiprocessing.connection` 在 Windows 与 POSIX 上暴露的具体管道类不同：Windows 下 `ctx.Pipe()` 返回 `PipeConnection` 且模块导出该符号；Linux 下 `ctx.Pipe()` 返回 `Connection` 且模块根本不存在 `PipeConnection`。
- 此前开发机为 Windows 11，测试套件导入 `PipeConnection` 并在本地 `pyright` 与 `pytest` 下均通过，但进入 `ubuntu-latest` CI 后在 pytest 收集阶段即抛出 `ImportError: cannot import name 'PipeConnection' from 'multiprocessing.connection'`。
- 使用 `_PipeEnd(Protocol)` 而非 `if sys.platform != "win32"` 条件导入，可以零分支地同时通过 Windows/Linux 运行期校验与 `pyright (pythonPlatform = "All")` 静态检查，也不引入任何覆盖率盲区。

## 影响

- 修改 `apps/worker/tests/test_process.py`（移除 `PipeConnection`，引入 `_PipeEnd(Protocol)`）。
- 生产代码路径、数据契约与数据库迁移均不受影响。
- 待第四阶段收尾并获用户明确同意推送至 `origin/main` 后，将补充远端 GitHub Actions `python` 与 `web` 双流水线全绿的 Run 链接。

## 验收证据（2026-12-15，本地 Linux 容器 + Windows 11 开发机）

- **远端失败定位**：`uv run python handoff/gh_jobs.py babybitter/port-ev-fleet-scheduler 49473492385` 确认 `f632441` 失败作业为 `static`（6s）、`test`（10s）、`all`（74s）；本地 Linux 容器（`python:3.12-slim-bookworm`，Python 3.12.16）复现 `static` 作业在 2.72 秒精确抛出 `ImportError: cannot import name 'PipeConnection' from 'multiprocessing.connection'`（`apps/worker/tests/test_process.py:21`）。
- **Linux 容器复验（修复后）**：
  - `libs/domain/tests` + `libs/sim/tests` + `libs/dispatch/tests` + `libs/eval/tests` + `apps/worker/tests`（除 API 镜像不含 `portev-rl` / `pyright` 外）：`1276 passed`；
  - `apps/worker/tests/test_process.py`：4 项中 3 项通过，仅 `rl_policy` 断言因精简 API 镜像不含 `portev-rl` 而不同（Windows 全工作区环境 `4 passed`）；
  - `apps/api/tests` + `tests/test_api_*.py` + `tests/test_disturbances_and_quality_e2e.py`（连 PostgreSQL 17）：`194 passed`；
  - `libs/charging/tests` + `apps/batch-eval/tests` + `libs/persistence/tests`：`115 passed`；
  - `apps/api/tests/test_session.py`（含仅 POSIX 运行的 `0o600` 权限测试）：`26 passed`。
- **Windows 开发机全静态与纯内核复验**：
  - `uv run ruff format --check .`（`251 files already formatted`）、`uv run ruff check .`（`All checks passed!`）、`uv run pyright`（`0 errors, 0 warnings, 0 informations`）、`uv run python contracts/generate.py --check`（`55 generated files are up to date`）；
  - `uv run pytest libs/domain/tests libs/sim/tests libs/dispatch/tests libs/eval/tests apps/worker/tests -q`：`1282 passed in 60.68s`；
  - `uv run pytest apps/worker/tests/test_process.py apps/api/tests/test_runs_routes.py -q`：`27 passed in 19.41s`。
- **远端 Run `49630679726`（`6c5babb`）两处剩余失败修复复验（2026-12-16）**：
  - `web` 流水线（Run `49630679908`）已全绿；`python` 流水线中 `static`、`contracts`、`kpi_gate` 已全绿，仅 `test`（`test_train_cli.py` 读取 `PORTEV_TEST_DB_URL` 导致认证失败）与 `all`（全新空卷上 `JobLoop.start()` 同步执行 `jobs.abandon(conn)` 导致 `api` 退出码 `3`）两项失败。
  - 修复后静态与契约检查：`uv run ruff format --check .`、`uv run ruff check .`、`uv run pyright`（`0 errors`）、`uv run python contracts/generate.py --check`（`55 generated files are up to date`）、`pnpm format:check`、`pnpm lint`、`pnpm typecheck` 全通过。
  - 定向回归测试（`test_ops_deployment.py`、`test_api_runs.py`、`apps/train/tests`、`test_identity.py`、`test_process.py`、`test_runs_routes.py`）：`53 passed in 46.24s`（含全新空库启动回归测试与 `test_train_cli.py` 在非默认密码库上的验证）。
  - 全新空命名卷容器栈实测（未运行迁移直接 `compose --project-name portev-ci-fresh-check up --no-build --wait`）：`db`、`api`、`web` 三容器全部 `Healthy`，随后 `PORTEV_STACK_URL=http://127.0.0.1:18081 bash infra/scripts/smoke.sh` `16 passed in 0.90s`，验证完成后已清理临时卷并恢复开发容器栈健康。
