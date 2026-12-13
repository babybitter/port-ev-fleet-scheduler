# 契约

前后端、仿真进程与 API 之间传递的每一种数据，都先在这里写成 JSON Schema，再由脚本生成各语言的模型。Schema 是唯一的来源：生成的文件不要手工修改，改 Schema 然后重新生成。

## 目录

| 路径                            | 内容                                                       |
| ------------------------------- | ---------------------------------------------------------- |
| `schemas/<名称>.v<主版本>.json` | 契约本体。一个文件只有一个根模型，根模型的名字写在 `title` |
| `examples/`                     | 样例，与 Schema 同名。第二个样例在名字后面加 `--` 和用例名 |
| `events/catalog.v1.json`        | 事件目录：类别、主体、界面上的中文名                       |
| `events/catalog.v1.md`          | 由目录和事件 Schema 生成的可读版本                         |
| `openapi/openapi.json`          | API 当前提供的 OpenAPI 文档快照                            |
| `generate.py`                   | 生成脚本                                                   |

现有的十二份契约：

| 契约             | 根模型            | 用途                                                                     |
| ---------------- | ----------------- | ------------------------------------------------------------------------ |
| scenario         | `Scenario`        | 一次运行的完整输入，由 API 从主数据装配后交给仿真进程                    |
| config           | `ConfigVersion`   | 配置版本，按 `kind` 分为目标权重和求解设置两种                           |
| kpi-summary      | `KpiSummary`      | 一个运行在一个场景上的 KPI，字段与 `baseline_summary.csv` 对齐           |
| kpi-task-result  | `KpiTaskResult`   | 单个任务的结果，字段与 `baseline_task_results.csv` 对齐                  |
| charging-problem | `ChargingProblem` | 充电优化插件的输入                                                       |
| charging-plan    | `ChargingPlan`    | 充电优化插件的输出                                                       |
| sim-event        | `SimEvent`        | 事件，按 `type` 区分 33 种，见[事件目录 v1](events/catalog.v1.md)        |
| error            | `ErrorResponse`   | API 回答的每一个错误，`code` 是客户端据以行动的稳定错误码                |
| session          | `Session`         | 打开会话的应答：角色、CSRF 令牌、剩余秒数                                |
| session-request  | `SessionRequest`  | 打开会话的请求，可以不带管理员口令                                       |
| command-request  | `CommandRequest`  | 发给运行的命令：客户端生成的命令号、它看到的版本号、动作与参数           |
| command          | `Command`         | 命令的回执：排队中、已确认、被拒绝或失败，以及到达的版本号或被拒绝的原因 |

仿真进程的消息、WebSocket 帧和快照结构，在实现它们的任务里加进来，走同一套机制。命令的 `action` 是开放的：每接入一种动作，在这里说明它的参数。

## 修改一份契约

1. 改 `schemas/` 里的 Schema。改了字段就同步改 `examples/` 里的样例，样例是两边测试共用的。
2. 运行生成脚本，把列出的产物一起提交：

   ```bash
   uv run python contracts/generate.py
   ```

   ```
   contracts: wrote 2 of 31 generated files.
   ```

   写入的文件数取决于改动范围。脚本先写契约的产物，再导入 API 应用生成 OpenAPI 快照，所以路由的改动也会在这里体现。

3. 新增或删除一种事件时，还要改 `events/catalog.v1.json`，以及 `libs/contracts/src/portev/contracts/__init__.py` 里的 `SimEvent` 联合和导出。测试会拦住漏改的地方。

只检查不写入：

```bash
uv run python contracts/generate.py --check
```

```
contracts: 31 generated files are up to date.
```

产物与契约不一致时，脚本以退出码 1 结束，并列出缺失、过期或多余的文件。持续集成在每次提交上运行这条检查；提交钩子在改动 `contracts/`、API 路由或生成器版本时也会运行它。

## 产物在哪里

| 位置                                             | 语言       | 内容                                                     |
| ------------------------------------------------ | ---------- | -------------------------------------------------------- |
| `libs/contracts/src/portev/contracts/generated/` | Python     | 每份 Schema 一个模块，加事件目录                         |
| `web/src/shared/api/generated/`                  | TypeScript | 每份 Schema 一个文件，加事件目录、带类型的样例、API 类型 |

Python 侧从 `portev.contracts` 导入，例如 `Scenario`、`parse_event`；TypeScript 侧从 `web/src/shared/api/generated/` 导入，例如 `SimEvent`、`eventInfo`。

## 写 Schema 时的约定

- **鉴别联合写成“信封加收窄”**：先定义所有变体共有的字段，再让每个变体用 `allOf` 引用它，并把区分字段写成 `const`。生成脚本会把每个变体合并成独立的完整对象，再交给代码生成器。
- **枚举直接写在字段上**，不要为它单独建一个只有枚举的定义；**数组元素不带约束**。这两种写法会让模型生成器把类型包成一层 `RootModel`，序列化后的形状就变了。
- 不要给基本类型建定义再引用它，约束要写在字段上。
- 每个字段都写 `description`，它会进入生成的代码。

取舍的理由见[决策记录 0008](../docs/adr/0008-contract-layout-and-code-generation.md)。
