# 0031. 强化学习环境封装、MAPPO 共享参数网络与安全推理接入

日期：2026-12-14
状态：已采纳

## 问题

第二阶段第十二项需要交付：

1. 基于 `SimEngine` 的 Gymnasium 环境封装（带填充与掩码，支持 10 车 / 40 任务 / 12 节点及变规模）；
2. 确定性可复现的 MAPPO 离线训练入口与模型登记（`rl_model` 表）；
3. 加载训练权重做确定性推理的 `rl_policy`，满足单步推理 `< 20 ms`、硬约束零违规，并接入 30 场景批量评估对比报告。

## 选择

1. **固定维度填充编码与候选特征掩码（`libs/rl/src/portev/rl/encoder.py`）**：
   - 将任意时刻的 `Observation` 按实体 ID 确定性排序后填充为 `OBS_DIM = 806` 维 float32 向量（最多 16 辆车×10、48 项待派任务×10、8 个充电位×8、6 维全局压力特征与 24 个路网节点×4），版本号记为 `portev.obs.v1` 并随 checkpoint 校验。
   - 动作空间不直接输出固定槽位组合（避免组合爆炸），而是先由内核 `ctx.preview` 枚举安全候选集（直达与顺路充电，上限 64 项）并提取 12 维候选特征，再由策略网络对候选打分。
2. **共享 MLP + Transformer 编码器 MAPPO（`libs/rl/src/portev/rl/mappo.py`）**：
   - 按路线图建议不引入在 Windows 上安装繁琐的 `torch-geometric`，采用共享参数 MLP + 轻量 `TransformerEncoder`（`d_model=32, nhead=4`）与集中式价值网络（Critic），全部模型参数控制在约 8 万以内，确保 CPU 单步推理在 1–3 ms 内完成。
   - Checkpoint 保存为 `.pt` 权重加 `.pt.json` 元数据伴随文件（含 `obs_schema_version`、网络配置与训练曲线），计算 SHA-256 哈希写入 `rl_model` 表；模型文件默认落在 `var/rl_models/`（已加入 `.gitignore`，不提交二进制大文件）。
3. **7 项 KPI 对齐奖励与安全护盾（`libs/rl/src/portev/rl/env.py`, `policy.py`）**：
   - 奖励函数严格对齐方案第二份 2.2.2 节的 7 项：加权逾期、充电排队、能耗、TOU 电费、低电量比例、班次末未完成任务与无效动作惩罚（另加准时完成正向奖励）。
   - 任何动作在训练环境与 `RlPolicyDispatcher` 推理中都必须经过 `ctx.preview` 校验；若模型选中无效或不可执行候选，立即回退到经校验的安全候选并记录无效惩罚，确保预留电量零违规。
4. **零 PyTorch 惰性代理与 API 隔离**：
   - 保持 `portev.charging` 与 `apps/api` 不导入 `torch`；
   - 新增 `libs/rl/src/portev/rl/lazy.py`（`LazyRlPolicyDispatcher`）并将 `libs/rl/src/portev/rl/__init__.py` 改为 PEP 562 `__getattr__` 惰性导出，`apps/worker/src/portev/worker/identity.py` 与 `apps/batch-eval/src/portev/batch_eval/runner.py` 仅导入 `portev.rl.lazy` 完成能力登记，确保 Worker 子进程启动与非 RL 批量评估不加载 PyTorch（严格遵守路线图规则 2），仅在实际选中 `rl_policy` 执行首次决策时才延迟加载模型。

## 理由

- 通过“内核 `ctx.preview` 安全候选生成 + 神经网络候选打分”的两阶段解耦，强化学习与启发式/CP-SAT 共用同一套物理仿真环境、安全约束和 KPI 口径，同时把单步前向推理耗时压到 2 ms 左右，稳定满足 `< 20 ms` 验收门槛。
- 在训练入口显式固定 `random` / `numpy` / `torch` 三套随机种子，避免参考项目 `MutiRLScheduler` 中 `reset(seed)` 丢弃种子的问题，实现同种子训练曲线逐项一致。

## 影响

- 新增 `libs/rl`（`encoder.py`、`env.py`、`mappo.py`、`policy.py`、`lazy.py`、`trainer.py`）、`apps/train`（`python -m portev.train`）与 `libs/persistence/src/portev/persistence/rl_models.py`。
- Worker 能力探测与批量评估 CLI 自动获得第五档策略 `rl_policy`，可与 `fcfs_baseline`、`rolling_heuristic`、`joint_rolling`、`cpsat_rolling` 同场配对评估。
- **验收证据**：
  - `libs/rl/tests/test_rl_env_and_mappo.py` 与 `apps/train/tests/test_train_cli.py` 覆盖 Gymnasium 环境种子复现、安全护盾、同种子 MAPPO 训练曲线与 ZIP 规范化 checkpoint SHA-256 逐字节一致、`rl_model` 数据库读写、单步推理 `< 20 ms`、零 PyTorch 子进程惰性加载与预演拒绝回退；
  - 30 场景五策略配对批量评估（`docs/数据集`，总耗时 106.56 s，五策略全部 0 预留电量违规）：
    - `fcfs_baseline`：总准时率 **80.000%**，平均逾期 **5.611 min**，单位能耗 **14.169 kWh**，压力组 **49.000%**，决策 P95 **1.52 ms**；
    - `rolling_heuristic`：总准时率 **90.167%**，平均逾期 **2.194 min**，单位能耗 **12.386 kWh**，压力组 **80.750%**，决策 P95 **9.67 ms**；
    - `joint_rolling`：总准时率 **89.583%**，平均逾期 **2.641 min**，单位能耗 **12.505 kWh**，压力组 **80.000%**，决策 P95 **387.39 ms**；
    - `cpsat_rolling`：总准时率 **91.333%**，平均逾期 **2.133 min**，单位能耗 **12.407 kWh**，压力组 **83.000%**，决策 P95 **51.02 ms**；
    - `rl_policy`（实验对比分支，短轮次烟雾训练权重）：总准时率 **27.417%**，平均逾期 **112.402 min**，单位能耗 **16.053 kWh**，压力组 **21.500%**，0 预留电量违规，决策 P95 **5.48 ms**（`< 20 ms` 门槛）。
  - 全仓验收 `bash infra/scripts/test.sh`：Python `2187 passed, 1 skipped`（分支覆盖率 `96.14%` ≥ 95% 门槛）、前端单测 `31 passed`、Playwright 端到端 `11 passed`；`uv run python -m portev.batch_eval.gate --workers 2` 通过（`passed: true, violations: []`）；`fcfs_baseline` 1,200 项任务与 `docs/数据集/baseline_task_results.csv` 逐任务 0 偏差。
