# 0043 性能、满载并发非阻塞与长时稳定性验证方案

- **状态**：已采纳
- **日期**：2026-12-15

## 问题

路线图第四阶段与“三个最容易卡壳的环节 → 1. 怎么证明不阻塞”要求对系统做四类硬核工程验证，并产出可复现命令、数据留痕与自动化回归测试：

1. **120 单扰动重排时延 P95**：验证 10 车 40 任务下各策略重排响应 P95 ≤ 2,000 ms（且 `rl_policy` 单步推理 < 20 ms）；
2. **满载并发下 API/WS 非阻塞**：当批量评估占满全部 CPU 核心时，实测 FastAPI 读接口 P95 与 WebSocket 事件推送端到端时延，证明隔离架构（请求入队 + 子进程 Worker + 后台线程批量评估）不会阻塞主事件循环；
3. **Worker 崩溃恢复与连续满速整班**：强杀运行中的 Worker OS 进程后，作业自动标记 `worker_died`，经 `/jobs/{id}/retry` 从最近快照恢复后事件与无中断运行逐条一致，且连续多轮满速跑完整班次零违规；
4. **长时运行内存稳定性**：提供可配置时长的压测工具（支持 CI 短时烟雾与 2 小时 API / 30 分钟 3D 连续回放长跑模式），监测后端 API RSS、Worker 回收与前端 3D 连续播放 JS Heap 无持续增长，且不得引入额外未登记的全局依赖。

## 选择

1. **统一性能与稳定性验证套件（`apps/batch-eval/src/portev/batch_eval/performance.py`）**：
   - 提供 `python -m portev.batch_eval.performance` CLI（`--mode latency|soak|all`、`--soak-seconds`、`--marathon-rounds`、`--eval-workers`、`--out`），并通过 `portev.batch_eval.__init__` 惰性导出辅助函数。
   - **零外部依赖跨平台 RSS 采样（`process_rss_mb`）**：Windows 直接调用 `psapi.GetProcessMemoryInfo`，Linux 读取 `/proc/<pid>/status` 的 `VmRSS`，不引入 `psutil` 等新第三方依赖。
   - **抗短窗抖动的内存趋势判定（`analyze_memory_trend`）**：采用双条件判定——增量不超过绝对上限（`96 MiB`），且仅在超出 OS 页缓存噪声下限（`16 MiB`）同时整体与尾段斜率均持续为正时判为泄漏，避免短窗口 ±2 MiB 抖动误报，同时保证长时泄漏必被拦下。
   - **真 Uvicorn + 真 WebSocket 非阻塞压测（`verify_nonblocking_under_cpu_saturation`）**：后台启动真实 Uvicorn 服务，并发触发 `POST /api/v1/evaluations` 占满全部 CPU 核心（`cpsat_rolling` + `joint_rolling` 多进程），同时用独立 WebSocket 客户端订阅 `events-v1` 接收实时运行推进事件，并高频探测 5 条读路由（`/api/health`、`/api/ready`、`/api/v1/scenarios`、`/api/v1/runs/{id}`、`/api/v1/evaluations/{id}`）。
2. **前端三维连续回放内存压测工具（`web/e2e/soak-3d.mjs`）**：
   - 基于 Playwright + CDP `Performance.enable` / `Performance.getMetrics` / `HeapProfiler.collectGarbage`，在 `/replay` 60 倍速连续播放并按需无缝循环回 `t = 0`（零页面重载、不重建 WebGL 上下文），采集 `JSHeapUsedSize` 时序、斜率与 `> 50 ms` 长任务计数；支持 `--duration-seconds 1800` 执行 30 分钟长跑。
3. **自动化回归测试（`tests/test_performance_and_stability.py`）**：
   - 纳入内存探针、斜率与泄漏判定、多进程 120 单扰动重排时延、真实 PostgreSQL + Uvicorn + Worker 强杀恢复、满载并发非阻塞与短时 RSS 压测回归，同时保持单测快速完成。

## 理由

