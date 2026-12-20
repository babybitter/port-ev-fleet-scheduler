import { MenuFoldOutlined, MenuUnfoldOutlined } from "@ant-design/icons";
import { Layout as AntLayout, Button, Menu, Tooltip, type MenuProps } from "antd";
import { useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router";

import { Crash } from "@/app/Crash";
import { ErrorBoundary } from "@/app/ErrorBoundary";
import { pageAt, PAGES } from "@/app/pages";
import { SessionStatus } from "@/app/SessionStatus";
import { APP_TITLE } from "@/shared/title";

const { Header, Sider, Content } = AntLayout;

const SIDER_COLLAPSED_STORAGE_KEY = "portev.siderCollapsed";

function readDesktopCollapsedPref(): boolean {
  try {
    return (
      typeof window !== "undefined" &&
      window.localStorage.getItem(SIDER_COLLAPSED_STORAGE_KEY) === "1"
    );
  } catch {
    return false;
  }
}

function writeDesktopCollapsedPref(collapsed: boolean): void {
  try {
    if (typeof window !== "undefined") {
      window.localStorage.setItem(SIDER_COLLAPSED_STORAGE_KEY, collapsed ? "1" : "0");
    }
  } catch {
    // Ignore storage restriction in private/sandboxed environments.
  }
}

/** What every page is shown inside: the name of the application, the menu, and the page. */
export function Layout() {
  const { pathname } = useLocation();
  const current = pageAt(pathname);

  const [desktopCollapsed, setDesktopCollapsed] = useState<boolean>(readDesktopCollapsedPref);
  const [isCompactScreen, setIsCompactScreen] = useState<boolean>(() =>
    typeof window !== "undefined" ? window.innerWidth < 992 : false,
  );
  const [compactOpen, setCompactOpen] = useState<boolean>(false);
  const [prevPathname, setPrevPathname] = useState<string>(pathname);

  // Close compact overlay drawer immediately on route transitions (including returning to a prior route).
  if (prevPathname !== pathname) {
    setPrevPathname(pathname);
    if (compactOpen) {
      setCompactOpen(false);
    }
  }

  const collapsed = isCompactScreen ? !compactOpen : desktopCollapsed;

  const handleToggleSider = () => {
    if (isCompactScreen) {
      setCompactOpen((prev) => !prev);
      return;
    }
    setDesktopCollapsed((prev) => {
      const next = !prev;
      writeDesktopCollapsedPref(next);
      return next;
    });
  };

  const items: MenuProps["items"] = PAGES.map((page) => ({
    key: page.key,
    icon: (
      <span
        title={collapsed && !isCompactScreen ? page.label : undefined}
        aria-hidden="true"
        style={{ display: "inline-flex", alignItems: "center" }}
      >
        {page.icon}
      </span>
    ),
    title: page.label,
    // Keep accessible link text mounted when collapsed so keyboard, screen readers, and selectors always find it.
    label: (
      <NavLink end={page.path === "/"} to={page.path} aria-label={page.label}>
        {page.label}
      </NavLink>
    ),
  }));

  return (
    <AntLayout className="shell">
      <Sider
        breakpoint="lg"
        width={208}
        collapsedWidth={isCompactScreen ? 0 : 64}
        collapsed={collapsed}
        trigger={null}
        onBreakpoint={(broken) => {
          setIsCompactScreen(broken);
          if (broken) {
            setCompactOpen(false);
          }
        }}
        theme="dark"
        className="shell-sider"
      >
        <div className="shell-brand" aria-hidden="true">
          <span className="shell-brand-badge">EV</span>
          {!collapsed && <span className="shell-brand-text">港区协同调度</span>}
        </div>
        <Menu
          theme="dark"
          items={items}
          mode="inline"
          inlineCollapsed={collapsed && !isCompactScreen}
          selectedKeys={current ? [current.key] : []}
        />
      </Sider>
      <AntLayout className="shell-main">
        <Header className="shell-header">
          <div className="shell-header-left">
            <Tooltip title={collapsed ? "展开导航栏" : "收起导航栏"}>
              <Button
                type="text"
                size="small"
                className="shell-sider-toggle"
                data-testid="sider-toggle-btn"
                aria-label={collapsed ? "展开导航栏" : "收起导航栏"}
                aria-expanded={!collapsed}
                icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
                onClick={handleToggleSider}
              />
            </Tooltip>
            <h1 className="shell-title">
              <Link to="/">{APP_TITLE}</Link>
            </h1>
          </div>
          <Link className="competition-link" to="/compare?show=1">
            比赛演示
          </Link>
          <SessionStatus />
        </Header>
        <Content className="shell-content">
          {/* A page that fails to show leaves the menu standing, to go elsewhere.
              Another page gets a boundary of its own: what failed stays behind. */}
          <ErrorBoundary
            key={pathname}
            fallback={(error, reset) => <Crash error={error} onRetry={reset} />}
          >
            <Outlet />
          </ErrorBoundary>
        </Content>
      </AntLayout>
    </AntLayout>
  );
}
