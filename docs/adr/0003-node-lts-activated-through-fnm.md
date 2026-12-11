# 0003 Node LTS 的版本管理用 fnm

- 状态：已采纳
- 日期：2026-12-12

## 问题

方案要求把 Node 锁定到 LTS 并用 `.nvmrc` 固定。开发机上只有系统安装的 Node 25.8，没有版本管理工具；25 不是 LTS 线，并且该线已在 2026-06-01 停止维护。当前的 Active LTS 是 26（代号 Lithium），2026-10-28 进入 LTS。

## 选择

1. 用 fnm 管理 Node 版本，`.nvmrc` 固定为 `26.15.0`。
2. `package.json` 的 `engines.node` 写成 `>=26.15.0 <27.0.0`。pnpm 对项目自身的 `engines` 只输出告警，所以另加 `preinstall` 钩子 `infra/scripts/check-node.mjs`：当前 Node 与 `.nvmrc` 不一致时终止安装，并提示通过引导脚本切换。
3. fnm 采用免安装方式放在 `%FNM_DIR%\bin`，Node 各版本放在 `%FNM_DIR%\node-versions`；`FNM_DIR` 是用户级环境变量。
4. `infra/scripts/bootstrap.sh` 在激活的 Node 与 `.nvmrc` 不一致时，自动通过 fnm（其次 nvm）切换。

## 理由

- nvm-windows 需要卸载现有 Node 并接管 `C:\Program Files\nodejs` 符号链接，会改变开发机上其他项目依赖的环境。fnm 是单个可执行文件，只在调用它的 shell 内生效。
- 只靠文档约定的版本容易被忽略。首次安装是每个新克隆的必经步骤，在这里拦截最及时。实测中 pnpm 对根项目的 `engines` 只输出告警且退出码为 0，`.npmrc` 的 `engine-strict` 只对依赖包的 `engines` 生效，因此改用 `preinstall` 检查。
- `engines` 允许 26 线内的补丁升级，`.nvmrc` 给出确切版本，两者分工明确。

## 影响

- 新的克隆需要 fnm 或 nvm；两者都没有时，必须已激活 Node 26.15.0。
- `preinstall` 检查只在需要写入依赖时执行。依赖已安装的环境再次运行 `pnpm install` 不会重复校验，`pnpm dev` 等脚本也不校验。持续集成由 `.nvmrc` 指定 Node 版本，不受影响。
- fnm 没有加入系统 PATH。在自己的终端里使用时，把 `%FNM_DIR%\bin` 加入 PATH，或在 shell 配置里执行 `fnm env --use-on-cd`。
- 升级到下一个 Active LTS 时，同时修改 `.nvmrc` 与 `engines.node`。
