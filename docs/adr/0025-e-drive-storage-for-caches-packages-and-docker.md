# 0025 缓存、包安装与 Docker 数据统一放在 E 盘

- 状态：已采纳
- 日期：2026-12-14

## 问题

系统盘空间紧张。开发机上已经把 `UV_CACHE_DIR`、`UV_PYTHON_INSTALL_DIR`、`FNM_DIR` 指到 E 盘，Docker Desktop 的数据盘也迁到了 `E:\DockerDesktopWSL`。清理了一批包缓存并迁移 Docker 之后逐项核查，还有四处没有收口：

1. **pnpm 的存储位置没有固定。** 仓库里的 `node_modules/.modules.yaml` 记着 `E:\.pnpm-store\v11`，所以在仓库里运行 `pnpm` 命中的是 E 盘；但 `pnpm config get store-dir` 为空，离开这个仓库或者删掉 `node_modules` 重装时会回到系统盘的 `%LOCALAPPDATA%\pnpm\store`（那里还留着 945 MB 旧存储）。
2. **其余缓存和安装目录的默认位置都在系统盘。** Playwright 的浏览器（`%LOCALAPPDATA%\ms-playwright`，2.5 GB，含其他版本）、npm 缓存、pip 缓存、pre-commit 的钩子环境（66 MB）、`uv tool` 与 pnpm 的全局包、API 自己保存文件的目录（`~/.local/state/portev`），以及以后会用到的 PyTorch 权重与 HuggingFace 缓存，默认都落在系统盘。
3. **临时脚本和日志写在系统盘的临时目录里。** 之前排查问题留下的一次性文件都在 `%LOCALAPPDATA%\Temp` 下，没有归口。
4. **文档没有跟上。** README 只把 `UV_CACHE_DIR`、`UV_PYTHON_INSTALL_DIR`、`FNM_DIR` 写成可选项，没有规定缓存和包安装放在哪里，也没有记录 Docker 数据盘迁移后的位置与核查办法。

## 选择

1. **已有的 E 盘目录原样沿用，不搬动。**
   - `E:\DockerDesktopWSL`：Docker Desktop 的 WSL 2 数据目录（`main\ext4.vhdx` 与 `disk\docker_data.vhdx`）。
   - `E:\uv-cache`：uv 的包缓存（`UV_CACHE_DIR`）。
   - `E:\uv-python`：uv 托管的 Python 解释器（`UV_PYTHON_INSTALL_DIR`）。
   - `E:\fnm`：fnm 与 Node 26.15.0（`FNM_DIR`）。
   - `E:\.pnpm-store`：pnpm 的全局内容寻址存储（`PNPM_CONFIG_STORE_DIR`）。
   - 项目自己的依赖目录 `.venv` 与 `node_modules` 跟着仓库走，仓库在 E 盘，它们就在 E 盘。
