# 0013 API 的装配、统一错误、会话与 CSRF

- 状态：已采纳
- 日期：2026-12-13

## 问题

路线图要求 API 用应用工厂装配、配置集中管理、`/docs` 可见全部路由、错误返回统一结构，并带会话与 CSRF 防护。方案只在接入层列了“会话/CSRF”，原型 `server.py` 没有鉴权；参考项目 port-logic 的 `protect` 中间件可以移植。落地时有十四处方案没有写明，或与实际情况不符：

1. 统一的错误长什么样，FastAPI 自己抛出的 404、405 和请求校验错误算不算在内。
2. 交互文档放在哪里：`/docs` 是单页应用回退规则里的路径。
3. 会话存在哪里。
4. “场景管理员”的口令从哪里来。
5. 会话 Cookie 的作用范围。参考项目只在 `/api` 下发送。
6. Origin 检查拦哪些请求。
7. 配了代理密钥以后，哪些请求需要带这个证明。
8. nginx 转给 API 的 Host 头不带端口。
9. 没被接住的异常所产生的 500 响应缺少公共响应头。
10. 只允许别的主机名访问时，API 容器自己的健康检查也被拒绝，容器被判为不健康，整个栈起不来。
11. `.env` 里留空的变量算不算设置。
12. 生成 OpenAPI 快照要先导入应用，而应用导入的模型要先生成。
13. 包内的测试目录做成包之后，pytest 给它和根目录 `tests` 下的 `conftest.py` 起了同一个模块名。
14. nginx 官方镜像只替换名字以 `API_` 开头的模板变量。

请求体上限是 64 KiB（`PORTEV_MAX_BODY_BYTES`），在中间件读取请求体时就判断，超限的请求体到不了路由。这一点与参考项目相同，不是新的选择。

## 选择

1. **所有错误是同一个 `ErrorResponse`**：`{"error": {"code", "message", "request_id", "details"?}}`，`code` 取契约里列出的 15 个值。路由用 `ApiError` 说明状态、错误码、给人看的话、出错的字段和要带的响应头。路由自己抛的 `HTTPException`、找不到路由的 404、方法不对的 405、请求不符合路由要求的 422（`validation_error`，`details` 点名出错的字段），以及没被接住的异常（500 `internal_error`）都归到这个结构。错误码不在契约里的错误不会原样回答：响应体是用契约的模型构造的，构造时就被拒绝，客户端收到 `internal_error`。
2. **交互文档在 `/api/docs`，OpenAPI 文档在 `/api/openapi.json`。** 直接访问 API 进程时，`/docs` 和 `/openapi.json` 以 307 转到这两个地址。WebSocket 写不进 OpenAPI，在文档的说明文字里点名 `/ws`。
3. **会话放在进程的内存里**：令牌到会话的映射，默认 24 小时过期，最多同时 1,000 个，两者都是设置项。API 是单进程，重启之后要重新打开会话。
4. **管理员口令是 `PORTEV_ADMIN_CODE`。** 没有设置时，API 第一次被问到时生成一个，存进状态目录（`$XDG_STATE_HOME/portev`，没有就是 `~/.local/state/portev`）下的 `admin-code` 文件，权限 0600。比较方式不随时间泄露信息，前后空白不计。
5. **Cookie 作用于整站**：`Path=/`、HttpOnly、SameSite=Strict，Max-Age 等于会话时长，`Secure` 由 `PORTEV_SECURE_COOKIES` 决定。
6. **Origin 只检查写请求和 WebSocket 连接**，读请求从哪里来都照常回答。写请求指方法不是 GET、HEAD、OPTIONS 的请求。`POST /api/v1/session` 不需要令牌，但同样要过 Origin 检查。`PORTEV_ALLOWED_ORIGINS` 可以放行别的来源。
7. **CSRF 令牌随会话发放**：`POST /api/v1/session` 返回 `csrf_token`，写请求带 `X-CSRF-Token`。没有会话是 401 `session_required`，令牌缺失或不对是 403 `csrf_rejected`，一律在路由之前拒绝。
8. **只在允许的主机名下应答**（`PORTEV_ALLOWED_HOSTS`，默认本机的名字）。别的名字必须经过设了密钥的代理；只要设了 `PORTEV_PROXY_KEY`，每个请求都要在 `X-PORTEV-Proxy` 里带上它，来自本机的也不例外。nginx 负责添加这个头，并因此覆盖客户端自带的同名头。
9. **存活端点例外**：GET 或 HEAD `/api/health` 在任何主机名下都应答，也不要代理的证明。就绪端点 `/api/ready` 照常受检查。
10. **nginx 转发 `Host: $http_host`**，带端口。代理密钥在模板里的变量名是 `API_PROXY_KEY`，compose 把它接到 `PORTEV_PROXY_KEY` 上。
11. **每个响应带 `X-Request-Id`、`X-Content-Type-Options: nosniff` 和 `Cache-Control`**（`/api` 下 `no-store`，其余 `no-cache`）。500 也带：它由 Starlette 最外层的中间件产生，不经过应用自己的中间件，所以在错误处理器里加上。
12. **留空的环境变量等于没设置。**
13. **生成器先写契约产物，再导入应用生成 OpenAPI 快照。**
14. **测试辅助集中在 `tests/support/`**，包内的测试目录不做包。

