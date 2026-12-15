# 0044 生产部署档、离线交付包与 PostgreSQL 备份恢复方案

- **状态**：已采纳
- **日期**：2026-12-15

## 问题

第四阶段第四项要求补齐面向交付与断网演示的运维工程能力：

1. **生产部署 Compose 档**：需要资源限制、健康检查、日志轮转、重启策略、只读根文件系统与最小权限加固，且继续保持“PostgreSQL 仅使用 Docker 命名卷、零宿主绑定挂载”与“禁止 `docker compose build` 以兼容中文路径”的既有约束（ADR 0007）。
2. **离线交付包**：需将全部业务镜像、前端静态产物、Compose 配置、脚本与校验清单打成一键离线包，支持断网机器 `docker load` 后从零启动演示，且产物不得入库、不得复制 `docs/数据集` 原始文件、不得落系统盘。
3. **PostgreSQL 备份与恢复**：需基于 Docker 命名卷实现无损备份、校验和防篡改与独立库恢复，并在恢复后逐字段核对全部 8,640 行数据无损。

## 选择

1. **加固生产档与两阶段确定性启动（`infra/compose.prod.yaml`、`infra/scripts/prod-up.sh`、`prod-down.sh`、`lib/compose.sh`）**：
   - 使用独立 Compose 项目名 `port-ev-fleet-scheduler-prod` 与独立命名卷 `pgdata`，避免与开发栈卷冲突；
   - 三服务统一配置 `restart: unless-stopped`、`init: true`、`no-new-privileges:true`、`json-file` 日志轮转（`10m × 5`）、CPU/内存限额（`db` 2c/1G、`api` 4c/2G、`web` 1c/256M）与健康检查；
   - `api` 容器以 `user: "10001:10001"`、`read_only: true`、`cap_drop: [ALL]`、`tmpfs: [/tmp]`、`PORTEV_STATE_DIR=/tmp/portev-state` 运行；`web` 容器以 `read_only: true` + `tmpfs: [/var/cache/nginx, /var/run, /tmp, /etc/nginx/conf.d]` 运行；不声明 `build:` 字段，完全消费已构建或离线加载的镜像；
   - `infra/scripts/lib/compose.sh` 支持 `PORTEV_COMPOSE_FILE` 覆写，使 `smoke.sh`、`logs.sh`、`down.sh`、`backup-db.sh`、`restore-db.sh` 一套脚本同时服务开发档与生产档；
   - **实测发现并修复空库冷启动死锁**：全新空命名卷上 `api` 启动时 `JobLoop.start()` 会查询 `sim_job` 表；`prod-up.sh` 采用两阶段启动——先 `up --wait db`，再用一次性 `compose run --rm --no-deps api python -m portev.persistence upgrade` 幂等迁移至最新版本（`0006`），最后拉起 `api` 与 `web`（既不违背 ADR 0007 “API 自身不隐式迁移”，又实现断网空卷一键拉起）。
2. **离线交付打包、校验与断网加载（`infra/scripts/offline-pack.sh`、`offline-verify.sh`、`offline-load.sh`）**：
   - 默认输出至仓库内已被 `.gitignore` 忽略的 `dist/offline-bundle`（在本机自动留在 E 盘）；
   - 打包 4 份镜像（`port-ev-fleet-scheduler-{db,api,web}:latest` + `postgres:17.12-bookworm`）至 `images.tar`，从 `web` 镜像提取预构建静态产物 `artifacts/web-dist`，导出 `artifacts/requirements-api.txt` 依赖清单，附带 `infra/`、`.env.example`、`manifest.json` 与 `SHA256SUMS`；**默认不复制 `docs/数据集`**（遵守约束 2，现场演示可按需传 `--with-dataset` 或就地读取）；
   - `offline-verify.sh` 逐项校核必备文件、`sha256sum -c SHA256SUMS` 与 `tar -tf images.tar`；`offline-load.sh` 校验后执行 `docker load` 并调用 `prod-up.sh` 从零启动。
