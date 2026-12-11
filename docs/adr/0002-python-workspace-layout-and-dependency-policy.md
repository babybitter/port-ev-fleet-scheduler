# 0002 Python workspace 布局与依赖策略

- 状态：已采纳
- 日期：2026-12-12

## 问题

方案给出了 `apps/` 与 `libs/` 的目录划分和技术栈，但没有规定 Python 包名、命名空间方式、workspace 根的形态，也没有规定 PyTorch 这类重依赖是否随默认安装一起装。

## 选择

1. **包名与导入路径。** 发行包名是 `portev-<成员>`（如 `portev-domain`、`portev-api`），导入路径统一为命名空间包 `portev.<成员>`。`portev/` 目录下不放 `__init__.py`，采用 PEP 420 隐式命名空间。四个应用入口同样是 `portev.api`、`portev.worker`、`portev.train`、`portev.batch_eval`。
2. **workspace 根。** 根 `pyproject.toml` 是 uv workspace 根，自身不是可安装的包（`package = false`），并把全部成员列为依赖。Ruff、Pyright、pytest 的配置都集中在根。
3. **默认安装全部成员。** 根目录一条 `uv sync` 装齐 12 个成员及其依赖。各成员的 `pyproject.toml` 只声明方案已明确的第三方依赖；成员之间的依赖随代码落地再补。
4. **CPU 版 PyTorch。** `torch` 只在 `portev-rl` 中声明，通过显式索引 `pytorch-cpu` 获取；`uv.lock` 在所有平台上锁定的都是 `2.15.0+cpu`。
5. **依赖版本的下界。** `pyproject.toml` 只写下界，精确版本由 `uv.lock` 锁定。

## 理由

- 命名空间包让每个成员保持独立的 `src/` 布局和独立的依赖声明，同时给调用方一个统一的导入前缀。编辑安装后 `portev.__path__` 覆盖全部 12 个成员目录，已在本地验证。
- 默认形态是“API 内嵌子进程运行 Worker”，两者共用一个虚拟环境，分开安装只会增加操作步骤，并不能隔离进程。
- PyPI 上 Linux 平台的 `torch` 轮子捆绑 CUDA，体积数倍于 CPU 版。指定 CPU 索引后，CI 和 Docker 镜像不会拉入 CUDA 库。Windows 上 PyPI 的轮子本身就是 CPU 版，指定索引只影响下载来源。
- 重依赖在仓库初始化时就进入锁文件，兼容性问题（Python 3.12、Windows、中文路径）在第一周暴露，而不是等到强化学习任务。

## 影响

- API 进程不导入 `torch`；它只在选中强化学习策略时由 Worker 延迟导入。
- `requires-python` 固定为 `>=3.12,<3.13`，`.python-version` 写 `3.12`，由 uv 负责下载解释器。
- 本机实测（2026-12-12）：`uv lock` 解析 84 个包；`torch 2.15.0+cpu`、`ortools 9.15.6755`、`numpy 2.5.5`、`sqlalchemy 2.1.10`、`fastapi 0.167.0` 在仓库位于含中文的路径下均可正常导入和运行。