## 理由

- **客户端只需要认一种错误。** 页面按 `code` 决定怎么做（重新打开会话、标出出错的字段、带上新版本号重试），`message` 给人看，`request_id` 用来在日志里找到这一次请求。FastAPI 默认的 422 是另一种结构，文档里会出现两种错误，所以 422 也归到同一种，默认的那种不再出现在文档里。
- **错误码只有契约里的这些。** 响应体经过契约的模型构造，写错一个错误码在第一次回答时就是 500，而不是一个客户端不认识的值。
- **文档挪到 `/api` 下，是因为根路径属于页面。** nginx 把未知路径都交给单页应用，经代理访问时 `/docs` 打开的是页面。`/api/docs` 经代理直达 API，验收要求的“全部路由可见”由它满足；直接访问 API 进程（开发时）时，旧地址跳转到新地址。
- **会话放内存，因为 API 是单进程，方案也没有要求会话跨重启保留。** 重启之后重新打开一次会话，代价很小。换成多进程之前，要先把会话搬到数据库或 Redis。
- **口令不写进仓库。** 设置优先；没有设置时生成一个并放在仓库之外。容器里第一次用到时生成，日志里记下文件的位置。
- **Cookie 作用于整站，因为 WebSocket 在 `/ws`**，不在 `/api` 下；以后事件流要认会话，Cookie 必须能送到那里。HttpOnly 让页面脚本读不到它，SameSite=Strict 让别的站点带不来它，CSRF 令牌再补上同站内的防护。
- **Origin 只拦写请求。** 读请求不改任何东西，浏览器的同源策略也不让别的站点读到回答；拦了只会让页面的跨来源读请求无故失败。WebSocket 没有办法带令牌，页面来源由浏览器填写，所以连接时就检查。
- **代理密钥向所有请求要。** 只向“别的主机名”要的话，调用方把 Host 写成 `localhost` 就绕过去了。密钥的意义是“请求经过了 nginx”，那就每个请求都要证明。
- **存活端点例外，是因为探针没法总是报一个被允许的名字。** 容器的健康检查从容器内部访问 `127.0.0.1:8000`。按“别的机器访问”的方式配置（`PORTEV_ALLOWED_HOSTS=192.168.1.5`）验证时，这个检查被拒绝，API 容器被判为不健康，栈起不来。存活端点只回答 `{"status":"ok"}`，读它不改变任何东西，泄露的也只有“进程在运行”。就绪端点说出了依赖的状态，照常受检查。
- **Host 带端口。** 页面的来源是 `http://127.0.0.1:8080`，API 比较来源和 Host 时连端口一起比；nginx 默认的 `$host` 不带端口，所有的写请求都会被当成跨站。
- **500 也要有这些头。** Starlette 把没接住的异常交给最外层的中间件，它的响应绕过应用里所有的中间件。测试第一次运行就暴露了这一点：500 的响应没有 `X-Request-Id`。公共响应头的定义只放在 `errors.py` 一处，中间件和错误处理器都用它。
- **留空等于没设置。** compose 文件把每个设置都写成 `${变量:-}`，变量没设时传给进程的是空串。不这样规定，一个没设的 `PORTEV_ALLOWED_HOSTS` 会让 API 拒绝所有请求。
- **生成器分两步，是为了打破循环。** OpenAPI 快照来自应用，应用导入生成的模型；先写模型，再导入应用。
- **测试目录不做包。** pytest 在 importlib 模式下按“去掉包根目录的路径”给模块命名。`apps/api/tests` 和根目录的 `tests` 的上一级都不是包，于是都叫 `tests.*`，两个 `conftest.py` 同批收集就冲突。辅助模块放到根目录的 `tests/support/`，各包的测试从那里导入。
- **模板变量叫 `API_PROXY_KEY`，是镜像的要求。** nginx 1.30 的官方镜像默认设了 `NGINX_ENVSUBST_FILTER=^API_`，只替换 `API_` 开头的变量。模板里写 `${PORTEV_PROXY_KEY}` 不会被替换，nginx 启动时报 `unknown "portev_proxy_key" variable`。与已有的 `API_UPSTREAM` 一致，compose 里把 `.env` 的 `PORTEV_PROXY_KEY` 以 `API_PROXY_KEY` 的名字交给 nginx。

