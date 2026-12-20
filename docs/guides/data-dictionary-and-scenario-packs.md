# 数据字典与场景包格式说明

本文档说明系统的 PostgreSQL 32 张表结构、内置合成数据集（`docs/数据集/`）的 11 个 CSV 与 `manifest.json` 规范，以及自定义场景包的校验与导入规则。

## 1. 内置场景数据集概览（就地读取，不复制）

位置：`docs/数据集/`（根种子 `20261210`，生成版本 `1.0.0`，共 30 个场景、8,640 行 CSV 数据）：

| 文件                        | 总行数 | 每场景行数 | 对应数据库表                                | 用途                                                                                                             |
| --------------------------- | -----: | ---------: | ------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `scenarios.csv`             |     30 |          1 | `scenario`                                  | 场景编号（`S001`–`S030`）、种子（`20261210`–`20261239`）、负荷组（`normal`/`peak`/`stress` 各 10）、班次 480 min |
| `nodes.csv`                 |    360 |         12 | `network_node`                              | 3 行 × 4 列简化港区网格节点（`N00`–`N11`，`yard`/`transfer`）                                                    |
| `network_edges.csv`         |    510 |         17 | `network_edge`                              | 双向道路边、距离、空载通行时间与交通系数                                                                         |
| `travel_matrix.csv`         |  4,320 |        144 | `travel_matrix`                             | 12 × 12 节点对最短路空载/载货距离与时间                                                                          |
| `tasks.csv`                 |  1,200 |         40 | `task`                                      | 运输任务释放/截止时间、优先级（1–3）、起终点、载货等级与能耗参数                                                 |
| `vehicles.csv`              |    300 |         10 | `vehicle`                                   | 初始节点、初始 SOC（32–68%）、电池容量（120–160 kWh）、15% 安全余量、35% 阈值、80% 目标                          |
| `chargers.csv`              |     90 |          3 | `charger`（并派生 `charging_station`）      | 充电位（`N00`/`N06`/`N11`，60 kW，0–480 min）                                                                    |
| `scenario_events.csv`       |    120 |          4 | `disturbance_def`                           | 4 类独立扰动：`charger_outage`、`urgent_task_surge`、`travel_time_surge`、`vehicle_delay`                        |
| `data_quality_cases.csv`    |    480 |         16 | `data_quality_case`                         | 4 类故障：`missing_soc`、`soc_outlier`、`stale_charger_status`、`duplicate_task`                                 |
| `baseline_task_results.csv` |  1,200 |         40 | `kpi_task_result`（挂载于 `Sxxx-BASELINE`） | 固定基线逐任务参考结果                                                                                           |
| `baseline_summary.csv`      |     30 |          1 | `kpi_result`（挂载于 `Sxxx-BASELINE`）      | 固定基线逐场景 KPI 参考汇总                                                                                      |

## 2. PostgreSQL 32 张表分组与核心不变量

数据库迁移由 Alembic 管理（当前最新版本 `0007`），使用 PostgreSQL 17 + `btree_gist` 扩展：

| 分组                   | 表数量 | 表清单                                                                                                                                                               | 数据库级硬约束                                                                                                                            |
| ---------------------- | -----: | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| **A 组：主数据表**     |     11 | `scenario`, `network_node`, `network_edge`, `travel_matrix`, `charging_station`, `charger`, `vehicle`, `task`, `disturbance_def`, `data_quality_case`, `schema_meta` | 主外键级联、范围 `CHECK`、路网与时间窗合法性校验                                                                                          |
| **B 组：运行态表**     |      9 | `sim_run`, `sim_event`, `sim_snapshot`, `sim_job`, `vehicle_state`, `vehicle_soc_log`, `task_state`, `charge_reservation`, `charge_session`                          | `sim_event(run_id, seq)` 联合主键 + BRIN 索引；`charge_reservation` 上 `EXCLUDE USING gist` 禁止同桩时段重叠；`task_state` 支持进行中窗口 |
| **C 组：决策与审计表** |      6 | `command`, `command_outbox`, `observation_receipt`, `dispatch_decision`, `plan`, `user_action`                                                                       | `command(run_id, command_id)` 幂等键；`(run_id, source, event_id)` 观测去重台账；审批记录与理由持久留痕                                   |
| **D 组：配置与评估表** |      6 | `config_profile`, `tariff_period`, `rl_model`, `evaluation_job`, `evaluation_trial`, `alembic_version`                                                               | `config_profile` 配备 append-only 不可变触发器（每次保存生成新 `config_version_id`）；租约评估支持 `FOR UPDATE SKIP LOCKED` 断点续跑      |

## 3. 场景包（DataPack）校验、导入与指纹规则

`portev.persistence.pack` 实现了严格的事务性数据包导入器（见 [ADR 0010](../adr/0010-data-packs-are-read-validated-and-imported.md)）：

1. **原子前置校验（`validate_pack`）**：检查 `manifest.json` 必填字段与表行数、场景数量与负荷分组计数、种子递推规则（`root_seed + idx - 1`）、主外键引用、路网连通性、车辆电量范围、参考结果与主数据一致性。只要发现任意一条问题，立即抛 `PackInvalid` 且**一行都不写入**。
2. **幂等导入与逐字段核对**：
   ```bash
   uv run python -m portev.persistence upgrade
   uv run python -m portev.persistence import --pack docs/数据集
   uv run python -m portev.persistence verify --pack docs/数据集
   ```
   `verify` 将库中全部 8,640 行、30 条参考运行与 90 座派生充电站与 CSV 逐字段比对（数据包 SHA-256：`a87fcbf41c97e9f25128140ad08fee5f9d2233d65092de4134cdfdb6723079d3`）。
3. **自定义场景包要求**：若构造子集或自定义场景包，`scenario_id` 需与 `manifest.json` 中的 `scenario_count`、`load_regime_counts`、`row_counts_excluding_headers` 与 `root_seed` 递推公式保持一致；导入时仅替换包内点名的 `scenario_id`，不影响库内其他场景。

## 评估基线与历史明细

迁移 0007 向 `evaluation_job` 增加可空文本列 `baseline`。新作业记录所选策略，未指定时用请求中的首个策略。旧行为空，沿用原报告或原有默认规则。重建时按作业、场景号和种子配对。网页工程总览读取 `web/src/features/lab/trials.csv`，从逐次记录派生配对，无需导入业务库。参阅[指标与证据](comparison-and-demo.md#指标节费与边界)。
