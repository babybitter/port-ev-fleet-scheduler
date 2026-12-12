# 0008 契约的布局与代码生成

- 状态：已采纳
- 日期：2026-12-13

## 问题

方案规定跨边界的数据一律是 `contracts/` 下版本化的 JSON Schema，由它生成 Pydantic 模型、TypeScript 类型和 OpenAPI；验收要求持续集成拦住“改了 Schema 没重新生成”的提交，并且前后端类型一致。落地时有十处方案没有写明，或与实际情况冲突：

1. 契约目录怎么组织，一份 Schema 以什么为粒度，发布到哪里。
2. 用哪些生成器，生成的文件归谁维护。
3. 事件按 `type`、配置按 `kind` 区分的联合类型怎么写。把“信封加收窄”的写法直接交给生成器，Python 侧得到继承结构，类型检查报 286 个错。
4. 生成器把带约束的数组元素、以及引用枚举定义的字段，包成 `RootModel` 类，序列化后的形状变成 `{"root": ...}`，与 Schema 不符。
5. 逾期均值的名字：方案的 KPI 表和原型都叫 `mean_tardiness_min`，基线 CSV 的同义列叫 `mean_tardiness_min_all_completed`。
6. 任务状态：数据字典列了两种，原型的代码里有第三种 `completed_after_shift`。
7. 哪些契约现在就建，哪些等实现它们的任务时再建。
8. 事件目录和事件 Schema 是两份手工维护的文件，靠什么保证一致。
9. TypeScript 导入 JSON 文件时把字符串放宽成 `string`，联合类型无从在编译期核对。
10. `ChargingProblem` 里 `base_load_kw` 的元素带 `minimum: 0`，触发了第 4 条。

## 选择

1. **布局与粒度**。`contracts/schemas/<名称>.v<主版本>.json`，一个文件只有一个根模型，根模型的名字写在 `title`。`$id` 是仓库 `main` 分支上的 raw 地址。样例放在 `contracts/examples/`，与 Schema 同名；同一份 Schema 的第二个样例在名字后面加 `--` 和用例名。事件目录是 `contracts/events/catalog.v1.json`，OpenAPI 快照是 `contracts/openapi/openapi.json`。生成脚本是 `contracts/generate.py`。
2. **生成器全部精确固定版本**：`datamodel-code-generator` 0.111.0 生成 Pydantic 模型，`json-schema-to-typescript` 16.0.0 生成领域类型，`openapi-typescript` 7.13.0 生成 API 类型。产物写在 `libs/contracts/src/portev/contracts/generated/` 和 `web/src/shared/api/generated/`，这两个目录归生成器独占。
3. **Schema 保持“信封加收窄”的写法**，由生成脚本在交给两个代码生成器之前把每个变体合并成独立的完整对象。合并后的对象接受的实例与原写法完全相同。
4. **枚举在使用处直接写出来**，不引用只有枚举的定义；数组元素不带约束。
5. **KPI 字段用方案的名字** `mean_tardiness_min`，在字段说明里注明它对应基线 CSV 的哪一列。任务状态按三种定义。
6. **现在建立七份 Schema**：`scenario.v1`、`config.v1`、`kpi-summary.v1`、`kpi-task-result.v1`、`charging-problem.v1`、`charging-plan.v1`、`sim-event.v1`，加上事件目录。Worker 的消息、WebSocket 帧、快照结构，推迟到实现它们的任务。
7. **一致性由生成器校验**：事件目录必须与事件 Schema 的变体一一对应、顺序相同、载荷定义名相同，否则生成失败。持续集成运行 `contracts/generate.py --check`，提交钩子在改动相关文件时也运行它。
8. **样例在前端的编译期核对**：生成器把样例文件原样嵌进 `examples.ts`，写成 `as const satisfies <契约类型>`。
9. **对外公开的 `SimEvent` 和 `ConfigVersion`** 是 `portev.contracts` 里手写的鉴别联合（`Field(discriminator=...)`），由测试保证它覆盖全部事件类。
10. **去掉 `base_load_kw` 元素上的 `minimum: 0`**，字段说明里写明原因。

## 理由

