import { fireEvent, render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Crash } from "@/app/Crash";
import { ErrorBoundary } from "@/app/ErrorBoundary";
import { Layout } from "@/app/Layout";
import { Providers } from "@/app/providers";
import { RouteError } from "@/app/RouteError";
import { ReplayPage } from "@/pages/replay/ReplayPage";
import { stubApi } from "@/test/api";
import { RETRY } from "@/test/labels";

vi.mock("@/features/scene3d/PortSceneCanvas", () => ({
  default: function MockPortSceneCanvas() {
    return <div data-testid="mock-port-scene-canvas" />;
  },
}));

/** A part of the page that fails to render when told to. */
function Scene({ fails }: { fails: boolean }) {
  if (fails) {
    throw new Error("场景渲染失败");
  }
  return <p>场景</p>;
}

const FAILED = "这一部分没能显示出来";

function guarded(fails: boolean) {
  return (
    <ErrorBoundary fallback={(error, reset) => <Crash error={error} onRetry={reset} />}>
      <Scene fails={fails} />
    </ErrorBoundary>
  );
}

beforeEach(() => {
  // React reports a failed render to the console; the tests know, and look at the page.
  vi.spyOn(console, "error").mockImplementation(() => undefined);
  stubApi();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("a part of the page that fails to render", () => {
  it("is replaced by words that say what went wrong, and can be shown again", () => {
    const { rerender } = render(guarded(true));

    expect(screen.getByText(FAILED)).toBeDefined();
    expect(screen.getByText("场景渲染失败")).toBeDefined();
    expect(screen.queryByText("场景")).toBeNull();

    // The part gets better on its own, but nothing is shown again until it is asked for.
    rerender(guarded(false));
    expect(screen.getByText(FAILED)).toBeDefined();

    fireEvent.click(screen.getByRole("button", { name: RETRY }));
    expect(screen.getByText("场景")).toBeDefined();
    expect(screen.queryByText(FAILED)).toBeNull();
  });

  it("leaves the rest of the page alone", () => {
    render(
      <div>
        <p>这一部分很好</p>
        {guarded(true)}
      </div>,
    );

    expect(screen.getByText("这一部分很好")).toBeDefined();
    expect(screen.getByText(FAILED)).toBeDefined();
  });

  it("offers to reload the page, and another way when there is one", () => {
    render(<Crash error={new Error("场景渲染失败")} back={<p>另一条路</p>} />);

    expect(screen.getByRole("button", { name: "重新加载页面" })).toBeDefined();
    expect(screen.getByText("另一条路")).toBeDefined();
    expect(screen.queryByRole("button", { name: RETRY })).toBeNull();
  });
});

describe("a page that fails inside the layout", () => {
  it("leaves the menu standing, so that another page can be gone to", async () => {
    const router = createMemoryRouter(
      [
        {
          path: "/",
          element: <Layout />,
          children: [
            { index: true, element: <Scene fails /> },
            { path: "replay", element: <ReplayPage /> },
          ],
        },
      ],
      { initialEntries: ["/"] },
    );
    render(
      <Providers>
        <RouterProvider router={router} />
      </Providers>,
    );

    expect(await screen.findByText(FAILED)).toBeDefined();
    expect(screen.getByText("场景渲染失败")).toBeDefined();
    expect(screen.getByRole("heading", { level: 1 }).textContent).toContain("港区电动集卡");

    // Another page is shown in its place, with nothing of the failure left.
    fireEvent.click(screen.getByRole("link", { name: "回放台" }));
    expect((await screen.findByRole("heading", { level: 2 })).textContent).toBe("回放台");
    expect(screen.queryByText(FAILED)).toBeNull();
  });

  it("is caught by the router itself when it fails outside the layout", async () => {
    const router = createMemoryRouter([
      { path: "/", element: <Scene fails />, errorElement: <RouteError /> },
    ]);
    render(
      <Providers>
        <RouterProvider router={router} />
      </Providers>,
    );

    expect(await screen.findByText(FAILED)).toBeDefined();
    expect(screen.getByText("场景渲染失败")).toBeDefined();
    expect(screen.getByRole("link", { name: "回到调度台" })).toBeDefined();
  });
});
