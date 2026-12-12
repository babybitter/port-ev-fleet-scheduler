# 0012 基线结果入库为参考运行

- 状态：已采纳
- 日期：2026-12-13

## 问题

0010 把导入分成两步：9 个主数据文件的 7,410 行先入库，两个基线结果文件的 1,230 行等运行表和 KPI 表建好之后再入库。表已经在 0011 里建好。落地时有七处方案没有写明，或与实际情况不符：

1. 基线结果的每一行都要挂到一次运行上。这次运行的编号、策略名、算法版本、种子、状态各取什么。
2. 汇总文件里的 `baseline_policy`、`seed`、`load_regime`，在 `kpi_result` 里没有对应的列。
3. 两个结果文件的行要不要校验，校验什么。
4. 结果文件是不是每个数据包都必须有。
5. 重新导入时，场景行已经被运行引用。按 0010 的做法先删场景行再插入，会被外键拒绝。
6. 数据集没有的度量（能耗成本、峰值充电功率、车辆利用率、重排时延等）写什么。
7. 逐任务结果里的 `on_time` 在文件里写作 0 和 1。

## 选择

1. **每个场景一条参考运行。** 编号是 `场景号-BASELINE`，例如 `S001-BASELINE`。`policy_id` 是 `fcfs_baseline`；`algorithm_version` 是汇总文件 `baseline_policy` 一栏的原文；种子取汇总文件的 `seed`；状态是 `finished`，仿真时间停在场景的班次长度；`input_hash` 是包哈希；`code_fingerprint` 是 `data-pack`，表示结果不是本系统的代码算出来的。没有父运行，没有配置版本。
2. **这三列不写进 KPI 表。** `seed` 和 `baseline_policy` 写到运行表对应的列上；`load_regime` 在场景表上，只拿来核对。
3. **校验四条规则。** 结果引用的场景和任务必须存在（`result-reference`）；同一任务、同一场景不能出现两次（`result-duplicate`）；有逐任务结果就必须有汇总行（`result-summary`）；汇总的 `task_count`、`on_time_tasks`、`seed`、`load_regime` 必须与逐任务结果和场景表一致（`result-consistent`）。
4. **结果文件不是必需的。** 没有结果文件的数据包照常导入主数据。导入替换包里点名的场景名下的全部数据，参考运行也在其中，所以这样的包导入之后没有参考运行。
5. **场景行原地更新**（按主键 upsert），属于场景的其余行照旧先删后插。
6. **数据集没有的度量留空**，不写 0。
7. **`on_time` 读成布尔值**：`1` 为真，`0` 为假，其余的写法报错。

## 理由

- **参考运行是一次“只有结果、没有过程”的运行。** 路线图里的质量门禁和评估都要拿新策略与固定基线比，基线必须是库里一次可以按编号找到的运行。数据集只给了两张结果表，所以这次运行除了 KPI 什么都不带：没有事件，没有车辆和任务状态，没有计划和决策。回放和三维监控对它没有东西可放，这是数据集决定的。
- **两个名字各归其位。** “调研与基线”的策略梯子把固定基线叫 `fcfs_baseline`；数据集用一句话描述同一个策略。运行表正好有 `policy_id` 和 `algorithm_version` 两列，前者放梯子里的名字，后者放数据集的原话，评估按前者配对，追溯按后者。
- **`code_fingerprint` 如实说“不是本系统算的”。** 这一列的本意是记下算出结果的是哪一份代码。给参考结果写任何一个版本号，都会让人以为可以拿这个版本重算出来。
- **只校验数据包自己内部的一致性。** KPI 表的约束只看一行。逐任务结果引用了不存在的任务、汇总与明细对不上，是包内部对不上，导入时发现比评估时发现便宜。这些规则不去判断基线算得对不对：准时率、逾期时间是否与逐任务结果吻合，留给评估去比。每条规则都有一条让它被违反的用例，并有一条断言核对规则与用例两个集合相等，做法与 0010 相同。
- **汇总行不可省。** 参考运行的种子和策略名只有汇总文件给。只有逐任务结果的包造不出参考运行，所以这种包被拒绝，并说明缺的是什么。
- **场景行原地更新，是因为它已经被引用。** 0011 定了运行和评估试验引用场景时拒绝删除。重新导入时如果先删场景行，任何被运行引用过的场景都会让导入失败；而导入的全部意义就是让库里的场景与数据包一致。场景行按主键更新，库里的行还是同一行，引用不断；行里的内容以数据包为准。
- **留空而不是写 0。** 基线没有测过成本、峰值功率这些量。写 0 会被读成“成本为零”“峰值功率为零”，是错的；留空在报表里显示为没有数据。
- **0 和 1 必须转成布尔值**，否则 `on_time` 列的类型对不上，文本列又会让“准时”变成一个要解释的字符串。只接受这两种写法，别的写法说明文件不是这个格式。

