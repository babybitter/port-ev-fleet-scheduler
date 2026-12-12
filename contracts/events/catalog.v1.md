# 事件目录 v1

由 `uv run python contracts/generate.py` 根据 [`catalog.v1.json`](catalog.v1.json) 和 [`sim-event.v1.json`](../schemas/sim-event.v1.json) 生成，不要手工修改。

每条事件都带五个字段：`seq`（运行内从 1 递增的序号）、`t`（仿真时刻，单位是班次分钟）、 `type`、`entity`（事件主体的标识）和 `payload`。`entity` 是哪一种标识见“主体”列。“载荷”列依次列出 `payload` 的必填字段和可选字段，可选的写在括号里。“何时产生”是 Schema 里该事件的说明原文。

| 事件类型 | 类别 | 界面名称 | 主体 | 载荷 | 何时产生 |
| --- | --- | --- | --- | --- | --- |
| `run.started` | 运行 | 运行开始 | `run` | `run_id` `sim_time_min` `speed` （`policy`） （`outcome`） | A run was created and started to advance. |
| `run.paused` | 运行 | 运行暂停 | `run` | `run_id` `sim_time_min` `speed` （`policy`） （`outcome`） | Playback was paused. |
| `run.resumed` | 运行 | 运行继续 | `run` | `run_id` `sim_time_min` `speed` （`policy`） （`outcome`） | Playback resumed. |
| `run.finished` | 运行 | 运行结束 | `run` | `run_id` `sim_time_min` `speed` （`policy`） （`outcome`） | The run reached the end of the shift or stopped early; see outcome. |
| `task.released` | 任务 | 任务下达 | `task` | `task_id` `vehicle_id` `origin_node` `destination_node` `release_min` `deadline_min` `priority` | A task became known to the dispatcher. |
| `task.assigned` | 任务 | 任务已派发 | `task` | `task_id` `vehicle_id` `plan_id` `plan_version` `planned_start_min` `planned_finish_min` | The dispatcher assigned a task to a vehicle under a plan. |
| `task.started` | 任务 | 任务开始 | `task` | `task_id` `vehicle_id` `start_min` | A vehicle began handling a task. |
| `task.completed` | 任务 | 任务完成 | `task` | `task_id` `vehicle_id` `start_min` `finish_min` `deadline_min` `tardiness_min` `on_time` `energy_kwh` | A task was completed. |
| `task.unassigned` | 任务 | 任务未分配 | `task` | `task_id` `vehicle_id` `reason` | A task lost its vehicle or never got one; reason says why. |
| `vehicle.departed` | 车辆 | 车辆出发 | `vehicle` | `vehicle_id` `from_node` `to_node` `path` `purpose` `depart_min` `arrive_min` `soc_pct` | A vehicle left a node for another node. |
| `vehicle.arrived` | 车辆 | 车辆到达 | `vehicle` | `vehicle_id` `node_id` `arrive_min` `soc_pct` `distance_km` `task_id` | A vehicle reached a node. |
| `vehicle.idle` | 车辆 | 车辆空闲 | `vehicle` | `vehicle_id` `node_id` `since_min` `soc_pct` | A vehicle has no work and waits at a node. |
| `vehicle.delayed` | 车辆 | 车辆延误 | `vehicle` | `vehicle_id` `delay_min` `until_min` `reason` `task_id` | A disturbance delays a vehicle. |
| `charge.queued` | 充电 | 进入充电队列 | `vehicle` | `vehicle_id` `charger_id` `queued_at_min` `queue_position` | A vehicle joined the queue of a charger. |
| `charge.started` | 充电 | 开始充电 | `vehicle` | `vehicle_id` `charger_id` `start_min` `wait_min` `soc_before_pct` `planned_end_min` | Charging began after a wait. |
| `charge.ended` | 充电 | 充电结束 | `vehicle` | `vehicle_id` `charger_id` `start_min` `end_min` `energy_kwh` `soc_before_pct` `soc_after_pct` `wait_min` `reason` | A charging session ended; reason says why. |
| `charge.cancelled` | 充电 | 充电取消 | `vehicle` | `vehicle_id` `charger_id` `cancelled_at_min` `reservation_start_min` `reason` | A charging reservation or session was dropped before completing. |
| `charger.outage` | 设施 | 充电桩停运 | `charger` | `until_min` | A charger went out of service. |
| `charger.restored` | 设施 | 充电桩恢复 | `charger` | `restored_min` | A charger is available again. |
| `charger.stale` | 设施 | 充电桩状态过期 | `charger` | `stale_since_min` | The status of a charger has not been reported for too long. |
| `soc.low` | 电量 | 电量偏低 | `vehicle` | `soc_pct` （`threshold_pct`） | The state of charge of a vehicle fell to its charge threshold. |
| `soc.critical` | 电量 | 电量告急 | `vehicle` | `soc_pct` `reserve_pct` | The state of charge of a vehicle came close to the reserve. |
| `soc.invalid` | 电量 | 电量数据无效 | `vehicle` | `soc_pct` `fault_type` | The reported state of charge of a vehicle is missing or out of range. |
| `disturbance.injected` | 扰动 | 扰动已受理 | `disturbance` | `disturbance_id` `event_type` `target_id` `magnitude` `unit` （`apply_at_min`） （`start_min`） （`duration_min`） （`end_min`） | A disturbance command was accepted and scheduled. |
| `disturbance.applied` | 扰动 | 扰动生效 | `disturbance` | `disturbance_id` `event_type` `target_id` `magnitude` `unit` （`apply_at_min`） （`start_min`） （`duration_min`） （`end_min`） | A disturbance took effect. |
| `disturbance.expired` | 扰动 | 扰动结束 | `disturbance` | `disturbance_id` `event_type` `target_id` `magnitude` `unit` （`apply_at_min`） （`start_min`） （`duration_min`） （`end_min`） | A disturbance ended. |
| `quality.quarantined` | 数据质量 | 数据已隔离 | `record` | `case_id` `entity_type` `entity_id` `fault_type` `handling` （`field_name`） （`injected_value`） | A faulty value was set aside and not used for scheduling. |
| `quality.deduplicated` | 数据质量 | 重复数据已去重 | `record` | `case_id` `entity_type` `entity_id` `fault_type` `handling` （`field_name`） （`injected_value`） | A duplicated record was dropped. |
| `quality.stale` | 数据质量 | 数据已标记过期 | `record` | `case_id` `entity_type` `entity_id` `fault_type` `handling` （`field_name`） （`injected_value`） | A record was marked stale and kept out of reservation. |
| `plan.proposed` | 计划 | 计划已提出 | `plan` | `plan_id` `plan_version` `base_revision` `policy` `trigger` `assignments` `charging_sessions` `kpi_delta` | The dispatcher proposed a plan. |
| `plan.approved` | 计划 | 计划已采纳 | `plan` | `plan_id` `plan_version` `reason` `actor` `superseded_by` | A proposed plan was adopted. |
| `plan.rejected` | 计划 | 计划已拒绝 | `plan` | `plan_id` `plan_version` `reason` `actor` `superseded_by` | A proposed plan was rejected. |
| `plan.superseded` | 计划 | 计划已被取代 | `plan` | `plan_id` `plan_version` `reason` `actor` `superseded_by` | A plan was replaced by a newer one. |
