# 0007 容器栈的取舍

- 状态：已采纳
- 日期：2026-12-12

## 问题

方案要求 Compose 包含 PostgreSQL 17（含 btree_gist）、api 和 nginx（含 WebSocket 代理），并有健康与就绪端点和一键启动；验收是“`docker compose up` 后页面可打开，WebSocket 经 nginx 可连通”。落地时有四处方案没有写明，或与实际情况不符：

1. 镜像版本、宿主端口和数据库初始化方式没有规定。
2. 开发机上的仓库位于含中文的目录名下。实测在这种路径下 `docker compose build` 失败。
3. 开发机的 80 端口已被系统进程占用。
4. WebSocket 上的事件流中心属于第二阶段，本阶段还没有可推送的事件。

## 选择

1. **镜像固定到具体标签**：`postgres:17.12-bookworm`、`python:3.12-slim-bookworm`、`node:26.15.0-bookworm-slim`、`nginx:1.30.9-alpine`、`ghcr.io/astral-sh/uv:0.11.7`。uv 镜像与本地 uv 同版本，保证锁文件兼容；持续集成使用同一个 PostgreSQL 标签。
2. **数据库镜像叠加初始化脚本**。在官方镜像上加入 `CREATE EXTENSION IF NOT EXISTS btree_gist`。Compose 文件里没有任何宿主目录的绑定挂载，数据只存在命名卷 `pgdata` 里。
3. **宿主端口全部绑定 127.0.0.1**。页面入口默认 8080，数据库默认 5432，都可以用环境变量覆盖。API 容器不发布端口，只能经 nginx 访问。
4. **启动脚本逐个构建镜像**。`infra/scripts/up.sh` 用 `docker build` 构建 db、api、web 三个镜像，再执行 `compose up --no-build --wait`。
5. **API 镜像只安装 `portev-api` 及其依赖**，不含仿真、求解和训练包。
6. **两个健康端点**。`/api/health` 只表示进程存活，不访问数据库；`/api/ready` 逐项检查依赖（目前是数据库连通性），任何一项失败返回 503。
7. **`/ws` 先作为连通性端点**。它完成升级握手，发送 `hello`，并用 `pong` 应答 `ping`。事件流中心在第二阶段挂到同一路径。

## 理由

- **中文路径与 Compose 构建器冲突。** Compose 把所有服务放进同一次 Buildx 求解。Buildx（`build/opt.go`）用构建上下文的末级目录名作为会话密钥，这个密钥随后进入 gRPC 请求头 `X-Docker-Expose-Session-Sharedkey`。API 与前端镜像的构建上下文是仓库根目录，目录名含中文，请求头因此被拒绝，报错是 `header key "x-docker-expose-session-sharedkey" contains value with non-printable ASCII characters`。数据库镜像的上下文是 `infra`，不受影响。同样的 Dockerfile 用 `docker build` 在同一路径下全部构建成功，因为这条路径不使用该密钥。通过纯 ASCII 的目录联接构建无效，Compose 会先解析到真实路径。把仓库目录改成纯 ASCII 名可以彻底解决，但重命名仓库是项目负责人的决定；在此之前采用脚本绕行。
- **不绑定挂载**，一方面避开宿主目录路径的编码问题，另一方面让栈的行为与检出位置无关。
- **API 与页面同源**。浏览器只访问 nginx 一个地址，`/api` 和 `/ws` 由它转发，开发时 Vite 开发服务器做同样的代理，因此前后端之间不需要跨域配置。
- **存活与就绪分开**。数据库重启期间进程仍然存活，不应该被重启；但不应该接收流量。
- **API 镜像保持精简**。交互请求不应与求解器争抢 CPU 和内存，把重依赖排除在镜像之外是第一道隔离。

## 影响

- 在当前检出路径下，`docker compose build` 与 `docker compose up --build` 不可用，统一使用 `bash infra/scripts/up.sh`。仓库位于纯 ASCII 路径时（例如持续集成），两种方式都可以。
- `up.sh` 里的镜像名与构建路径，和 `compose.yaml` 的 `image:`、`build:` 是同一组信息的两份表达。修改镜像名或 Dockerfile 路径时两处一起改。
- 仓库日后改名为纯 ASCII 路径时，可以把启动脚本改回 `compose up --build --wait`。
- 首次构建需要拉取 Python、uv、Node 和 nginx 四个基础镜像。构建出的三个镜像合计约 1.05 GB（数据库 646 MB、API 305 MB、前端 102 MB），存放在 Docker Desktop 的数据盘里。
- `/ws` 的 `hello` 与 `ping`/`pong` 帧不是最终协议。事件流中心接入时，本文件记录的连通性行为由第二阶段的决策记录取代。

## 验收证据（2026-12-12，开发机）

- `bash infra/scripts/up.sh`：三个容器依次达到 healthy，退出码 0。
- `bash infra/scripts/smoke.sh`：8 项全部通过，覆盖页面、未知路径回退、带哈希的静态资源缓存、`/api/health`、`/api/ready`、`/api` 前缀路由、交互式文档、经 nginx 的 WebSocket 升级。
- 数据库内查询：`PostgreSQL 17.12`，`btree_gist 1.7` 已安装。
- 容器上唯一的挂载是命名卷 `port-ev-fleet-scheduler_pgdata`。