- **直接用 Win32 API / `/proc` 而非 `psutil`**：避免新增跨平台二进制依赖和 `uv.lock` 变动，并保持零外部缓存目录增量。
- **CDP `Performance.enable` + 界面滑块无缝循环**：不重载页面即可持续驱动 Three.js `useFrame` 渲染与回放状态推进，测得真实 V8 GC 后稳态 JS Heap 曲线。
- **明确区分实测时长与长跑能力**：CI 回归默认运行短时烟雾（6–10 s），验收实测执行了 120 s API 压测（15 轮连续班次 + 15 次 Worker 回收）与 30 s 连续 3D 回放，工具原生支持 `--soak-seconds 7200`（2 小时）与 `--duration-seconds 1800`（30 分钟）现场长跑。

## 影响

- 新增 `apps/batch-eval/src/portev/batch_eval/performance.py`、`web/e2e/soak-3d.mjs`、`tests/test_performance_and_stability.py`，更新 `apps/batch-eval/src/portev/batch_eval/__init__.py` 与 `README.md`。
- 性能报告产物默认写入 `.gitignore` 忽略的 `reports/performance/`，不入库也不污染构建上下文。

## 验收证据（2026-12-15，开发机，Windows 11，8 逻辑核 + PostgreSQL 17.12 + 容器栈）

- **综合实测报告（`reports/performance/performance_report.json` 与 `performance_report.md`，全部 5 项 PASS）**：
  1. **120 单扰动重排时延（480 次运行 / 26,076 次决策，整体 P95 = `5.606 ms` ≤ 2,000 ms，0 违规）**：
     - `rolling_heuristic`：P50 `0.004 ms` / P95 `0.025 ms` / P99 `3.536 ms` / Max `12.945 ms`；
     - `cpsat_rolling`：P50 `0.006 ms` / P95 `0.033 ms` / P99 `16.463 ms` / Max `127.421 ms`；
     - `joint_rolling`：P50 `0.005 ms` / P95 `0.024 ms` / P99 `380.423 ms` / Max `427.154 ms`；
     - `rl_policy`：P50 `0.116 ms` / P95 `7.627 ms`（< 20 ms）/ P99 `18.595 ms` / Max `327.813 ms`。
  2. **满载 8 进程批量评估并发下 API/WS 非阻塞（PASS）**：
     - HTTP 读接口（`108` 次采样）：P50 **`12.854 ms`** / P95 **`45.532 ms`**（≤ 500 ms 门槛）/ Max **`120.381 ms`**；
     - WebSocket 实时事件流：实时收到 **`294`** 条事件，帧间隔 P95 `0.0 ms`，Max `281.461 ms`，错误 `0`；批量评估顺利收敛至 `completed`。
  3. **Worker 强杀恢复与连续满速整班（PASS）**：
     - 强杀运行中 Worker（PID `29532`）→ 作业自动标记 `failed (worker_died)` → `/retry` 第 2 次成功 → 与无中断参考运行 **`345 / 345` 条事件逐条一致**；
     - 连续 5 轮满速 480 分钟整班回归全部完成且 0 安全余量违规。
  4. **后端 API 2 分钟内存稳定性压测（PASS）**：
     - 持续 `120.313 s`，连续跑完 `15` 轮整班并执行 `15` 次 Worker 回收；API 进程 RSS 从 `180.629 MiB` 至 `183.246 MiB`（增量 `+2.617 MiB`，整体斜率 `0.9483 MiB/min`，尾段斜率 **`-0.0144 MiB/min`** 完全走平）；容器栈基线：`api` `157.2 MiB`、`db` `182.3 MiB`、`web` `8.68 MiB`。
  5. **前端 30 秒 60 倍速三维连续回放内存压测（PASS）**：
     - 渲染器 `Intel Iris Xe D3D11`，持续 `30.3 s` 无缝循环，GC 后 JS Heap `17.43 MiB -> 19.979 MiB`（增量 `+2.549 MiB`，锯齿状稳定回收），页面错误 `0`。
- **自动化回归测试与静态检查**：`uv run pytest tests/test_performance_and_stability.py --cov` → `3 passed in 139.68s`（`performance.py` 覆盖率 90%）；`ruff format --check`、`ruff check`、`pyright`（0 错误 0 警告）、`pnpm format:check` 全通过。