## 影响

- 数据集 11 个 CSV、8,640 行全部入库：主数据 7,410 行，30 条参考运行，30 行班次 KPI，1,200 行逐任务结果。0010 留下的第二步就此完成。
- 参考运行的编号规则固定为 `场景号-BASELINE`。评估按这个规则找到与一次运行对比的基线。
- `kpi_result.scope` 现在只有 `shift` 一个取值，参考运行的 KPI 都在这一档。
- 参考运行没有事件，所以不受“记过事件的运行不能删除”的影响（0011），重新导入时可以整条替换。
- 以后评估批次写 `kpi_result` 时，由本系统补上数据集没有的八个度量；参考运行的那几列保持为空。
- 导入不再删除场景行。0010 第 5 条“这些场景名下的数据随之替换”仍然成立，只是场景行本身改为更新。
- 增加一条结果规则时，要在 `libs/persistence/tests/test_pack.py` 的 `RULES` 里加一条让它被违反的用例，否则集合相等的断言失败。

## 验收证据（2026-12-13，开发机，PostgreSQL 17.12）

- `uv run python -m portev.persistence import --check`：`no problems in 8,640 rows; nothing was written`。
- `uv run python -m portev.persistence import` 对开发库执行（库里已有按旧办法导入的 30 个场景）：`8,640 rows written: 30 scenarios, 11 tables, 30 reference runs, 90 charging stations derived`。库里 `scenario` 30 行、`sim_run` 30 行、`kpi_result` 30 行、`kpi_task_result` 1,200 行。
- `uv run python -m portev.persistence verify`：`8,640 rows from the files, 30 reference runs and 90 charging stations compared with the database, field by field: all match`。
- `uv run python -m portev.persistence verify --sample 100`：`100 of 8,640 rows compared, evenly spread over the tables, and 30 reference runs and 90 charging stations: all match the database`。测试里另有一段不经过导入代码的比较，对这 100 行逐字段核对，结果文件的行按 `场景号-BASELINE` 找到。
- 库里的基线按负荷分组：normal 97.75%，peak 93.25%，stress 49.00%，平均 80.00%，与 README 和“调研与基线”的数字一致。
- 反向验证：把一行逐任务结果的逾期时间改成 9.0，`verify` 报出 `baseline_task_results S001-BASELINE/S001-T003: tardiness_min is 9.0 in the database, 0.0 in the pack`，重新导入后核对通过。把一条汇总的准时任务数改成 1，导入报 `result-consistent`，一行都没写。
- 引用保持：库里有一条用户运行和一条评估试验引用场景 S001 时，重新导入成功，两行引用都还在，核对通过。
- `uv run pytest libs/persistence/tests/test_pack.py`：`87 passed`。`uv run pytest tests/test_import.py`：`20 passed`。
- `uv run pytest`：`507 passed, 8 skipped`；启动容器栈并设置 `PORTEV_STACK_URL`：`515 passed`；停掉本地数据库：`154 passed, 361 skipped`。
