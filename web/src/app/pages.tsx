import type { ReactNode } from "react";
import {
  ControlOutlined,
  DashboardOutlined,
  FundOutlined,
  SwapOutlined,
  ExperimentOutlined,
  PlayCircleOutlined,
  ThunderboltOutlined,
} from "@ant-design/icons";

import {
  LazyCompare,
  LazyOverview,
  LazyChargingPage,
  LazyEvaluationPage,
  LazyReplayPage,
  LazyRoute,
} from "@/app/LazyRoute";
import { ConsolePage } from "@/pages/console/ConsolePage";

export type Page = {
  /** What names the page where it is not shown in words. */
  key: string;
  /** Where the page lives, from the root of the application. */
  path: "/" | `/${string}`;
  /** What the page is called in the menu. */
  label: string;
  icon: ReactNode;
  element: ReactNode;
};

/** The pages of the application. The menu and the routes are both made from this. */
export const PAGES: readonly Page[] = [
  {
    key: "console",
    path: "/",
    label: "调度台",
    icon: <ControlOutlined />,
    element: <ConsolePage />,
  },
  {
    key: "replay",
    path: "/replay",
    label: "回放台",
    icon: <PlayCircleOutlined />,
    element: (
      <LazyRoute>
        <LazyReplayPage />
      </LazyRoute>
    ),
  },
  {
    key: "charging",
    path: "/charging",
    label: "充电配置",
    icon: <ThunderboltOutlined />,
    element: (
      <LazyRoute>
        <LazyChargingPage />
      </LazyRoute>
    ),
  },
  {
    key: "evaluation",
    path: "/evaluation",
    label: "评估实验室",
    icon: <ExperimentOutlined />,
    element: (
      <LazyRoute>
        <LazyEvaluationPage />
      </LazyRoute>
    ),
  },
  {
    key: "compare",
    path: "/compare",
    label: "双算法对比",
    icon: <SwapOutlined />,
    element: (
      <LazyRoute>
        <LazyCompare />
      </LazyRoute>
    ),
  },
  {
    key: "overview",
    path: "/overview",
    label: "工程总览",
    icon: <FundOutlined />,
    element: (
      <LazyRoute>
        <LazyOverview />
      </LazyRoute>
    ),
  },
  {
    key: "command",
    path: "/command",
    label: "指挥中心",
    icon: <DashboardOutlined />,
    element: (
      <LazyRoute>
        <LazyCompare command />
      </LazyRoute>
    ),
  },
];

/** The page an address belongs to; undefined for an address that is no page. */
export function pageAt(pathname: string): Page | undefined {
  return PAGES.find(
    (page) => page.path === pathname || (page.path !== "/" && pathname.startsWith(`${page.path}/`)),
  );
}
