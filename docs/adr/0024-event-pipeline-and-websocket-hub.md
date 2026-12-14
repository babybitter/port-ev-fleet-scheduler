# 0024. 实时事件链路、WebSocket Hub 与回放端点

- 状态：已采纳
- 日期：2026-12-14

## 问题

运行管控面建立之后，前端与自动化客户端需要一条低延迟且不丢事件的通道观察运行进展，同时还要在断线重连或时间跳转回放时读取历史切片。这里需要把“方案里的 PortDB 式事件流”细化为可执行的实现边界：

1. 数据库持久化采用 `snapshot.v1.json`（字段名 `last_event_seq`），而实时推送协议 `ws-frame.v1.json` 的帧结构如何收敛命名、并与 REST 契约一起保持单源生成？
2. 客户端在运行推进中途订阅 `/ws` 时，如何防止“正在读数据库快照/缺口期间并发提交的 `pg_notify`”在交界处漏推或重复推事件？
3. 当 PostgreSQL 连接短暂中断、通知在事务边界丢失或有人直接写库时，Hub 如何自愈？
4. 当个别 WebSocket 客户端不消费（甚至卡死在服务端 `send_json` 调用中）时，如何隔离其背压，避免影响仿真子进程、落库批次或其他正常订阅者？

## 选择

1. **新增两份 WebSocket 契约并与回放契约解耦**：
   - 在 `contracts/schemas/` 下增加 `ws-request.v1.json`（`ping`、`subscribe`、`unsubscribe`）与 `ws-frame.v1.json`（`hello`、`pong`、`snapshot`、`events`、`stats`、`error`），连同各自样例一起生成 Pydantic 模型与 TypeScript 类型（全仓共 24 份契约、55 个生成文件）。
   - `SnapshotFrame` 沿用推送流统一的 `last_seq` 字段名（与 `StatsFrame` 一致）；`EventHub` 从 `persistence.events.snapshot_at` 读取 `Snapshot` 字典时显式将 `last_event_seq` 映射为 `SnapshotFrame.last_seq`。
2. **先订阅后补读快照 + `catching_up` 通知缓冲**：
   - `EventHub.subscribe(sub, run_id, after_seq)` 在查询数据库之前先将连接注册进 `_by_run`、置入 `catching_up` 集合并初始化 `sent_seq[run_id] = after_seq`。
   - 补读在线程池执行（`after_seq == 0` 时读取最新快照并用其 `last_event_seq` 作为事件起点，否则直接拉取 `seq > after_seq`）；在此期间若后台监听线程触发 `_deliver_to_client`，事件循环线程只将 `pending_live[run_id]` 推进到见过的最大 `last_seq` 而不抢先入队。
   - 快照、分片 `events` 与初始 `stats` 全部入队后移除 `catching_up` 标志；若 `pending_live > sent_seq`，立即补读一段增量再交付，保证衔接处既不乱序也不丢事件。
3. **`LISTEN portev_sim_event` 与周期补读双通道**：
   - `EventHub` 启动后台同步线程持有独立 `psycopg` 连接（`autocommit=True`）监听 `batches.CHANNEL`（`portev_sim_event`），唤醒周期上界为 `ws_poll_interval_s`（默认 `1.0` 秒，单次等待片段不超过 `0.2` 秒），断开后重连并重新标记全部活跃运行为脏，由后台兜底轮询在通知丢失时按最低订阅游标拉齐缺口。
4. **每连接有界队列与阻塞发送即时摘除**：
   - 每个 WebSocket 订阅者持有界队列 `asyncio.Queue(maxsize=ws_client_queue_size)`（默认 `2000` 帧），每帧上限 `ws_batch_limit`（默认 `200` 条事件）。入队遇到 `QueueFull` 即置位 `dropped` 与 `drop_event` 并将其从 `EventHub` 摘除。
   - `/ws` 主循环并发等待 `sender`、`receiver` 与 `sub.drop_event.wait()`，因此即使慢客户端正阻塞在底层 `websocket.send_json` 中，连接主循环也会立即醒来取消读写协程、以 WebSocket 状态码 `1008`（`slow client`）关闭连接，彻底不反压仿真 Worker 与其它客户端。
5. **补充回放只读 REST 端点与可配置开关**：
   - 在运行路由增加 `GET /api/v1/runs/{run_id}/events`（按 `after_seq` 与 `limit` 1–2000 分页返回 `EventPage`）和 `GET /api/v1/runs/{run_id}/snapshots`（`snapshot_seq`、`at_min` 二选一或取最新 `Snapshot`）。
   - 通过配置项 `PORTEV_WS_CLIENT_QUEUE_SIZE`、`PORTEV_WS_POLL_INTERVAL_S`、`PORTEV_WS_BATCH_LIMIT` 暴露队列与批限参数；纯路由单测可通过 `create_app(..., stream_events=False)` 跳过后台连接线程，默认应用与真实联调保持开启。

## 理由

- 保持持久化与 REST 回放的 `snapshot.v1.json` 不破坏性改名，同时在 `/ws` 协议内部让 `snapshot` 与 `stats` 共用 `last_seq` 游标字段，前端增量追帧无需分支判断。
- 将 `drop_event.wait()` 纳入 WebSocket 主 `asyncio.wait` 集合，修复了“发送协程阻塞在写缓冲时无法被队列溢出及时唤醒关闭”的并发边界条件。
- 定时兜底轮询使系统在 PostgreSQL 重启、通知溢出或外部测试直接插表场景下仍保持最终一致。

## 影响

- **API 与契约**：`/api/v1/runs/{run_id}/events`、`/api/v1/runs/{run_id}/snapshots` 与 `/ws`（`events-v1` 协议）成为前端调度台与回放台的数据来源；OpenAPI 文档与 TS 客户端同步再生至 55 个生成文件。
- **验收证据**：
  - `tests/test_api_events.py` 与 `apps/api/tests` 覆盖了增量回放分页、时间/序号快照寻址、先订阅后补读及断线重连零丢事件、无 `pg_notify` 周期补读、以及发送阻塞慢客户端以 `1008` 断开且快客户端与全班次仿真零丢失完成。
  - 容器栈运行下 `env -u PORTEV_STACK_URL uv run pytest --cov` 通过 `2118 passed, 17 skipped`（分支覆盖率 `97.18%`）；`infra/scripts/test.sh` 全量通过：Python `2134 passed, 1 skipped`（分支覆盖率 `97.19%`）、前端单测 `31 passed`、Playwright 端到端 `11 passed`。
