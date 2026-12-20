import { type ComponentType, lazy, type ReactNode, Suspense } from "react";

// Module-level lazy route components preserve React identity across renders while splitting route chunks.
export const LazyReplayPage = lazy((): Promise<{ default: ComponentType }> =>
  import("@/pages/replay/ReplayPage").then((m) => ({ default: m.ReplayPage })),
);
export const LazyChargingPage = lazy((): Promise<{ default: ComponentType }> =>
  import("@/pages/charging/ChargingPage").then((m) => ({ default: m.ChargingPage })),
);
export const LazyEvaluationPage = lazy((): Promise<{ default: ComponentType }> =>
  import("@/pages/evaluation/EvaluationPage").then((m) => ({ default: m.EvaluationPage })),
);

export const LazyCompare = lazy(() => import("@/pages/Compare"));
export const LazyOverview = lazy(() => import("@/pages/Overview"));

export function LazyRoute({ children, fallback }: { children: ReactNode; fallback?: ReactNode }) {
  return (
    <Suspense
      fallback={
        fallback ?? (
          <div data-testid="route-lazy-loading" style={{ padding: 24, color: "#64748B" }}>
            正在加载页面内容，请稍候…
          </div>
        )
      }
    >
      {children}
    </Suspense>
  );
}
