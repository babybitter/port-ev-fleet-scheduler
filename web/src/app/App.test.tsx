import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/features/scene3d/PortSceneCanvas", () => ({
  default: () => <div data-testid="mock-port-canvas" />,
}));

import { App } from "@/app/App";
import { PAGES, type Page } from "@/app/pages";
import { json, OPERATOR, refused, stubApi } from "@/test/api";
import { RETRY } from "@/test/labels";
import { APP_TITLE, titleOf } from "@/shared/title";

function heading(level: 1 | 2): string | null | undefined {
  return screen.getByRole("heading", { level }).textContent;
}

beforeEach(() => {
  window.history.replaceState({}, "", "/");
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("the shell", () => {
  it("carries the name of the application, a menu with every page, and the first page", async () => {
    stubApi();
    render(<App />);

    expect(heading(1)).toContain("港区电动集卡");
    expect(heading(2)).toBe("调度台");
    for (const page of PAGES) {
      expect(screen.getByRole("link", { name: page.label })).toBeDefined();
    }
    expect(screen.getByRole("link", { name: APP_TITLE }).getAttribute("href")).toBe("/");
    // The page opens a session with the API when it is first shown, and says of what kind.
    expect(await screen.findByText("操作员会话")).toBeDefined();
  });

  it.each(PAGES.map((page) => [page.label, page] as const))(
    "leads to $label at its address, marks it in the menu and names it in the tab",
    async (_label, page: Page) => {
      stubApi();
      render(<App />);
      await screen.findByText("操作员会话");

      fireEvent.click(screen.getByRole("link", { name: page.label }));

      expect((await screen.findByRole("heading", { level: 2 })).textContent).toBe(page.label);
      expect(window.location.pathname).toBe(page.path);
      expect(document.title).toBe(titleOf(page.label));
      expect((await screen.findByRole("link", { current: "page" })).textContent).toBe(page.label);
      // The name of the application stays, and so does the session.
      expect(heading(1)).toContain("港区电动集卡");
      expect(screen.getByText("操作员会话")).toBeDefined();
    },
  );

  it("says of a page that it is still being built, instead of pretending it is there", async () => {
    stubApi();
    render(<App />);
    await screen.findByText("操作员会话");

    fireEvent.click(screen.getByRole("link", { name: "评估实验室" }));
    expect(await screen.findByTestId("eval-launch-card")).toBeDefined();
    expect(heading(2)).toBe("评估实验室");
  });

  it("says there is no such page at an address that is no page, and the way back", async () => {
    window.history.replaceState({}, "", "/nowhere");
    stubApi();
    render(<App />);

    expect(await screen.findByText("页面不存在")).toBeDefined();
    expect(screen.getByText("没有 /nowhere 这一页。")).toBeDefined();
    expect(document.title).toBe(titleOf("页面不存在"));
    expect(screen.queryByRole("link", { current: "page" })).toBeNull();

    fireEvent.click(screen.getByRole("link", { name: "回到调度台" }));
    expect(heading(2)).toBe("调度台");
  });

  it("goes on showing the pages when the API cannot be reached, and asks again when told", async () => {
    let reachable = false;
    stubApi(() => (reachable ? json(OPERATOR) : Promise.reject(new TypeError("Failed to fetch"))));
    render(<App />);

    // The page asks the API once more before it gives up: that takes about a second.
    expect(
      await screen.findByText("连不上 API：页面可以看，改动无法提交。", {}, { timeout: 4000 }),
    ).toBeDefined();
    expect(heading(2)).toBe("调度台");
    fireEvent.click(screen.getByRole("link", { name: "回放台" }));
    expect((await screen.findByRole("heading", { level: 2 })).textContent).toBe("回放台");

    reachable = true;
    fireEvent.click(screen.getByRole("button", { name: RETRY }));
    expect(await screen.findByText("操作员会话")).toBeDefined();
  });

  it("shows what the API said when it refused a session", async () => {
    stubApi(() =>
      refused("rate_limited", "The limit of open sessions is reached.", 429, "c41d80a7b3f94e62"),
    );
    render(<App />);

    expect(
      await screen.findByText("会话没有打开：The limit of open sessions is reached."),
    ).toBeDefined();
    expect(heading(2)).toBe("调度台");
  });

  it("toggles collapsible desktop sidebar, persists preference, and keeps menu links reachable", async () => {
    window.localStorage.removeItem("portev.siderCollapsed");
    const origWidth = window.innerWidth;
    stubApi();
    render(<App />);
    await screen.findByText("操作员会话");

    const toggleBtn = screen.getByTestId("sider-toggle-btn");
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("true");

    fireEvent.click(toggleBtn);
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("false");
    expect(window.localStorage.getItem("portev.siderCollapsed")).toBe("1");
    for (const page of PAGES) {
      expect(screen.getByRole("link", { name: page.label })).toBeDefined();
    }

    fireEvent.click(toggleBtn);
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("true");
    expect(window.localStorage.getItem("portev.siderCollapsed")).toBe("0");

    // Verify private/restricted localStorage failure never crashes layout toggle
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });
    fireEvent.click(toggleBtn);
    expect(toggleBtn.getAttribute("aria-expanded")).toBe("false");

    Object.defineProperty(window, "innerWidth", { value: origWidth, configurable: true });
    window.localStorage.removeItem("portev.siderCollapsed");
  });

  it("collapses sidebar to 0px below lg breakpoint without overwriting desktop preference", async () => {
    window.localStorage.setItem("portev.siderCollapsed", "0");
    const origWidth = window.innerWidth;
    const origMatchMedia = window.matchMedia;
    Object.defineProperty(window, "innerWidth", { value: 800, configurable: true });
    Object.defineProperty(window, "matchMedia", {
      writable: true,
      configurable: true,
      value: (query: string) => ({
        matches: query.includes("max-width"),
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(),
      }),
    });
    try {
      stubApi();
      render(<App />);
      await screen.findByText("操作员会话");
      const toggleBtn = screen.getByTestId("sider-toggle-btn");
      expect(toggleBtn.getAttribute("aria-expanded")).toBe("false");
      fireEvent.click(toggleBtn);
      expect(toggleBtn.getAttribute("aria-expanded")).toBe("true");
      // Navigating to another route automatically closes compact overlay menu
      fireEvent.click(screen.getByRole("link", { name: "回放台" }));
      expect((await screen.findByRole("heading", { level: 2 })).textContent).toBe("回放台");
      expect(toggleBtn.getAttribute("aria-expanded")).toBe("false");
      // Desktop preference remains untouched ("0")
      expect(window.localStorage.getItem("portev.siderCollapsed")).toBe("0");
    } finally {
      Object.defineProperty(window, "innerWidth", { value: origWidth, configurable: true });
      Object.defineProperty(window, "matchMedia", {
        writable: true,
        configurable: true,
        value: origMatchMedia,
      });
      window.localStorage.removeItem("portev.siderCollapsed");
    }
  });
});