- **一个文件一个根模型**，是为了让三样东西靠文件名就能对应起来：Schema、它的样例、生成的模块。落地时它就起了作用：配置样例被写成数组，生成器校验样例时当场拦下；KPI 把汇总和单任务结果塞进了一份 Schema，按这条规则拆成了 `kpi-summary` 和 `kpi-task-result` 两份。
- **合并变体而不是改 Schema 的写法**。对外的 Schema 用惯用的 `allOf` 表达“具有信封的全部字段，并把 `type` 和 `payload` 收窄”，语义准确，任何 JSON Schema 校验器都能用。代码生成器把它变成“子类收窄父类的可变字段”，Pyright 判为类型错误（70 处），这在类型上是对的：这样的对象可以被赋成不合法的值。合并成独立对象后，Python 得到扁平模型，TypeScript 得到扁平接口，两边都按 `type` 收窄，没有继承也没有索引签名。
- **`--use-annotated`** 让约束写成 `Annotated[int, Field(ge=0)]`。默认写法 `conint(ge=0)` 是类型标注位置上的函数调用，Pyright 报 216 处“类型表达式里不允许调用”。
- **不引用纯枚举定义、数组元素不带约束**，是因为 0.111.0 在这两种情形下一定生成 `RootModel` 包装，试过的全部选项组合（含 `--collapse-root-models`、`--field-constraints`）都避不开。去掉 `base_load_kw` 元素的约束是唯一一处与方案原文的语义差异，它是可选字段，目前没有消费方。发布的 Schema 与生成的模型因此保持一致，不存在“Schema 有约束、模型不检查”的暗差。
- **`mean_tardiness_min` 用方案的名字**。方案说“口径与 `baseline_summary.csv` 的列名对齐”，但方案自己的 KPI 表、评估报告示例和原型代码用的都是 `mean_tardiness_min`，定义也一致（全部任务取均值，未分配按班次末计）。CSV 那一列是数据集导出时的命名。契约里只保留一个指标，比对基线时按说明里的对应关系换名，不重复造两个几乎相同的字段。
- **任务状态取并集**。`completed_after_shift` 只存在于原型代码里，但固定基线是从原型移植的，契约收不下它会直接卡住基线复现。
- **样例只有一份，两边共用**。同一批样例文件在 Python 侧过 JSON Schema 校验和 Pydantic 解析并做往返，在 TypeScript 侧过编译期类型检查。TypeScript 对导入的 JSON 保留不了字面量类型，`satisfies` 形同虚设，所以改由生成器把样例嵌成对象字面量。手改生成的样例模块（把数值改成字符串、加一个多余字段），`tsc` 分别报 TS2322 和 TS2353。
- **目录和 Schema 都保留**。目录承载 Schema 表达不了的东西：类别、`entity` 是哪一种标识、界面上的中文名。与其让目录由 Schema 生成，不如两份都手写、由生成器校验，读起来更直接。

## 影响

- 改动 `contracts/` 下的任何文件、`apps/api` 的路由、或三个生成器的版本之后，必须运行 `uv run python contracts/generate.py` 并把产物一起提交，否则持续集成的 `contracts` 任务失败。检查同时报告缺失、过期和多余的文件，所以生成目录里不能放任何手写的东西。
- 生成目录里的 Python 代码豁免行长度限制（`pyproject.toml` 的 `per-file-ignores`），因为 Schema 的说明会原样进入代码；其余 Ruff 规则和 Pyright 照常检查。
- Python 侧从 `portev.contracts` 导入根模型和构成它们的类；两份充电 Schema 保留方案里的短名字（`Vehicle`、`Station`、`Charger`），与场景的同名类冲突，所以只导出根模型，其余通过 `portev.contracts.generated.charging_problem_v1` 这样的模块访问。
- 提交钩子里的契约检查用 `language: system`，需要提交时 `uv` 和固定版本的 Node 都在 `PATH` 上。
- 方案里的 `ChargingProblem` 与本契约有一处差异：`base_load_kw` 的元素不再要求非负。
- 以后每新增一种事件，要改三处：事件 Schema、事件目录、`portev/contracts/__init__.py` 里的联合与导出。测试会拦住漏改的后两处。

## 验收证据（2026-12-13，开发机）

- `uv run python contracts/generate.py --check`：`contracts: 21 generated files are up to date.`，退出码 0。
- 反向验证，四种情况都以退出码 1 或编译错误失败：
  - 改了 `scenario.v1.json` 的说明、不重新生成：列出 `scenario_v1.py` 和 `scenario.v1.ts` 过期。
  - 把 API 的版本号从 0.1.0 改成 0.2.0：列出 `openapi.json` 过期。
  - 在生成的 Python 目录里放一个手写文件：报告 `unexpected`。
  - 手改生成的样例模块：`tsc` 报 TS2322（类型不符）和 TS2353（多余字段）。
- `uv run pytest`：66 项通过、8 项跳过，其中契约测试 46 项。数据集 11 张表的列名与契约字段逐一对应，8,640 行数据加 1,230 行基线结果全部通过校验。
- `pnpm typecheck`、`pnpm lint`、`pnpm test`（7 项）、`pnpm build` 通过；`uv run pyright` 0 个错误。
- 与方案文档逐字比对：两份充电 Schema 只有 `$id`、顶层说明和 `base_load_kw` 那一处元素约束不同。
