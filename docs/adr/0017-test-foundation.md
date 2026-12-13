# 0017 测试底座：一条命令、不变量测试、浏览器冒烟与覆盖率门槛

- 状态：已采纳
- 日期：2026-12-13

## 问题

路线图要求测试底座有四样东西：临时 PostgreSQL 夹具、Hypothesis 不变量测试、Playwright 冒烟、覆盖率门槛；验收标准是“一条命令跑完含数据库的全部测试”。落地时有七处方案没有写明：

1. “一条命令”里有什么。数据库从哪来，容器栈要不要先起来，测的是不是眼前的代码。
2. 各处测试共用的东西放在哪里。数据库的夹具原来只在 `tests/conftest.py` 里，`apps/` 与 `libs/` 下的测试用不到。
3. 不变量测试测什么、测多少，与已有的单元测试是什么关系；要不要拿领域内核与数据库的约束对照。
4. 浏览器冒烟对着什么跑，用哪个浏览器，浏览器从哪里来。
5. 覆盖率的门槛定多少，量什么、不量什么，在哪里强制；一个没有被任何测试导入过的模块算不算。
6. 持续集成里怎么体现。
7. 不变量测试找出了内核的问题，改不改。

## 选择

1. **一条命令是 `pnpm test:all`**，即 `infra/scripts/test.sh`。它先按当前工作树构建镜像并启动容器栈，再依次运行三样：Python 的全部测试（带覆盖率门槛）、前端的单元测试（带覆盖率门槛）、前端的端到端测试。任何一样失败就停。临时数据库建在容器栈的 PostgreSQL 上。
2. **共用的夹具上移到仓库根的 `conftest.py`**：临时数据库、Hypothesis 的配置、数据集的夹具。数据集的读取与场景的拼装在 `tests/support/scenarios.py`。
3. **不变量测试在 `tests/test_invariants.py`**，全仓共用一个 Hypothesis 配置：每项 100 个例子，不设时限；`PORTEV_HYPOTHESIS_PROFILE=thorough` 换成每项 2,000 个。分两类：
   - 内核自己的承诺，18 项，不需要数据库：电量与 SOC 互为相反的换算；充电时长与充入电量互为相反的换算，电量越多越久、功率越大越快；`can_use` 与用完后的 SOC 说的是同一件事；`energy_to_reach` 不为负、充到为止；时间窗的重叠与覆盖；出发时刻不早于空闲、不迟到、也不无谓地早；执行估算保持时间的先后、能耗、余量与准时；由合规的数构成的实体都被接受，一个数越界就按规则名拒绝。
   - 内核与数据库对照，17 项，需要数据库：从数据集取一行，改一个数，交给两边。两边要么都接受，要么都拒绝；拒绝时内核报的规则名，就是数据库约束名去掉表名前缀。数据库对一行只报一个约束，所以另外逐条问它这一行破了哪些 CHECK（`tests/support/schema.py` 的 `checks_broken`）。
4. **浏览器冒烟对着容器栈跑**，页面与 API 都是 nginx 后面的那一份。浏览器只用 Playwright 自己下载的那一个（Chromium），不用机器上装的。`web/playwright.config.ts` 默认本机容器栈的地址，`test.sh` 与持续集成设置 `PORTEV_STACK_URL`。用例只认页面上看得见的文字，不从应用里导入任何东西。
5. **覆盖率门槛**：Python 量 `apps/`、`libs/` 下除测试以外的全部代码，分支覆盖不低于 95%；前端量 `src/` 下手写的代码，语句、函数、行不低于 90%，分支不低于 85%，不量测试、从契约生成的文件和 `main.tsx`。门槛只在一条命令和持续集成里强制（`pytest --cov`、`pnpm test:coverage`），不写进 `addopts`。
6. **持续集成**：`python` 流水线原来的 `stack` 作业换成 `all` 作业，在干净的机器上运行这条命令；`web` 流水线的作业运行带覆盖率的单元测试。只连 PostgreSQL、不启动容器栈的 `test` 作业保留。
7. **内核跟着改了两处**，见“影响”。

