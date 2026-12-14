# 0028. KPI 回归门槛接入持续集成

- **状态**：已采纳
- **日期**：2026-12-14

## 问题

在批量评估命令行落地之后，需要把安全不变量与原型 KPI 对比基线接入持续集成：一旦调度算法或能耗模型出现安全违规、准时率低于原型基线或决策时延突破 2 秒上限，持续集成必须以非零状态码阻断合并，而不能只在人工查看报表时发现退化。

## 选择

1. **独立的 CI 门槛入口（`apps/batch-eval/src/portev/batch_eval/gate.py`）**：
   - 新增 `check_kpi_gate`、`run_kpi_gate` 与 `python -m portev.batch_eval.gate` 入口，默认在全部 30 个场景的内置固定种子上并行评测 `fcfs_baseline` 与 `rolling_heuristic`；
   - 通过 `KpiThresholds` 强制校验两项硬门槛：
     - 安全底线：所有被检策略 `reserve_violations == 0`，且重排决策时延 `latency_ms.<policy>.p95 <= 2000.0` ms；
     - 基线与原型对齐：`fcfs_baseline` 准时完成率 `>= 79.99%`；`rolling_heuristic` 全场景准时完成率 `>= 90.156%`、压力组（`stress`）准时完成率 `>= 80.74%`、平均逾期 `<= 2.199` 分钟、单位任务能耗 `<= 12.391` kWh；
   - 在 `batch_eval/__init__.py` 中通过 `TYPE_CHECKING` + `__getattr__` 延迟暴露门槛符号，避免 `python -m portev.batch_eval.gate` 运行时产生 `runpy` 模块预加载告警。

2. **GitHub Actions 独立作业（`.github/workflows/python.yml`）**：
   - 增加 `kpi_gate` 作业（运行 `uv run pytest apps/batch-eval/tests` 与 `uv run python -m portev.batch_eval.gate --workers 2`），不依赖 PostgreSQL 与前端栈即可独立完成全 30 场景回归卡点；任何一项违规均以退出码 `1` 失败，并在标准输出打印结构化 JSON 违规清单。

## 影响与验证

- 干净基线验证：`uv run python -m portev.batch_eval.gate --workers 2` 退出码 `0` 并在全部 30 个场景上测得 `rolling_heuristic` 准时率 `90.167%`（压力组 `80.75%`）、平均逾期 `2.194` 分钟、单位任务能耗 `12.386` kWh、零余量违规、重排时延 P95 `6.23` ms。
- 劣化拦截验证：`apps/batch-eval/tests/test_kpi_gate.py` 全部通过（含安全违规/准时率/逾期/能耗/时延拦截及子进程劣化注入退出码 `1`）；在独立 git 临时工作树中提交关闭 `rolling_heuristic` 逾期权重的人为劣化提交并执行 `uv run --no-sync python -m portev.batch_eval.gate --workers 2`，实测返回退出码 `1` 并检出三项回归（全场景准时率降至 `85.167%`、平均逾期升至 `2.873` 分钟、压力组准时率降至 `76.750%`）。
