# 0032 世界状态存储、纯函数事件归并器与 WebSocket 实时同步

- 状态：已采纳
- 日期：2026-12-15

## 问题

第三阶段首先需要在前端建立与 React 渲染解耦的实时世界状态底座，对接既有 `/ws` 与 `/api/v1/runs/{run_id}/{snapshots,events}` 接口，并解决五项实际工程问题：

1. **时间戳单位与倍速尺度**：`PortDB` 的仿真时钟以秒为单位，而本系统的事件时间 `t` 为班次相对分钟（`0..480`），同时回放需要支持 `1x–60x` 倍速与 `0.25` 秒播放缓冲。
2. **浏览器 `events-v1` 子协议握手**：`apps/api/src/portev/api/ws.py` 原先调用 `await websocket.accept()` 时未回显 `Sec-WebSocket-Protocol`，而浏览器 `new WebSocket(url, "events-v1")` 在服务端未确认子协议时会拒绝握手。
3. **乱序、重复与高速事件流性能**：`apply(state, event)` 需要是无副作用的纯函数（供实时推送与时间轴回放复用），同时在每分钟 20,000 条事件的合成压力流下不能产生 $O(N^2)$ 数组拷贝或破坏状态顺序。
4. **同分钟浮点 ULP 抖动导致播放队列逆序**：在真实运行联调中，同一仿真时刻产生的事件可能出现约 `2e-14` 的浮点差（例如 `seq 289` 为 `162.99300000000002`，紧随的 `seq 290` 为 `162.993`）。若播放队列按 `dueAt` 排序，会使 `seq 290` 抢在 `seq 289` 之前应用，进而导致 `apply()` 因 `seq <= lastSeq` 丢弃 `seq 289`（表现为任务停留在 `started` 而数据库已 `completed`）。
5. **精简 API 容器镜像中 Worker 缺少可选 `portev-rl` 包**：`api.Dockerfile` 按隔离策略仅安装 `--package portev-api`（不含 PyTorch/`portev-rl`），但 `apps/worker/src/portev/worker/identity.py` 无条件导入 `portev.rl.lazy`，导致容器内创建运行时 Worker 报 `ModuleNotFoundError` 退出。

## 选择

1. **外部 `WorldStore` + 纯函数 `apply(state, event)`（`web/src/features/world/`）**
   - 移植 `优秀开源项目/PortDB/frontend/src/world.ts` 的外部 store 架构，保留 Apache-2.0 致谢与原始文件路径标注。
   - `apply(state, event)` 覆盖事件目录 v1 全部 33 种事件，按 `event.seq <= state.lastSeq` 幂等去重，内部采用按实体键控的浅拷贝与上限 80 条的滑动日志，单事件复杂度保持 $O(1)$。
   - `WorldStore` 维护 0.25 秒播放缓冲队列（`PLAYOUT_S = 0.25`，时钟按每真实秒对应 `1 × speed` 班次分钟推进并支持 $\pm 10\%$ 平滑追赶）、基于连续序号与 50 ms 宽限期的乱序重排缓冲（`reorderBuffer`）、`100 ms`（10 Hz）节流通知 `useSyncExternalStore`，以及带代数计数器防竞态的 `seek` / `pumpReplay` 回放控制器。
   - 播放队列 `due` 严格按 `seq` 升序排列（`compareDue(a, b) = a.seq - b.seq`），仅用 `dueAt(due[0]) <= clockT` 门控推进时刻，彻底消除同分钟浮点 ULP 误差引起的因果逆序。

2. **WebSocket `events-v1` 子协议协商与先订阅后补读客户端（`apps/api/src/portev/api/ws.py`、`web/src/shared/ws/client.ts`）**
   - 服务端 `/ws` 在客户端请求 `events-v1` 子协议时通过 `websocket.accept(subprotocol="events-v1")` 回显协商，同时兼容未指定子协议的既有测试客户端。
   - 前端 `PortWsClient` 在 `subscribe(runId)` 时先发送 WebSocket `subscribe` 帧再按需拉取 REST `/snapshots` 与 `/events` 补读缺口，断线后按指数退避（`500 ms` 起步、上限 `15 s`）自动重连并携带 `after_seq = store.getHighWaterSeq()` 续传。

3. **快照水合上下文与 Worker 可选 RL 注册**
   - `hydrateFromSnapshot` 支持传入可选 `batteryCapacities` 将 `soc_kwh` 折算为 `soc_pct`，缺省时保留既有车辆电量或默认基准，后续增量事件中的 `soc_pct` 直接覆盖校准。
   - `apps/worker/src/portev/worker/identity.py` 使用 `contextlib.suppress(ModuleNotFoundError)` 条件注册 `portev.rl.lazy`，使精简 API 容器镜像能稳定启动四档非 PyTorch 策略（`fcfs_baseline`、`rolling_heuristic`、`joint_rolling`、`cpsat_rolling`），同时在安装有 `portev-rl` 的完整环境中继续暴露 `rl_policy`。

## 理由

- **播放队列按 `seq` 排序**：`seq` 是仿真内核唯一严格的因果序，同分钟浮点 ULP 差异绝不应反转事件因果顺序；保持 `seq` 序同时还能让近有序入队走 $O(1)$ 尾插快路径。
- **向上兼容子协议协商与可选 RL 注册**：既不破坏第二阶段无子协议测试，也不将 PyTorch 拉入精简 API 容器镜像。

## 影响

- 新增 `web/src/features/world/{types,apply,store,bridge,index}.ts`、`web/src/shared/ws/{client,index}.ts` 与 `web/src/shared/api/client.ts` 运行/事件/快照只读封装；更新 `apps/api/src/portev/api/ws.py` 与 `apps/worker/src/portev/worker/identity.py`。
- 后续三维场景与回放台直接通过 `worldStore`、`useWorldSelect` 和 `createWorldWsBridge` 消费实时与回放状态。

## 验收证据（2026-12-15，开发机，Windows 11 + 容器栈）

- **前端单测与覆盖率**：`pnpm test:coverage` 通过 `48 passed (7 files)`（语句 `96.38%` / 分支 `86.11%` / 函数 `95.08%` / 行 `97.55%`），覆盖乱序到达、重复事件、断线指数退避重连续传、0.25s 播放缓冲、10 Hz HUD 节流、代数计数器防并发回放，以及 20,000 事件/分钟合成流（零报错且终态一致）。
- **Python 静态与测试**：`uv run pytest apps/api/tests/test_app.py apps/worker/tests/test_identity.py apps/worker/tests/test_purity.py` 全过（`12 + 34` 项）。
- **真实容器栈 WebSocket + PostgreSQL 逐字段核对**：在 `http://127.0.0.1:8080` 创建运行 `R-946A9D26FEEE`（`S003` / `rolling_heuristic` / `seed=301`）并推进至 480 分钟，通过 `/ws`（`events-v1`）实时接收 18 帧（含初始快照与 296 条增量事件、`last_seq=347`）喂入 `WorldStore`，10 辆车（节点、活动、当前任务、SOC、质量状态）与 40 项任务（状态、派发车辆、准时标志）与 PostgreSQL `vehicle_state` / `task_state` / `sim_run` 逐字段完全一致。