## 理由

- **栈要从工作树构建。** 否则经 HTTP 和浏览器跑的测试测的是上一次构建的镜像，改了代码也不会失败。`up.sh` 本来就是有改动才重建，没改动时只多花十几秒。
- **门槛只在一种设置下有意义。** 没有 PostgreSQL 时数据库测试按设计跳过，覆盖率必然不到门槛；只跑一个模块的运行本来就不该覆盖全仓。把门槛写进 `addopts`，这两种正常的运行都会失败。
- **没有被导入过的模块也要算。** 一开始把 `source` 写成包名 `portev`，覆盖率只统计被导入过的文件：只跑一个模块也能得到 94%，门槛形同虚设。改成按目录统计，并打开 `include_namespace_packages`（各包在 `apps/<名称>/src` 与 `libs/<名称>/src` 下，这些目录自己不是包），同一个运行的数字是 47%，门槛如预期失败。
- **95% 与 90/85%。** Python 全量实测 96.97%，剩下的是命令行参数解析的错误分支、导入校验里少走的分支。前端实测语句 96.33%、分支 89.85%。门槛定在实测下面一点：新代码不带测试就会跌破，跌破就得有意识地做决定，而不是悄悄滑下去。不要求 100%，那会为了凑数写没有价值的测试。
- **对照数据库。** “一条规则只有一个名字”（0016）原来靠两份各自穷举的测试来保证。对照测试直接证明两件事：两边拒绝的是同一批行，名字一一对应。它还查清了 NaN：PostgreSQL 把 NaN 排在所有数之上，“不小于 0”放行，“晚于”在 NaN 是后者时放行、是前者时拦住，“介于 0 与 100 之间”拦住。任务、车辆、充电位的 16 个数字列里，有 10 个是数据库放行而内核拒绝的，单独写成一条测试固定下来。导入时的校验同样拒绝非有限数，所以这样的行进不了库。
- **浏览器只用一个。** 换一台机器换一个浏览器，冒烟的结果就不可比。Playwright 1.66 在 Windows 上下载的是 Chrome for Testing（314 MiB）和它的无头外壳（126 MiB），装好后约 979 MB。
- **不变量测试找出的问题当场修。** 单元测试用的是算例和基线里的数，都合乎常理；Hypothesis 给的数没有这种善意。满电的问题先由每项 100 个例子的常规运行碰到；修过一处之后，每项 2,000 个例子的搜索又找到了通往同一处拒绝的另一条路。两处都修好之后，每项 2,000 个例子、八个种子的搜索全部通过。

## 影响

- **内核改了两处**，是对 0016 第 5、9 条的补充：
  - **满电就是容量。** 原来按“容量 × 100 ÷ 100”算，对不少容量会多出最后一位：50.013 千瓦时的电池算出 50.013000000000005，再换算回 SOC 是 100.00000000000003，于是“充到 100%”被 `soc_range` 拒绝。在 50 到 300 千瓦时之间按千分之一逐个看，前 58 个容量里就有 12 个如此；100% 以下的电量没有这个问题。现在 `soc_to_kwh(100)` 直接给出容量，其他电量的算法不变，与原型的运算顺序一致。基线里的 SOC 从不到 100%，逐行核对的结果不受影响。
  - **充到已经持有的电量，车不变。** 原来 `charged_to` 交进一个更低的电量，会把电池“充”到更低。现在不高于当前电量的水平让车辆保持原样，只更新空闲时刻；高于容量的仍然拒绝。
  - 一条使用上的规则，写进了 `energy_to_reach` 的说明：要把车充到某个电量，交给 `charged_to` 的是**那个电量对应的能量**（`vehicle.soc_kwh_at(电量)`），不要把 `energy_to_reach` 的结果加到当前电量上。两者相差一个舍入，在满电处这个舍入超出了电池的容量。原型也是按“充到哪个能量水平”来算的。
