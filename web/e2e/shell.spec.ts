import { expect, test, type Locator, type Page } from "@playwright/test";

// What a person sees of the shell, in a browser, against the stack that serves
// it. Nothing is imported from the application: the words here are the words on
// the page, so that a change to them is a change a test has to agree with.

const APP = "港区电动集卡任务派发与协同充电调度";
const PAGES = [
  { label: "调度台", path: "/" },
  { label: "回放台", path: "/replay" },
  { label: "充电配置", path: "/charging" },
  { label: "评估实验室", path: "/evaluation" },
] as const;

/** The link of the page that is shown, marked for whoever cannot see the highlight of the menu. */
function marked(page: Page): Locator {
  return page.locator('.shell-sider a[aria-current="page"]');
}

/** The page opens a session with the API when it is first shown, and says of what kind. */
async function opened(page: Page) {
  await expect(page.getByText("调度操作员会话")).toBeVisible();
}

test.use({
  // Wide enough for the menu: below 992 pixels it folds away.
  viewport: { width: 1280, height: 800 },
});

test("carries the name of the application, a menu with every page, the first page and a session", async ({
  page,
}) => {
  const said: string[] = [];
  page.on("pageerror", (error) => said.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error") said.push(message.text());
  });

  const response = await page.goto("/");

  expect(response?.status()).toBe(200);
  await expect(page).toHaveTitle(`调度台 · ${APP}`);
  await expect(page.getByRole("heading", { level: 1 })).toContainText("港区电动集卡");
  await expect(page.getByRole("heading", { level: 2 })).toHaveText("调度台");
  for (const { label } of PAGES) {
    await expect(page.getByRole("link", { name: label })).toBeVisible();
  }
  await expect(page.getByRole("link", { name: APP })).toHaveAttribute("href", "/");
  await opened(page);
  // Nothing failed in the page: no exception, no request the browser gave up on.
  expect(said).toEqual([]);
});

for (const { label, path } of PAGES) {
  test(`leads to ${label} from the menu, marks it there and names it in the tab`, async ({
    page,
  }) => {
    // From another page, so that something is gone through.
    await page.goto(path === "/" ? PAGES[1].path : "/");
    await opened(page);

    await page.getByRole("link", { name: label }).click();

    await expect(page).toHaveURL(`${test.info().project.use.baseURL}${path}`);
    await expect(page.getByRole("heading", { level: 2 })).toHaveText(label);
    await expect(page).toHaveTitle(`${label} · ${APP}`);
    await expect(marked(page)).toHaveText(label);
    // The name of the application stays, and so does the session.
    await expect(page.getByRole("heading", { level: 1 })).toContainText("港区电动集卡");
    await expect(page.getByText("操作员会话")).toBeVisible();
  });

  test(`opens ${label} straight from its address`, async ({ page }) => {
    const response = await page.goto(path);

    expect(response?.status()).toBe(200);
    await expect(page.getByRole("heading", { level: 2 })).toHaveText(label);
    await expect(marked(page)).toHaveText(label);
    await opened(page);
  });
}

test("says there is no such page at an address that is no page, and shows the way back", async ({
  page,
}) => {
  const response = await page.goto("/nowhere");

  expect(response?.status()).toBe(200);
  await expect(page.getByText("页面不存在")).toBeVisible();
  await expect(
    page.getByText("未找到地址 /nowhere 对应的页面，请检查链接或返回调度台。"),
  ).toBeVisible();
  await expect(page).toHaveTitle(`页面不存在 · ${APP}`);
  await expect(marked(page)).toHaveCount(0);

  await page.getByRole("link", { name: "回到调度台" }).click();

  await expect(page.getByRole("heading", { level: 2 })).toHaveText("调度台");
  await expect(marked(page)).toHaveText("调度台");
});

test("goes on showing the pages when the API cannot be reached, and asks again when told", async ({
  page,
}) => {
  let reachable = false;
  await page.route("**/api/v1/session", (route) => {
    return reachable ? route.continue() : route.abort("connectionrefused");
  });

  await page.goto("/");

  // The page asks the API once more before it says so; that takes about a second.
  await expect(page.getByText(/会话未能建立：暂时无法连接后台服务/)).toBeVisible({
    timeout: 10_000,
  });
  await expect(page.getByRole("heading", { level: 2 })).toHaveText("调度台");
  await page.getByRole("link", { name: "回放台" }).click();
  await expect(page.getByRole("heading", { level: 2 })).toHaveText("回放台");

  reachable = true;
  await page.getByRole("button", { name: /^重\s*试$/ }).click();

  await expect(page.getByText("调度操作员会话")).toBeVisible();
});
