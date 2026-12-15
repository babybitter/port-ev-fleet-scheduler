# 运维部署与评审体验操作手册

本手册面向两类读者：

1. **首次接触项目的开发者 / 运维人员**：30 分钟内从零跑通系统、生产加固部署、离线断网交付与数据库备份恢复；
2. **赛事现场评审与体验者**：90 秒独立体验引导与 5 人可用性记录表模板（对应《调研与基线》第 7 节 `KPI-08`）。

---

## 第一部分：30 分钟新人从零跑通指南

### 前置环境（约 5 分钟）

- Git、Docker Desktop（确保 `docker info` 正常）
- Windows 如需自定义工具链缓存目录到非系统盘（例如 E 盘），先按根 `README.md` 的目录表设置 `UV_CACHE_DIR`、`UV_PYTHON_INSTALL_DIR`、`FNM_DIR`、`PNPM_CONFIG_STORE_DIR`、`PLAYWRIGHT_BROWSERS_PATH`、`PORTEV_STATE_DIR`。

### 步骤 1：安装依赖与提交钩子（约 5 分钟）

```bash
git clone https://github.com/babybitter/port-ev-fleet-scheduler.git
cd port-ev-fleet-scheduler
bash infra/scripts/bootstrap.sh
```

### 步骤 2：启动容器栈、迁移数据库并导入 30 场景数据集（约 5 分钟）

```bash
# 含中文目录路径时务必用 up.sh（禁止 docker compose build）
bash infra/scripts/up.sh
uv run python -m portev.persistence upgrade
uv run python -m portev.persistence import
uv run python -m portev.persistence verify --sample 100
bash infra/scripts/smoke.sh
```

看到 `16 passed` 且 `http://127.0.0.1:8080` 可访问即表示底座就绪。

### 步骤 3：跑通核心算法验证与 KPI 回归门禁（约 5 分钟）

```bash
# 纯内核、不变量与充电插件测试（无需容器栈）
uv run pytest libs/domain/tests libs/sim/tests libs/charging/tests apps/batch-eval/tests -q

# CI KPI 回归门禁（30 场景安全余量零违规 + 原型指标对齐 + 重排 P95 <= 2s）
uv run python -m portev.batch_eval.gate --workers 2
```

### 步骤 4：10 分钟写出并跑通你的第一个充电优化插件

参考 [充电优化插件开发指南](charging-plugin-guide.md) 与示例包 [`examples/charging_plugin/`](../../examples/charging_plugin/README.md)，在仓库根目录直接执行：

```bash
uv run pytest examples/charging_plugin/tests -v
```

### 步骤 5：跑通全仓端到端验证（约 5 分钟启动）

```bash
# 一键重建栈 + 迁移 + 全仓 Python 覆盖率 >= 95% + 前端单测覆盖率 >= 90%/85% + Playwright E2E
pnpm test:all
```

---

## 第二部分：生产部署、离线交付与备份恢复

### 1. 生产加固档部署（只读根文件系统、非 root、资源与日志限额）

```bash
# 如尚未构建镜像，先带 --build；断网已加载镜像时直接运行 prod-up.sh
bash infra/scripts/prod-up.sh --build

# 对生产档执行 16 项端到端冒烟
PORTEV_COMPOSE_FILE=infra/compose.prod.yaml bash infra/scripts/smoke.sh

# 停止生产档（默认保留命名卷 pgdata；加 --volumes 才会删除数据卷）
bash infra/scripts/prod-down.sh
```

若需对外暴露服务（非 `127.0.0.1`），在 `.env` 中同时配置 `PORTEV_HTTP_BIND`、`PORTEV_ALLOWED_HOSTS` 与 `PORTEV_PROXY_KEY`（可用 `openssl rand -hex 32` 生成）。

### 2. 断网离线交付打包、校验与加载

在**有网构建机**上（产物默认落在 `.gitignore` 忽略的 `dist/offline-bundle`）：

```bash
bash infra/scripts/up.sh
bash infra/scripts/offline-pack.sh dist/offline-bundle
bash infra/scripts/offline-verify.sh dist/offline-bundle
```

将 `dist/offline-bundle/` 拷贝到**断网演示机**后：

```bash
# 校验 SHA-256 -> docker load 4 份镜像 -> 启动加固生产栈并自动迁移到 0006
bash infra/scripts/offline-load.sh dist/offline-bundle
```

打开 `http://127.0.0.1:8080` 即可开始演示（如需导入数据集且断网机上有仓库 `docs/数据集` 目录，在宿主机运行 `uv run python -m portev.persistence import` 或经容器挂载/拷贝执行）。