- 临时数据库建在容器栈的 PostgreSQL 上。`PORTEV_TEST_DATABASE_URL` 由 `test.sh` 给出；显式给出的地址必须可用，连不上就失败而不是跳过。
- Hypothesis 把失败的例子记在 `.hypothesis/` 里（已在忽略规则里），下一次先重试它们。
- 前端多一个开发依赖 `@vitest/coverage-v8`，与 vitest 同版本。
- 本机下载浏览器时，官方地址最终指向 Google 的存储，这个网络下只有约 44 KB/s，314 MiB 要两个小时。把 `PLAYWRIGHT_CHROMIUM_DOWNLOAD_HOST` 指向项目 `.npmrc` 已经在用的 npm 镜像后几分钟装完。两个压缩包的大小与 MD5 都与 Google 官方对象逐项核对一致：`chrome-win64.zip` 329,271,858 字节，`chrome-headless-shell-win64.zip` 132,248,409 字节。镜像是个第三方，只在这台机器上用了这一次；仓库里的配置仍指向官方地址。
- 本机构建前端镜像时，镜像里的 `pnpm install` 实际从 `registry.npmjs.org` 取包，这个网络下超时。按 `.env.example` 的说明，在本机的 `.env`（不入库）里把 `PORTEV_NPM_REGISTRY` 指向同一个镜像。
- `bash infra/scripts/bootstrap.sh` 现在也下载端到端测试的浏览器，新检出仓库跑完它就能跑一条命令。

## 验收证据（2026-12-13，开发机）

- **一条命令**：`pnpm test:all` 跑了两遍，结果相同，退出码都是 0。镜像没有改动的那遍 3 分 17 秒；前端镜像因依赖变化重建的那遍 3 分 48 秒。日志依次是 `[test] stack at http://127.0.0.1:8080`、`976 passed, 1 skipped` 与 `Required test coverage of 95.0% reached. Total coverage: 96.97%`、前端单元测试 `31 passed`、端到端 `11 passed`、`[test] every test passed`。
- **三种设置下的全量**：没有 PostgreSQL 时 `uv run pytest` 是 `546 passed, 431 skipped`（把容器栈停掉后实测）；容器栈运行而没有设置 `PORTEV_STACK_URL` 时 `961 passed, 16 skipped`；一条命令里 `976 passed, 1 skipped`，只剩检查文件权限位的那 1 项在 Windows 上跳过。
- **不变量测试**：`uv run pytest tests/test_invariants.py` 是 `35 passed`，与数据库对照的那一项 100 个例子约 1.2 秒。`PORTEV_HYPOTHESIS_PROFILE=thorough` 把每项换成 2,000 个例子，种子 0 至 7 各跑一遍，全部通过。
- **内核的两处修正**：新加的单元测试 `test_a_battery_is_full_at_exactly_its_capacity_whatever_its_capacity` 在修正前的代码上失败（`assert 50.013000000000005 == 50.013`），修正后通过；`uv run pytest libs/domain` 是 `238 passed`，对固定基线 1,200 行的逐行核对不变。
- **覆盖率**：Python 全量 3,544 条语句、588 个分支，分支覆盖 96.97%，66 个源文件全部在报告里；最低的是命令行入口 `persistence/__main__.py`（74%）。前端语句 96.33%、分支 89.85%、函数 96.07%、行 96.19%。
- **门槛会失败**：只跑 `tests/test_invariants.py` 并带 `--cov`，得到 `FAIL Required test coverage of 95.0% not reached. Total coverage: 47.48%`；把前端的行覆盖门槛在命令行上临时提到 100%，得到 `ERROR: Coverage for lines (96.19%) does not meet global threshold (100%)`。
- **端到端**：`pnpm test:e2e` 用锁定版本的浏览器（Chrome for Testing 160.0.8195.19）是 `11 passed (9.0s)`。浏览器没有装好的时候，一条命令在构建镜像之前就停下，并给出下载的命令。
- **NaN**：16 个数字列各试一遍。数据库放行的是 10 个：任务的 `deadline_min` 与 5 个度量列、车辆的电池容量与空载单耗、充电位的功率与 `available_to_min`；拦住的是任务的 `release_min`、车辆的 4 个 SOC 列、充电位的 `available_from_min`。内核 16 个都拒绝，规则名与同一个列上负数被拒绝时相同。
- **静态检查**：`uv run ruff format --check .`、`uv run ruff check .`、`uv run pyright`、`pnpm format:check`、`pnpm lint`、`pnpm typecheck`、`pnpm build` 无错误。
- 写下这些证据的时候，这些提交还没有推送，持续集成的 `all` 作业没有在 GitHub 上运行过。推送之后的结果见下面的补充。

