import type { ReactNode } from "react";
import {
  ControlOutlined,
  ExperimentOutlined,
  PlayCircleOutlined,
  ThunderboltOutlined,
} from "@ant-design/icons";

import { ChargingPage } from "@/pages/charging/ChargingPage";
import { ConsolePage } from "@/pages/console/ConsolePage";
import { EvaluationPage } from "@/pages/evaluation/EvaluationPage";
import { ReplayPage } from "@/pages/replay/ReplayPage";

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
    element: <ReplayPage />,
  },
  {
    key: "charging",
    path: "/charging",
    label: "充电配置",
    icon: <ThunderboltOutlined />,
    element: <ChargingPage />,
  },
  {
    key: "evaluation",
    path: "/evaluation",
    label: "评估实验室",
    icon: <ExperimentOutlined />,
    element: <EvaluationPage />,
  },
];

/** The page an address belongs to; undefined for an address that is no page. */
export function pageAt(pathname: string): Page | undefined {
  return PAGES.find(
    (page) => page.path === pathname || (page.path !== "/" && pathname.startsWith(`${page.path}/`)),
  );
}