2. **其余的统一放进 `E:\dev-packages\`。** 这台机器上所有新增的缓存、浏览器、全局工具、独立虚拟环境、运行态文件与临时排查文件都放在这个目录下，子目录如下：

   | 子目录                     | 用途                            | 环境变量                                         |
   | -------------------------- | ------------------------------- | ------------------------------------------------ |
   | `playwright`               | Playwright 浏览器               | `PLAYWRIGHT_BROWSERS_PATH`                       |
   | `pnpm-cache`、`pnpm-state` | pnpm 的元数据缓存与状态         | `PNPM_CONFIG_CACHE_DIR`、`PNPM_CONFIG_STATE_DIR` |
   | `pnpm-global`              | pnpm 全局包                     | `PNPM_HOME`                                      |
   | `npm-cache`、`npm-global`  | npm 缓存与全局包                | `npm_config_cache`（全局包安装时用 `--prefix`）  |
   | `pip-cache`                | pip 缓存                        | `PIP_CACHE_DIR`                                  |
   | `uv-tools`（含 `bin`）     | `uv tool install` 装的工具      | `UV_TOOL_DIR`、`UV_TOOL_BIN_DIR`                 |
   | `venvs`                    | 跨项目或临时的独立虚拟环境      | 无（按路径使用）                                 |
   | `pre-commit`               | pre-commit 的钩子环境           | `PRE_COMMIT_HOME`                                |
   | `pyright-cache`            | pyright 的下载缓存              | `PYRIGHT_PYTHON_CACHE_DIR`                       |
   | `torch`、`huggingface`     | PyTorch 权重与 HuggingFace 缓存 | `TORCH_HOME`、`HF_HOME`                          |
   | `portev-state`             | 本项目 API 的状态目录           | `PORTEV_STATE_DIR`                               |
   | `tmp`                      | 开发与排查用的临时脚本和日志    | 无（按路径使用）                                 |

3. **配置写在用户级，不进仓库。** 位置属于开发机，不属于项目：环境变量设在 Windows 的用户环境里，npm 的 `cache` 写在用户目录的 `.npmrc` 里；仓库里的配置文件不写盘符，换一台机器或持续集成照常运行。
4. **今后的约束。**
   - 凡是缓存、下载的浏览器/运行时/模型、全局或独立安装的包、开发与排查用的临时脚本和日志，一律放在上面两处 E 盘目录里，不放系统盘，也不放系统的临时目录（`%TEMP%`、`/tmp`）。
   - 以后新引入会下载或缓存内容的工具，先在 `E:\dev-packages\` 下建好子目录、设好环境变量并补进文档，再安装。
   - 新的 Python、Node 项目也建在 E 盘，避免 `.venv`、`node_modules` 与缓存跨盘复制。
   - 清理系统盘上的历史目录之前先确认，不直接删（那些目录可能还被别的项目或工具用着）。
5. **Docker 数据盘的核查与使用。**
   - Docker Desktop 设置里的 Disk image location（`settings-store.json` 的 `CustomWslDistroDir`）指向 `E:\DockerDesktopWSL`，WSL 发行版 `docker-desktop` 的 `BasePath` 指向 `E:\DockerDesktopWSL\main`，镜像、容器和命名卷（`port-ev-fleet-scheduler_pgdata`）都在 `disk\docker_data.vhdx` 里。
   - 项目容器栈的规则不变（[0007](0007-container-stack-decisions.md)）：数据只放命名卷、不绑定挂载宿主目录；中文检出路径下用 `bash infra/scripts/up.sh` 逐个构建镜像，不用 `docker compose build`。
   - 清理过镜像或重启 Docker Desktop 之后，先看 `docker info` 与 `wsl -l -v`，再用 `bash infra/scripts/up.sh` 把容器栈拉起来。

## 理由

- **同盘硬链接。** uv 与 pnpm 都靠硬链接把缓存里的文件链进 `.venv` 和 `node_modules`（实测 `.venv` 与 `node_modules/.pnpm` 里文件的链接数都不小于 2）。缓存和仓库在同一个盘时只占一份空间，跨盘就会退化成复制。
- **沿用已有目录。** `E:\uv-cache`、`E:\.pnpm-store`、`E:\fnm` 已经在用，其中 `E:\.pnpm-store` 还被这台机器上别的项目共用；搬动它们要重写硬链接与 `.modules.yaml`，换不来好处。
- **浏览器用复制，不重新下载。** 本机从官方地址下载 Playwright 只有约 44 KB/s（[0017](0017-test-foundation.md)），把现成的四份文件（Chrome for Testing 160、无头外壳、ffmpeg、winldd，合计约 977 MB）从系统盘复制到 `E:\dev-packages\playwright` 只要几秒。系统盘的原目录没有删：同一目录里还有别的浏览器版本和别的工具在用。
- **pre-commit 直接改目录，不复制旧缓存。** `pre-commit` 的 `db.db` 里记的是旧目录的绝对路径，复制过去对不上；新目录在第一次提交时联网装一次即可。
- **不改 npm 的全局 `prefix`。** 改 `prefix` 会让系统 Node 和 fnm 管的 Node 在全局目录上互相打架，也会让机器上同时存在两份同名命令（系统盘的全局目录里还有 `pnpm` 本身和其他工具）。已有全局命令留在原处，新的全局包优先用 `pnpm add -g`（落盘 `PNPM_HOME`），或者安装时显式 `--prefix E:\dev-packages\npm-global`。
- **把 `E:\fnm\bin`、`E:\dev-packages\pnpm-global`、`E:\dev-packages\uv-tools\bin` 追加到用户 `PATH` 末尾。** 不抢占现有命令，只让 `fnm` 和以后装到 E 盘的全局工具可以直接运行（[0003](0003-node-lts-activated-through-fnm.md) 本身也建议把 `%FNM_DIR%\bin` 加入 `PATH`）。

## 影响

- 环境变量只对之后新开的终端生效；已经开着的终端要重开，或者在当前 shell 里手动 `export`。
- 不设这些变量的机器一切照旧，它们只覆盖默认位置。
- `pre-commit` 的钩子环境已在 `E:\dev-packages\pre-commit` 完成初始化，后续 `git commit` 直接复用该目录。
- 在 Linux 容器里复现持续集成时，临时归档和导出文件改放 `E:\dev-packages\tmp`，不再写系统盘的临时目录。
- 系统盘上仍留着这些历史目录，没有删除，等确认后再处理：`%LOCALAPPDATA%\pnpm`（945 MB，已不再写入）、`%LOCALAPPDATA%\ms-playwright`（2.5 GB，其中当前版本的四份已复制到 E 盘）、`~/.cache/pre-commit`（66 MB，换目录后不再使用）、`%LOCALAPPDATA%\Temp\contract-probe`（此前排查留下的脚本与日志）、`%APPDATA%\npm`（1.4 GB，全局命令，仍在使用）。另外仓库根目录下有一个 `uv-cache/`（约 2 KB，内含 `CACHEDIR.TAG` 与 `interpreter-v4`，成因未确认），`.dockerignore` 没有排除它，确认后可删。
- 换新机器时，照 README“配置说明”里的目录表设一遍环境变量，再运行 `bash infra/scripts/bootstrap.sh`。

## 验收证据（2026-12-14，开发机）

- **Docker 数据盘与容器栈**：`settings-store.json` 中 `CustomWslDistroDir` 为 `E:\DockerDesktopWSL`，`wsl -l -v` 显示 `docker-desktop` 为 `Running (2)`，WSL 注册表 `BasePath` 为 `\\?\E:\DockerDesktopWSL\main`，`E:\DockerDesktopWSL\disk\docker_data.vhdx`（9.4 GB）与 `main\ext4.vhdx` 均就位，原 `%LOCALAPPDATA%\Docker\wsl\disk` 已空。`bash infra/scripts/up.sh` 首次执行时因 PyPI 下载超时停在 `api` 镜像构建（容器未受影响），重试一次后 109 秒完成三镜像重建与容器重建，三个容器全部 `healthy` 且 `docker compose ps` 恢复显示镜像名；命名卷 `port-ev-fleet-scheduler_pgdata` 数据完好（迁移版本 `0005`，30 场景、300 车辆、1,200 任务、30 条参考运行）。
- **各工具路径解析（新环境）**：`uv cache dir` → `E:\uv-cache`、`uv python dir` → `E:\uv-python`、`uv tool dir` / `--bin` → `E:\dev-packages\uv-tools`（`bin`）、`pnpm store path`（仓库内外均为）→ `E:\.pnpm-store\v11`、`pnpm config get cache-dir` / `state-dir` → `E:\dev-packages\pnpm-cache` / `pnpm-state`、`npm config get cache` → `E:\dev-packages\npm-cache`、`pip cache dir` → `E:\dev-packages\pip-cache`、`Settings().state_dir` → `E:\dev-packages\portev-state`、`pyright` `get_cache_dir()` → `E:\dev-packages\pyright-cache`、`playwright install --dry-run chromium` 四项安装路径均指向 `E:\dev-packages\playwright` 且 `INSTALLATION_COMPLETE` 齐全。
- **依赖安装与钩子**：`uv sync --locked`（105 resolved / 101 checked，无变更）、`pnpm install --frozen-lockfile --prefer-offline`（`preinstall` 校验通过，431 项锁文件校验通过，`pnpm store status` 正常，缓存写入 `E:\dev-packages\pnpm-cache`）、`uv run --frozen pre-commit run check-json --files contracts/examples/accepted.v1.json` 在 `E:\dev-packages\pre-commit` 初始化全部钩子仓库并通过。
- **测试与构建**：`bash infra/scripts/smoke.sh` 16 passed（1.09s）；`pnpm test:coverage` 31 passed（语句 96.33%、分支 89.85%）；`pnpm test:e2e`（使用 `E:\dev-packages\playwright`）11 passed（7.5s）；`pnpm build` 569ms 通过；`env -u PORTEV_STACK_URL uv run --frozen pytest` 2118 passed, 17 skipped（188.34s）。
