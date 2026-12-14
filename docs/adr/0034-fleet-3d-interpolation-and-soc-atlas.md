# 0034 集卡三维模型、`useFrame` 路径插值与实例化贴图图集 SOC 标牌

- 状态：已采纳
- 日期：2026-12-15

## 问题

第三阶段第三项需要在已建好的三维港区骨架上挂载 10 辆电动集卡的实时动态渲染，并满足以下工程约束：

1. **零 React 重渲染与 60 倍速零卡顿**：集卡位置、航向、载货状态、充电脉冲及 SOC 在 60 倍速（1 真实秒 = 60 班次分钟）下每帧都在快速变化；如果通过 React state/props 传值，每帧 10 次状态更新与 DOM `<Html>` 重绘会直接造成超过 50 ms 的主线程长任务和掉帧。
2. **多种运行与异常外观语义区分**：三维集卡模型需要一眼区分空驶（`moving_empty`/空闲）、载货（`moving_loaded`，平板托载集装箱）、充电（`charging`，停靠对应充电位并带有上升电量脉冲与天蓝光环）、隔离（`quarantined`/数据质量异常，紫色警示光环与标签）与延迟（`delayed`/`unavailable`，红色频闪信标与光环）。
3. **无 `<Html>` 标牌渲染与任务起终点指示**：需要在每辆车上方实时显示清晰 SOC 百分比或异常标签，并在选中车辆（或当前活跃任务车辆）时在三维路网上高亮任务起终点。

## 选择

1. **纯函数运动学插值与状态分类（`web/src/features/scene3d/vehicleMotion.ts`、`vehicleParts.ts`）**
   - 移植 `PortDB/frontend/src/models.tsx` 的合并顶点着色几何做法：构建分体共享几何束（`chassis`、`glass`、`glow`、`detail`、`cargo` 及六种状态车头颜色变体 `cabByMode`），整车仅靠可见性与静态共享 `BufferGeometry` 切换实现空驶/载货/充电/隔离/延迟外观区分。
   - `sampleVehiclePathPose` 按路径节点序列 `vehicle.path` 各段欧氏距离比例插值位置与航向角；充电车辆自动对齐所属充电位泊位（`bayPos`）并朝向充电桩；同节点多辆静止集卡自动环形散开避免穿模重叠。
   - `stepSmoothedPose` 采用指数缓动 `1 - exp(-Math.min(dt, 0.1) * 9)` 与 `[-PI, PI]` 最短角差插值，配合 `interpolateVehicleSoc` 对在途电量进行平滑估算。
2. **单 Draw-Call 实例化图集 SOC 标牌（`web/src/features/scene3d/socAtlas.ts`）**
   - 移植 `PortDB/frontend/src/scene.tsx` 的 `liveryAtlas` 纹理图集着色器技巧：在初始化时预绘一张 `1024×512`（`8×16 = 128` 格）`CanvasTexture`（`0%..100%` 电量块与 `隔离`/`延迟` 状态块），全部车辆共挂载于单个 `InstancedMesh`（上限 32 辆），在 `useFrame` 中仅更新实例矩阵、实例底色与 `aTile` 缓冲属性，彻底禁止逐车 `<Html>` 与运行时 `fillText`。
3. **零重渲染 `useFrame` 驱动与任务高亮（`web/src/features/scene3d/FleetVehicles3D.tsx`）**
   - `FleetVehicles3D` 仅通过 `useWorldSelect` 订阅车辆 ID 列表（`Object.keys(s.vehicles).sort().join(",")`）；每一帧在 `useFrame` 内直读 `worldStore.getState()` 与 `worldStore.simNow()` 直接更新 Three.js ref（位置、朝向、货箱显隐、车头几何体、警示信标、充电能量波纹、实例图集与起终点脉冲光环），60 Hz / 60 倍速回放期间 React 渲染次数严格为 0。
   - 在 `ConsolePage.tsx` 支持通过 URL 查询参数（`?run_id=...&speed=60&t=...`）挂载历史运行并按倍速启动 `WorldStore` 回放，供端到端全班压测直接验证。

## 理由

- **将多形态外观预编译为共享几何体 + 单实例化图集**：避免每辆车实例化独立材质或在 60 倍速回放中触发纹理重绘与 GC 抖动。
- **同节点散列 + 充电位对齐**：确保 `t = 0` 全部 10 辆车同时停驻起运节点或同时占用 3 个充电位时视觉清晰无穿模。

## 影响

- 新增 `web/src/features/scene3d/{vehicleMotion,vehicleParts,socAtlas,FleetVehicles3D}` 及测试 `vehicleMotion.test.ts`、`socAtlas.test.ts`、`FleetVehicles3D.test.tsx`。
- 更新 `web/src/features/scene3d/{PortSceneCanvas,PortSceneView}.tsx`、`web/src/pages/console/ConsolePage.tsx`、`web/e2e/scene3d.spec.ts` 与 `PortSceneView.test.tsx`。
- 入口首包零增量（所有集卡三维资源仅随 `PortSceneCanvas` 懒加载块 `23.57 kB` 按需加载）。

## 验收证据（2026-12-15，开发机，Windows 11 + 容器栈）

- **前端单测与覆盖率**：`pnpm test:coverage` 通过 `68 passed (13 files)`（语句 `95.14%` / 分支 `85.58%` / 函数 `95.59%` / 行 `95.66%`）；`FleetVehicles3D.test.tsx` 实测回放时钟推进与到达事件注入下 React 重渲染次数保持 `1`。
- **生产构建**：`pnpm build` 零 `> 500 kB` 警告，`PortSceneCanvas` 懒加载块为 `23.57 kB`（gzip `8.67 kB`）。
- **60 倍速真实运行 E2E 与长任务检测**：`pnpm test:e2e` 通过 `13 passed (12.6s)`；针对基于 `S001` 真实推进 480 分钟的 `rolling_heuristic` 运行开启 `speed=60` 回放（10 辆电动集卡同步动画），在 `ANGLE (Intel(R) Iris(R) Xe Graphics Direct3D11)` 上实测 `60.33 FPS`（2 秒 121 帧，最大帧间隔 `16.8 ms`），`PerformanceObserver({ entryTypes: ["longtask"] })` 录得超过 50 ms 主线程长任务为 `0`（`longTasks: []`）。
