# 0001 TypeScript 全仓统一到 6.0 线

- 状态：已采纳
- 日期：2026-12-12

## 问题

方案第一章要求 TypeScript 全仓统一，同时留了一个待确认点：两个参考项目分别用 6.0 和 7.0，7.0 是新的原生编译器线，升级前要先确认 ESLint 和 IDE 插件是否兼容。

## 选择

全仓使用 TypeScript 6.0.x，当前固定为 6.0.3。不采用 7.0.x。

## 理由

本项目的 lint 工具是 ESLint 10 加 typescript-eslint。截至 2026-12-12，typescript-eslint 8.75.0 声明的 peer 范围是 `typescript >=4.8.4 <6.1.0`，不包含 7.x。选 7.0 就等于放弃受支持的类型感知 lint 规则，代价高于新编译器带来的收益。

6.0.3 是 6.0 线的最新版本，Vite 8.4、React 19.3、ESLint 10 及其插件都与它兼容，本地已跑通类型检查、lint 和构建。

## 影响

- `web/package.json` 把 `typescript` 固定在 `6.0.3`，不用 `^` 范围，避免无意中跨到大版本。
- typescript-eslint 支持 7.x 之后再评估升级，届时全仓一次切换。
- `openapi-typescript` 7.13.0 声明的 peer 是 `typescript ^5.x`，在 6.0 下属于范围外组合。它在接入契约生成时实测，结果记入当时的决策记录。