## 影响

- 新增三份契约：`error.v1.json`、`session.v1.json`、`session-request.v1.json`，契约共十份。新增一个错误码要改契约并重新生成，前后端同时拿到。
- 新增九个设置：`PORTEV_ALLOWED_HOSTS`、`PORTEV_PROXY_KEY`、`PORTEV_ALLOWED_ORIGINS`、`PORTEV_MAX_BODY_BYTES`、`PORTEV_SESSION_TTL_S`、`PORTEV_MAX_SESSIONS`、`PORTEV_SECURE_COOKIES`、`PORTEV_ADMIN_CODE`、`PORTEV_STATE_DIR`。
- 以后每加一条写路由都不需要单独做 CSRF 防护，中间件按方法统一处理。例外要写进 `apps/api/src/portev/api/security.py`，目前只有打开会话这一条。
- 新加一条路由时要同时更新 `apps/api/tests/test_app.py` 里的 `ROUTES` 和 `web/src/shared/api/contracts.test.ts` 里的路由列表，两处都断言文档与路由一致。
- 容器栈默认只在本机可达。要让别的机器访问，在 `.env` 里设置 `PORTEV_HTTP_BIND`、`PORTEV_ALLOWED_HOSTS` 和 `PORTEV_PROXY_KEY`。
- 任何配置下，`/api/health` 都可以被能连到 API 的调用方读取。
- API 重启后所有会话失效；多进程部署之前要把会话搬出内存。
- 开发时直接访问 API 进程：文档在 `/api/docs`，`/docs` 跳转过去。经 nginx 访问时 `/docs` 是页面。

## 验收证据（2026-12-13，开发机，FastAPI 0.167.0）

- `uv run pytest apps/api/tests`：`129 passed, 1 skipped`（跳过的一项检查文件权限 0600，Windows 的文件没有这个权限位）。
- `bash infra/scripts/up.sh && bash infra/scripts/smoke.sh`：`13 passed in 1.05s`，每一项都经 nginx。
- 经 nginx 的回答，地址 `http://127.0.0.1:8080`：
  - `POST /api/v1/session`，带 `Origin: http://127.0.0.1:8080`：`200`，`set-cookie: portev_session=…; HttpOnly; Max-Age=86400; Path=/; SameSite=strict`，响应体 `{"role":"operator","csrf_token":"…","expires_in_s":86400}`，另有 `x-request-id`、`x-content-type-options: nosniff`、`cache-control: no-store`。
  - `DELETE /api/v1/session`，不带会话：`401`，`{"error":{"code":"session_required",…}}`。
  - `GET /api/v1/session`：`405`，`method_not_allowed`。
  - `POST /api/v1/session`，带 `Origin: https://evil.example`：`403`，`cross_origin_rejected`。
  - `POST /api/v1/session`，请求体 `{"code":"x"}`：`422`，`validation_error`，`details` 为 `[{"field":"code",…}]`。
  - `GET /api/v1/no-such-route`：`404`，`not_found`。
  - `GET /api/ready`，带 `Host: evil.example`：`403`，`host_not_allowed`。
  - `/`、`/api/docs`、`/api/openapi.json` 与页面引用的脚本：`200`。
- 按“别的机器访问”的方式启动（`PORTEV_ALLOWED_HOSTS=192.168.1.5 PORTEV_PROXY_KEY=… bash infra/scripts/up.sh`）：三个容器都是 healthy。经 nginx、`Host: 192.168.1.5:8080`、`Origin: http://192.168.1.5:8080` 打开会话得到 `200`；同一个请求把 Origin 换成 `https://evil.example` 得到 `403 cross_origin_rejected`；`Host: 127.0.0.1:8080` 的就绪请求得到 `403 host_not_allowed`；不带允许的名字读 `/api/health` 得到 `200`。在容器内部不带密钥访问 `/api/ready` 得到 `403`，访问 `/api/health` 得到 `200`。
- `uv run pytest`（容器栈运行，未设 `PORTEV_STACK_URL`）：`634 passed, 14 skipped`；启动容器栈并设置 `PORTEV_STACK_URL`：`647 passed, 1 skipped`；停掉本地数据库：`281 passed, 367 skipped`。跳过的一项目前是 Windows 上无法检查的文件权限位，其余是需要 PostgreSQL 的测试和冒烟测试。
- `pnpm typecheck`、`pnpm lint`、`pnpm test`：`9 passed`。