3. **跨平台二进制安全备份与恢复（`infra/scripts/backup-db.sh`、`restore-db.sh`）**：
   - `backup-db.sh` 在容器内 `/tmp` 执行 `pg_dump --format=custom --compress=6 --no-owner --no-acl`，经 `docker compose exec -T db cat` 流式导出到宿主机文件并生成 `.sha256` 校验和，退出时自动清理容器临时文件；
   - **实测规避 Windows Git Bash MSYS2 路径改写**：所有涉及容器内 `/tmp/...` 路径的 `compose exec` 调用统一前缀 `MSYS_NO_PATHCONV=1`，避免 MSYS2 将 `/tmp/...` 改写为宿主机 `C:/Users/.../Temp/...`；
   - `restore-db.sh` 先校验 `.sha256`（不匹配立即退出码 1、不触碰数据库），再重建目标库与 `btree_gist` 扩展，单事务执行 `pg_restore --exit-on-error --single-transaction`。

## 理由

- **两阶段迁移而非 API 自动建表**：保持 API 启动无隐式 DDL 副作用，便于运维审计与权限分离。
- **二进制 `exec -T` 流式传输而非文本管道**：避免 Windows PowerShell / Bash 文本编码转换损坏 `pg_dump` 自定义二进制归档。
- **不默认复制数据集进离线包**：既遵守不复制场景数据的仓库纪律，又显著缩小离线包体积（308 MB）。

## 影响

- 新增 `infra/compose.prod.yaml`、`infra/scripts/{prod-up,prod-down,backup-db,restore-db,offline-pack,offline-verify,offline-load}.sh`、`tests/test_ops_deployment.py`，更新 `infra/scripts/lib/compose.sh` 与 `README.md`。
- `dist/` 已在 `.gitignore` 中，所有离线包与备份产物均不入库。

## 验收证据（2026-12-15，开发机，Windows 11 + Docker Desktop 29.7.2 + PostgreSQL 17.12）

- **生产加固档实测**：
  - 全新空命名卷运行 `PORTEV_HTTP_PORT=18080 PORTEV_DB_PORT=15432 bash infra/scripts/prod-up.sh` → 一次性迁移至 `[migrate] portev is at 0006`，三容器全部 `Healthy`；
  - `PORTEV_COMPOSE_FILE=infra/compose.prod.yaml bash infra/scripts/smoke.sh` → **`16 passed in 1.31s`**；
  - `docker inspect` 与 `id` 实测：`/port-ev-fleet-scheduler-prod-api-1 readonly=true mem=2147483648 capdrop=[ALL]`、`uid=10001(app)`；`/port-ev-fleet-scheduler-prod-web-1 readonly=true mem=268435456`；`/port-ev-fleet-scheduler-prod-db-1 mem=1073741824` 且仅挂载命名卷 `pgdata`。
- **备份与恢复无损核对实测**：
  - `bash infra/scripts/backup-db.sh dist/backups/portev-verify.dump` → 导出 `37,529,366 bytes`（`sha256=51535138210c7039...`）并写入 `.sha256`；
  - `bash infra/scripts/restore-db.sh dist/backups/portev-verify.dump portev_restore_verify` → 校验和通过，重建全新库并恢复全部 30 张非空表（含 `sim_event` 24,357 行、`vehicle_soc_log` 9,946 行、`task` 1,200 行、`data_quality_case` 480 行、`disturbance_def` 120 行）；
  - `PORTEV_DATABASE_URL=.../portev_restore_verify uv run python -m portev.persistence verify` → **`8,640 rows from the files, 30 reference runs and 90 charging stations compared with the database, field by field: all match`**；
  - 篡改 `.sha256` 后执行 `restore-db.sh` 返回退出码 `1`（`SHA-256 mismatch`），缺参返回退出码 `2`；临时库已删除。
- **离线交付包实测**：
  - `bash infra/scripts/offline-pack.sh dist/offline-bundle` → 生成 `308M` 离线包；
  - `bash infra/scripts/offline-verify.sh dist/offline-bundle` → `images.tar`、`manifest.json`、`infra/compose.prod.yaml`、`contracts/openapi.json` 全部 SHA-256 `OK`，`PASS`；
  - `bash infra/scripts/offline-load.sh dist/offline-bundle --no-start` → 成功加载全部 4 份镜像（`port-ev-fleet-scheduler-{db,api,web}:latest` 与 `postgres:17.12-bookworm`）。
