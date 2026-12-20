# OpenAPI 与事件目录使用指引

系统全部跨进程接口与消息体均以 `contracts/` 下的版本化 JSON Schema 为唯一真相源。修改任何路由或 Schema 后，必须运行 `uv run python contracts/generate.py` 重新生成 Python/TypeScript 类型与 OpenAPI 快照，并通过 `uv run python contracts/generate.py --check`。

## 1. 交互式文档与 OpenAPI 快照

- **容器栈交互文档**：启动栈后访问 <http://127.0.0.1:8080/api/docs>（Swagger UI）
- **运行时 OpenAPI JSON**：<http://127.0.0.1:8080/api/openapi.json>
- **仓库版本化快照**：[`contracts/openapi/openapi.json`](../../contracts/openapi/openapi.json)
- **前端强类型客户端**：由 `openapi-typescript` 生成的 [`web/src/shared/api/generated/openapi.ts`](../../web/src/shared/api/generated/openapi.ts) 配合 `openapi-fetch` 使用。

## 2. 会话认证、CSRF 与统一错误结构

1. **打开会话**：`POST /api/v1/session`（空请求体 `{}` 打开操作员会话；携带 `admin_code` 打开场景管理员会话）。服务端返回 `Set-Cookie`（HttpOnly）与 JSON 中的 `csrf_token`。
2. **写请求防护**：所有 `POST` / `PUT` / `PATCH` / `DELETE` 请求必须同时携带会话 Cookie 与请求头 `X-CSRF-Token: <csrf_token>`，否则返回 `401 session_required` 或 `403 csrf_rejected`。
3. **统一错误结构**：所有非 2xx 响应均遵循 `ErrorResponse`（`contracts/schemas/error.v1.json`）：
   ```json
   {
     "error": {
       "code": "validation_error",
       "message": "Request validation failed.",
       "request_id": "ad609e2c6b7a7bc1",
       "details": [{ "field": "seed", "reason": "Input should be greater than or equal to 0" }]
     }
   }
   ```

## 3. REST 路由分组总览（共 37 条路径）

| 分组                 | 路由                                                                                                                                                                      | 说明                                                                                                                    |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------- |
| **健康与探针**       | `GET /api/health`、`GET /api/ready`                                                                                                                                       | `/api/health` 为进程存活探针（不触库、任意 Host 可答）；`/api/ready` 校验数据库连通性（异常返回 `503`）                 |
| **会话与能力**       | `POST/DELETE /api/v1/session`、`GET /api/v1/capabilities`                                                                                                                 | 开关会话；查询 Worker 进程池缓存的策略列表、状态格式版本、背压上限与代码指纹                                            |
| **场景主数据**       | `GET /api/v1/scenarios`、`GET /api/v1/scenarios/{scenario_id}`                                                                                                            | 查询已入库的 30 个场景摘要、负荷分组、车辆/充电位/任务/路网拓扑与包哈希                                                 |
| **运行与作业**       | `POST/GET /api/v1/runs`、`GET /api/v1/runs/{run_id}`、`POST /api/v1/runs/{run_id}/{advance,snapshot}`、`GET /api/v1/jobs/{job_id}`、`POST /api/v1/jobs/{job_id}/retry`    | 异步创建运行、推进至下一决策点或指定时刻、导出快照、轮询作业进度与失败重试                                              |
| **命令通道**         | `POST /api/v1/runs/{run_id}/commands`、`GET /api/v1/commands/{command_id}`                                                                                                | 幂等提交 `disturbance.inject`、`observation.ingest`、`run.cancel`；校验 `expected_revision` 并返回回执与拒绝原因        |
| **回放与只读模型**   | `GET /api/v1/runs/{run_id}/{events,snapshots,state,kpi,decisions,plans,audit}`、`POST /api/v1/runs/{run_id}/plans`、`POST /api/v1/runs/{run_id}/plans/{plan_id}/decision` | 事件分页与快照回放、实时车辆/任务/充电桩状态投影、KPI 汇总与逐任务溯源、决策理由与排除候选、计划提案审批与审计轨迹      |
| **不可变充电配置**   | `GET/POST /api/v1/configs`、`GET /api/v1/configs/{config_version_id}`、`POST /api/v1/configs/import-csv`                                                                  | 不可变充电配置版本创建与版本间字段差异（`diffs`），以及 CSV 原文前后端双重校验                                          |
| **充电优化与校验**   | `GET /api/v1/charging/algorithms`、`POST /api/v1/charging/optimize`、`GET /api/v1/charging/jobs/{job_id}`、`POST /api/v1/charging/validate`                               | 查询已注册插件、执行同步或自动转 `202` 异步充电优化（硬约束零容忍校验）、独立校验任意充电计划                           |
| **异步租约批量评估** | `POST/GET /api/v1/evaluations`、`GET /api/v1/evaluations/{eval_id}`、`GET /api/v1/evaluations/{eval_id}/export`                                                           | 后台租约执行多场景 × 多策略批量评估，支持 `json` / `csv` / `csv_zh` / `trials_csv` / `markdown` 导出，与 CLI 逐指标一致 |

## 4. WebSocket 实时事件流（`/ws`）与事件目录 v1

- **端点与子协议**：`ws://<host>/ws`，推荐声明子协议 `events-v1`（服务端在握手成功后立即下发 `{"type":"hello","protocol":"events-v1"}`）。
- **客户端请求帧**（`contracts/schemas/ws-request.v1.json`，严格 `unevaluatedProperties: false`）：
  - `{"op": "subscribe", "run_id": "<run_id>", "after_seq": 0}`（先订阅后补读，不丢事件）
  - `{"op": "unsubscribe", "run_id": "<run_id>"}`
  - `{"op": "ping"}`
- **服务端推送帧**（`contracts/schemas/ws-frame.v1.json`）：`hello`、`snapshot`、`events`、`stats`、`pong`、`error`。慢客户端 outbound 队列溢出时服务端以关闭码 `1008` 主动断开，不影响仿真与其他订阅者。
- **完整 33 类事件定义**：见自动生成的事件目录 [`contracts/events/catalog.v1.md`](../../contracts/events/catalog.v1.md)（源 Schema：`contracts/schemas/sim-event.v1.json` 与 `contracts/events/catalog.v1.json`）。

## 第六阶段接口补充

`POST /api/v1/charging/optimize` 对显式算法默认独立求解，单次试算可设置 `X-Charging-Fallback: 1`。缺省或 `0` 保留旧行为，其他值返回 422。同步与异步均独立校验硬约束。查询充电作业需要创建会话，其他会话得到 404。配置持久化仍经 `/api/v1/configs`。

`GET /api/v1/evaluations/{eval_id}/export?format=csv_zh` 返回带 UTF-8 BOM 的中文汇总，百分比差值使用百分点。原 `csv` 保留英文列。评估未完成返回 409。浏览器从作业报告和 `trials_csv` 生成 PDF，候选不齐或配对失败时提示原因。

独立服务的 [v1 接口说明](../../contracts/README.md#独立对比接口-v10)与业务 API 分开，运行时文档为 `/lab/openapi.json`。演示服务、凭据隔离与故障恢复见[演示指南](comparison-and-demo.md)。
