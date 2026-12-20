# 决策记录

方案文档没有写明的细节，或方案与实际情况冲突时，在这里记录最终选择。每份记录包含四部分：问题、选择、理由、影响。

| 编号                                                                      | 标题                                                           | 状态   |
| ------------------------------------------------------------------------- | -------------------------------------------------------------- | ------ |
| [0001](0001-typescript-pinned-to-the-6.0-line.md)                         | TypeScript 全仓统一到 6.0 线                                   | 已采纳 |
| [0002](0002-python-workspace-layout-and-dependency-policy.md)             | Python workspace 布局与依赖策略                                | 已采纳 |
| [0003](0003-node-lts-activated-through-fnm.md)                            | Node LTS 的版本管理用 fnm                                      | 已采纳 |
| [0004](0004-local-working-directories-stay-out-of-shared-ignore-files.md) | 本机私有目录不写入公开的忽略规则                               | 已采纳 |
| [0005](0005-license-the-project-under-apache-2.0.md)                      | 许可证采用 Apache-2.0                                          | 已采纳 |
| [0006](0006-port-reference-code-as-planned.md)                            | 参考项目的代码按方案移植                                       | 已采纳 |
| [0007](0007-container-stack-decisions.md)                                 | 容器栈的取舍                                                   | 已采纳 |
| [0008](0008-contract-layout-and-code-generation.md)                       | 契约的布局与代码生成                                           | 已采纳 |
| [0009](0009-master-data-tables-and-migrations.md)                         | 主数据表的建模与迁移                                           | 已采纳 |
| [0010](0010-data-packs-are-read-validated-and-imported.md)                | 数据包的读取、校验与导入                                       | 已采纳 |
| [0011](0011-runtime-decision-and-evaluation-tables.md)                    | 运行态、决策与评估表的建模与迁移                               | 已采纳 |
| [0012](0012-reference-results-are-stored-as-runs.md)                      | 基线结果入库为参考运行                                         | 已采纳 |
| [0013](0013-api-assembly-errors-session-and-csrf.md)                      | API 的装配、统一错误、会话与 CSRF                              | 已采纳 |
| [0014](0014-command-channel.md)                                           | 命令通道：幂等、版本与投递                                     | 已采纳 |
| [0015](0015-frontend-shell.md)                                            | 前端应用壳：页面、客户端与开发代理                             | 已采纳 |
| [0016](0016-domain-kernel.md)                                             | 领域内核：实体、单位、不变量与能量模型                         | 已采纳 |
| [0017](0017-test-foundation.md)                                           | 测试底座：一条命令、不变量测试、浏览器冒烟与覆盖率门槛         | 已采纳 |
| [0018](0018-simulation-kernel.md)                                         | 仿真内核：引擎、世界与策略的分工                               | 已采纳 |
| [0019](0019-fleet-state-machine.md)                                       | 车辆、任务与充电位的状态机                                     | 已采纳 |
| [0020](0020-fcfs-baseline-policy.md)                                      | 固定基线策略：开局排定的计划与按名字登记的策略                 | 已采纳 |
| [0021](0021-kpi-of-a-run.md)                                              | 一次运行的 KPI：从事件读出结果，按参考结果的口径算，写入两张表 | 已采纳 |
| [0022](0022-rolling-heuristic.md)                                         | 滚动启发式：原型的候选、打分与前视窗，搬进内核                 | 已采纳 |
| [0023](0023-worker-encapsulation-and-job-scheduler.md)                    | Worker 封装、进程池监管与异步作业调度                          | 已采纳 |
| [0024](0024-event-pipeline-and-websocket-hub.md)                          | 实时事件链路、WebSocket Hub 与回放端点                         | 已采纳 |
| [0025](0025-e-drive-storage-for-caches-packages-and-docker.md)            | 缓存、包安装与 Docker 数据统一放在 E 盘                        | 已采纳 |
| [0026](0026-disturbances-observations-and-committed-locks.md)             | 扰动注入、数据质量治理与快照续算锁定                           | 已采纳 |
| [0027](0027-batch-evaluation-cli-and-leased-jobs.md)                      | 批量评估 CLI、租约作业与配对对比报告                           | 已采纳 |
| [0028](0028-kpi-regression-gate-in-ci.md)                                 | KPI 回归门槛接入持续集成                                       | 已采纳 |
| [0029](0029-charging-plugins-and-rest-api.md)                             | 充电优化插件架构、MILP 求解适配与充电 REST 接口                | 已采纳 |
| [0030](0030-cpsat-charging-joint-and-cpsat-rolling.md)                    | CP-SAT 充电插件、回退链时间预算与联合滚动/CP-SAT 调度策略      | 已采纳 |
| [0031](0031-rl-gymnasium-env-mappo-and-inference-policy.md)               | 强化学习环境封装、MAPPO 训练与安全推理策略接入                 | 已采纳 |
| [0032](0032-world-store-and-websocket-event-sync.md)                      | 世界状态存储、纯函数事件归并器与 WebSocket 实时同步            | 已采纳 |
| [0033](0033-port-3d-scene-skeleton-and-chunking.md)                       | 三维港区场景骨架、几何合并与 Vite 分块懒加载                   | 已采纳 |
| [0034](0034-fleet-3d-interpolation-and-soc-atlas.md)                      | 集卡三维模型、`useFrame` 路径插值与实例化贴图图集 SOC 标牌     | 已采纳 |
| [0035](0035-replay-workbench-timebar-and-entity-inspection.md)            | 回放台、运行列表端点与实体 ECharts 检视抽屉                    | 已采纳 |
| [0036](0036-console-read-models-kpi-traceability-and-resource-gantt.md)   | 调度台只读模型 API、KPI 事件溯源与资源甘特视图                 | 已采纳 |
| [0037](0037-confirmation-flow-disturbance-injection-and-audit-trail.md)   | 确认流、扰动与数据质量注入面板及审计轨迹                       | 已采纳 |
| [0038](0038-immutable-charging-config-versions-and-csv.md)                | 不可变充电配置版本与 CSV 双重校验导入导出                      | 已采纳 |
| [0039](0039-tariff-editor-weight-presets-and-charging-playground.md)      | 分时电价编辑器、调度权重预设与在线试算面板                     | 已采纳 |
| [0040](0040-evaluation-lab-leased-jobs-and-phase3-signoff.md)             | 评估实验室、异步租约批量评估接口与第三阶段整体验收             | 已采纳 |
| [0041](0041-linux-ci-pipe-connection-cross-platform-fix.md)               | 远端 Linux CI 闭环与跨平台管道类型修复                         | 已采纳 |
| [0042](0042-full-target-kpi-acceptance-report.md)                         | 全目标 KPI 验收运行器与自动化报告生成                          | 已采纳 |
| [0043](0043-performance-concurrency-and-stability-verification.md)        | 性能、满载并发非阻塞与长时稳定性验证方案                       | 已采纳 |
| [0044](0044-production-compose-offline-bundle-and-backup-restore.md)      | 生产部署档、离线交付包与 PostgreSQL 备份恢复方案               | 已采纳 |
| [0045](0045-phase4-documentation-suite-and-final-acceptance.md)           | 第四阶段工程文档体系、可运行充电插件示例与全项目整体验收       | 已采纳 |
| [0046](0046-isolated-comparison-and-reproducible-reports.md)              | 独立对比服务与可复现评估                                       | 已采纳 |

约定：

- 文件名是 `编号-英文短名.md`，编号递增，不复用。
- 记录写清楚“为什么”，不重复方案里已有的内容。
- 一条决策被后来的决策取代时，旧记录保留，状态改为“已被 XXXX 取代”。
