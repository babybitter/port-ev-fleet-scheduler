# 0033 三维港区场景骨架、几何合并与 Vite 分块懒加载

- 状态：已采纳
- 日期：2026-12-15

## 问题

第三阶段第二项需要将 `PortDB` 的三维港区渲染骨架（`parts.ts`、`models.tsx`、`scene.tsx`）接入 `ConsolePage`，由 12 节点与 17 条边生成路网、堆场、泊位岸桥与 3 个充电站，并提供正交等距相机预设与画质自适应，同时解决四个工程问题：

1. **消除 `> 500 kB` 单包警告与真懒加载隔离**：`three`、`@react-three/fiber`、`@react-three/drei` 与 `antd` 体量较大。Vite 8（Rolldown）中如果简单将全部 `antd`/`@rc-component` 按字节 `maxSize` 切片，会导致循环初始化错误（浏览器运行时报 `Cannot destructure property 'ESC' of '_' as it is undefined`）；若 `features/scene3d/index.ts` 再导出引用 `three` 的 `parts.ts`/`geometries.ts`，则会把 `vendor-three` 与 `vendor-r3f` 拉进入口 `<link rel="modulepreload">` 队列，破坏按需加载。
2. **高帧率渲染与头显/无头环境性能**：三维背景地面、堆场集装箱与标牌如果全量使用 PBR `MeshStandardMaterial` 与 DOM `<Html>` 节点，会在中低端核显与无头软件渲染下产生大量着色器开销。
3. **预设切换抖动与渲染期引用读写**：每次切换相机视角如果直接重传变化的 `<OrthographicCamera position>` / `<OrbitControls target>` 属性，会使镜头先瞬移再插值；React 19 ESLint `react-hooks/refs` 也禁止在 render 期间直接更新 `ref.current`。
4. **Playwright 在 Windows 工作站上的 WebGL 后端**：Windows 下无头 Chromium 默认回退至 CPU SwiftShader（约 23 FPS），无法反映硬件 GPU（Intel Iris Xe + D3D11 ANGLE）实际 60 FPS 稳态性能。

## 选择

1. **几何合并 + 实例化 + CanvasTexture 标牌（`web/src/features/scene3d/`）**
   - 移植 `优秀开源项目/PortDB/frontend/src/parts.ts` 与 `scene.tsx` 核心构建模式：使用 `Parts` 顶点着色几何合并路网（12 节点、17 边）、泊位岸桥与堆场龙门吊、充电站立柱与顶棚；车道虚线与装饰堆箱采用 `InstancedMesh`；节点与充电站标牌使用 `CanvasTexture` + `<sprite>`，避免逐实体挂载 DOM `<Html>`。
   - 地面、水面、车道标线与集装箱选用轻量的 `MeshLambertMaterial` 搭配 `512×512` 阴影贴图与三档画质自适应（`0/1/2`，像素比上限 `MAX_DPR = 1.5`）。
2. **Vite 8 非破坏分块与桶导出隔离（`web/vite.config.ts`、`web/src/features/scene3d/index.ts`）**
   - 通过 `build.rolldownOptions.output.codeSplitting.groups` 将 `vendor-react`（高优先级，含 `react`/`react-dom`/`react-router`/`react-is`/`scheduler`/`@tanstack`）、`vendor-antd`、`vendor-antd-icons`、`vendor-rc`、`vendor-zrender`、`vendor-echarts`、`vendor-r3f` 各自按语义整块隔离（不对 `antd` 使用字节 `maxSize`），仅对原生可独立拆分的 `vendor-three` 设置 `maxSize: 420_000`。
   - `web/src/features/scene3d/index.ts` 仅导出无 `three` 依赖的 `PortSceneView`、`layout` 与 `quality`，使 `PortSceneCanvas`（`11.70 kB`）、`vendor-r3f`（`193.27 kB`）与 `vendor-three-*`（最高 `383.11 kB`）完全从入口预加载列表中剥离，仅在访问调度台时懒加载。
3. **平滑镜头 Rig 与跨平台 E2E 验证**
   - `Rig` 在挂载时以 `useMemo(..., [])` 锁定初始相机位置与焦点，预设切换时仅在 `useFrame` 中以指数阻尼平滑插值；`useContextAlive` 通过 `useEffect` 同步 `onReadyRef.current`，并通过 `webglcontextlost`/`webglcontextrestored` 维护上下文恢复状态。
   - `web/playwright.config.ts` 在本地 Windows 非 CI 环境下启用 `--use-gl=angle --use-angle=d3d11` 验证硬件 GPU 60 FPS 稳态，Linux CI 仍沿用默认无头配置并在 `web/e2e/scene3d.spec.ts` 中按实际 WebGL 渲染器区分软件渲染与硬件渲染门槛。

## 理由

- **语义分组优先于暴力 `maxSize` 切片**：`antd` 与 `@rc-component` 之间模块导出高度互引，按语义拆包即可将各块压到 `294 kB` 以下且零初始化循环。
- **桶文件零 Three.js 依赖**：保证在 `/replay` 等非三维路由下不会产生任何 `PortSceneCanvas` 或 `vendor-three` 网络请求与模块预加载。

## 影响

- 新增 `web/src/features/scene3d/{parts,layout,quality,geometries,sprites,PortSceneCanvas,PortSceneView,index}.ts(x)` 及单测 `scene3d.test.ts`、`PortSceneView.test.tsx`、`PortSceneCanvas.test.tsx`、端到端测试 `web/e2e/scene3d.spec.ts`。
- 更新 `web/src/pages/console/ConsolePage.tsx`、`web/vite.config.ts`、`web/playwright.config.ts`、`web/src/app/App.test.tsx`。
- 第三阶段第三项集卡 3D 模型与 `useFrame` 插值可直接作为 `<PortSceneCanvas>` 子节点挂载，无需改动场景骨架。

## 验收证据（2026-12-15，开发机，Windows 11 + 容器栈）

- **生产构建**：`pnpm build` 零 `> 500 kB` 警告，入口 `index.js` 为 `50.52 kB`，`PortSceneCanvas` 懒加载块为 `11.70 kB`，最大单块 `vendor-three` 为 `383.11 kB`，`dist/index.html` 无 `vendor-three`/`vendor-r3f` 预加载标签。
- **前端单测与覆盖率**：`pnpm test:coverage` 通过 `57 passed (10 files)`（语句 `94.57%` / 分支 `85.15%` / 函数 `95.52%` / 行 `95.18%`），`pnpm lint` 与 `pnpm typecheck` 零错误。
- **Playwright E2E 与帧率**：`pnpm test:e2e` 通过 `12 passed (11.4s)`；`scene3d.spec.ts` 验证 `/replay` 不请求三维分块、访问 `/` 懒加载渲染且预设切换无控制台或 WebGL 报错，在 `ANGLE (Intel(R) Iris(R) Xe Graphics Direct3D11)` 上实测稳态 `60.37 FPS`（91 帧 / 1.5 秒，最大帧间隔 `16.8 ms`）。