## 补充：持续集成在推送后找出的问题（2026-12-13）

推送之后两条流水线运行了四次：前三次每次留下一处问题，第四次全部通过。另有一处是开着系统代理跑一条命令时在本机遇到的，一并记在这里。

- **第一次运行**（提交 `6d40f02`）：`python` 的四个作业都在解析 action 时停下——`astral-sh/setup-uv` 从第 8 版起不再提供随大版本移动的标签，`@v10` 不存在；`web` 作业在 `pnpm/action-setup@v6` 的自安装一步以退出码 1 结束。提交 `6af476e` 把 action 固定到一个发布版本（v10.4.2），并像前端镜像那样用 npm 安装 `package.json` 指定版本的 pnpm。
- **第二次运行**（提交 `6af476e`）：`web` 通过；`python` 的 `static`、`contracts` 通过，`test` 与 `all` 在 pytest 里失败。作业的日志要登录才能读，所以在本机复现：起一个与 API 镜像同基底的 `python:3.12-slim-bookworm` 容器，放进提交的树和 uv 0.11.7，连容器栈的 PostgreSQL 跑全量。两项失败，其中一项是那个镜像缺 `libatomic1`（pyright 自带的 node 要用），装上就通过，与项目无关；另一项是代码的缺陷，见下面第 1 条。
- **第三次运行**（提交 `060662d`）：`web` 通过，38 秒；`python` 的 `static`、`contracts`、`test` 通过，`all` 作业仍在同一步失败，用时与前一次几乎相同（118 秒对 119 秒），所以它与前两处无关。作业的日志依旧读不到，改为在本机复现“没有人用过的机器”：用同一批镜像另起一套全新的容器栈（另一个 Compose 项目，空的数据卷），对着它跑冒烟测试。十六项里一项失败，见下面第 3 条。

三处修正：

1. **管理员口令读不了的时候。** `AdminCode` 比对口令之前先读保存口令的文件。原来只把“文件不存在”和“内容无法解码”当作没有保存过口令，其他读取错误没有处理，客户端得到的是“服务器失败”的笼统答复，而不是指出文件的那一句。状态目录被一个文件占着时，Windows 把读取报成“文件不存在”，Linux 报的是另一种错误，所以在开发机上一直通过，到 Linux 上才失败。现在读取失败一律当作没有保存过口令，随后保存新口令时再失败一次，由保存那一步说出位置。测试多了一种情形：保存口令的位置是一个目录，两个系统对它的报告相同。
2. **冒烟测试与本机的代理。** 冒烟测试的 HTTP 客户端沿用客户端库的默认行为，读取机器上设置的代理。Windows 的系统代理开着时，两项故意带着别的主机名的请求被交给代理，代理答 502，请求根本没到容器栈；系统代理关着时一切正常，所以之前没有发现。这一处不是持续集成报出来的（它的机器没有代理），是开着代理跑一条命令时遇到的，一并修正：冒烟测试的客户端直连容器栈，并多一项测试——在本机设一个什么都答 502 的代理，证明它不在测试与容器栈之间。
3. **一条命令在干净的机器上。** 冒烟测试有一项经 API 向容器栈自己的数据库发一条命令。API 启动时不迁移数据库，所以全新的栈里没有表。在开发机上，这条命令一直对着已经迁移过、导入过的开发库运行，从没碰到过；持续集成的 `all` 作业是它第一次在没有人用过的机器上运行。现在一条命令在启动容器栈之后，先把栈自己的数据库迁移到最新版本（已经迁移过的什么都不变），再跑测试。README 的最小示例里，迁移也挪到了自检之前：自检里有一项要向数据库发一条命令，对着没有迁移过的库，它同样得到 500。只启动容器栈来使用的人，仍然自己迁移。