### 3. PostgreSQL 备份与无损恢复

```bash
# 1) 备份命名卷中的数据库并生成 .sha256 校验文件
bash infra/scripts/backup-db.sh dist/backups/portev-20261215.dump

# 2) 恢复到独立演练库并全量核对 8,640 行
bash infra/scripts/restore-db.sh dist/backups/portev-20261215.dump portev_restore_drill
PORTEV_DATABASE_URL=postgresql+psycopg://portev:portev@127.0.0.1:5432/portev_restore_drill \
  uv run python -m portev.persistence verify
```

---

## 第三部分：评审 90 秒体验操作脚本与 5 人实测记录表

对应《调研与基线》第 7 节 `KPI-08` 要求：**5 名非开发体验者中至少 4 名在 90 秒内不听口头提示独立完成“选场景启动 → 注入扰动重排 → 查看新计划与决策理由 → 对比 KPI 差异”**。

### 体验者独立操作卡片（4 步 / 90 秒）

1. **打开调度台（`/`）**：在顶部控制栏选择压力场景（如 `S006`）与策略 `rolling_heuristic`，点击 **「新建运行」** → 点击 **「推进整班」**，观察三维港区集卡移动与 KPI 指标条。
2. **注入扰动并观察重排**：在右侧「扰动与数据质量注入」面板选择 `charger_outage`（充电桩停运），点击 **「发送命令」**，查看命令回执条变为 `acknowledged` 与审计轨迹更新。
3. **展开决策理由与审批流**：在「调度决策理由」面板查看每项派单的候选车打分、排除原因与输入指纹；在「计划审批」面板点击 **「采纳」** 并填写审批原因，确认审计轨迹记录 `user_action`。
4. **查看对比与评估报告**：点击 KPI 卡片展开事件溯源；切换至 **「评估实验室」**（`/evaluation`）点击 **「发起批量评估」**，查看 `rolling_heuristic` 相对 `fcfs_baseline` 的准时率、逾期与能耗配对差值。

### 5 人可用性体验记录表模板（现场填写留档）

| 体验者编号 | 背景（非开发） | 日期/设备 | 完成 4 步耗时（秒） | 是否 90 秒内无提示独立完成（Y/N） | 是否看懂派单决策理由（Y/N） | 卡点或改进建议    |
| ---------- | -------------- | --------- | ------------------: | --------------------------------- | --------------------------- | ----------------- |
| P01        |                |           |                     |                                   |                             |                   |
| P02        |                |           |                     |                                   |                             |                   |
| P03        |                |           |                     |                                   |                             |                   |
| P04        |                |           |                     |                                   |                             |                   |
| P05        |                |           |                     |                                   |                             |                   |
| **汇总**   | 共 5 人        | —         |         均值：___ s | **\___ / 5（门槛 ≥ 4/5）**        | **\___ / 5**                | 结论：PASS / FAIL |

---

## 第四部分：常见排障速查

| 现象                                                          | 排查与处理                                                                                                                                                  |
| ------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `docker compose build` 报 `x-docker-expose-session-sharedkey` | 仓库路径含非 ASCII 字符，一律改用 `bash infra/scripts/up.sh` 或 `bash infra/scripts/prod-up.sh --build`                                                     |
| `api` 容器健康检查失败或 `503`                                | 运行 `bash infra/scripts/logs.sh api`；确认数据库已迁移至 `0006`（生产档用 `prod-up.sh` 自动执行迁移）                                                      |
| `backup-db.sh` / `restore-db.sh` 报路径不存在                 | 确认通过 Git Bash 执行且脚本保留 `MSYS_NO_PATHCONV=1`（防止 Windows 改写容器内 `/tmp` 路径）                                                                |
| `pnpm test:e2e` 提示浏览器不存在                              | 运行 `pnpm --dir web exec playwright install chromium`（慢网络可设 `PLAYWRIGHT_CHROMIUM_DOWNLOAD_HOST=https://registry.npmmirror.com/-/binary/playwright`） |
| 端口 `8080` 或 `5432` 被占用                                  | 在根 `.env` 修改 `PORTEV_HTTP_PORT` / `PORTEV_DB_PORT`（模板见 `.env.example`）                                                                             |
| 长 2 小时 / 30 分钟内存压测                                   | 后端：`uv run python -m portev.batch_eval.performance --mode soak --soak-seconds 7200`；前端：`node web/e2e/soak-3d.mjs --duration-seconds 1800`            |