**验收证据**

- Linux 容器里跑全量：修正前 `2 failed, 960 passed, 15 skipped`；修正后（装了 `libatomic1`）`963 passed, 15 skipped`。那时还没有第 2 处修正新增的那项冒烟测试。
- 开发机，系统代理开着：没有 PostgreSQL 时 `547 passed, 432 skipped`；容器栈运行而没有设置 `PORTEV_STACK_URL` 时 `962 passed, 17 skipped`；一条命令 `978 passed, 1 skipped`，分支覆盖 96.97%，前端单元测试 `31 passed`，端到端 `11 passed`，退出码 0。第 2 处修正之前、代理开着的同一条命令是 `2 failed, 975 passed`，失败的正是那两项冒烟测试。
- 新增的两项测试在修正前都失败：`test_a_code_that_cannot_be_kept_says_where_it_failed[the kept file is a directory]` 在 Windows 上是未处理的 `PermissionError`；把 `trust_env=False` 去掉后，`test_a_proxy_set_for_the_machine_stands_nowhere_between_the_tests_and_the_stack` 是 `assert 502 == 200`。
- 全新的容器栈上：第 3 处修正之前，`uv run pytest tests/test_stack_smoke.py` 是 `1 failed, 15 passed`，失败的是 `test_a_command_reaches_the_api_through_its_session_and_token`（`assert 500 == 404`）。
- 第 3 处修正之后，在同样全新的栈上从头跑完一条命令：数据库的起点是 `base`，迁移那一步输出 `[migrate] portev is at 0002`；`978 passed, 1 skipped`，分支覆盖 96.97%；前端单元测试 `31 passed`；端到端 `11 passed (6.9s)`；`[test] every test passed`，退出码 0。开发栈上（数据库早已迁移）同一条命令也是 `978 passed, 1 skipped`，退出码 0。
- README 最小示例的第 3 到第 6 步，在另一套全新的栈上逐条照着跑了一遍（端口换成 8081 与 5433）：第 3 步输出 `[migrate] portev is at 0002`；第 4 步的自检是 `16 passed`；第 5 步打开会话与被拒绝的请求，输出与 README 的同形；第 6 步写入 8,640 行，抽样核对的 100 行全部相符。
- 持续集成的第四次运行（提交 `a6383c2`），两条流水线全部通过：`python`（[运行 49108141629](https://github.com/babybitter/port-ev-fleet-scheduler/actions/runs/49108141629)）的四个作业是 `lint, typecheck and the pure kernel` 30 秒、`generated code matches the contracts` 39 秒、`tests against PostgreSQL 17` 60 秒（其中 pytest 27 秒）、`every test in one command, with both coverage floors` 142 秒（其中一条命令 99 秒）；`web`（[运行 49108141656](https://github.com/babybitter/port-ev-fleet-scheduler/actions/runs/49108141656)）33 秒。这是 `all` 作业第一次通过，也是一条命令第一次在没有人用过的机器上从头跑完。作业的日志仍然没有读到，各步的结论与耗时来自 GitHub 的接口。
