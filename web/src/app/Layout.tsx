import { Link, NavLink, Outlet, useLocation } from "react-router";
import { Layout as AntLayout, Menu, type MenuProps } from "antd";

import { Crash } from "@/app/Crash";
import { ErrorBoundary } from "@/app/ErrorBoundary";
import { pageAt, PAGES } from "@/app/pages";
import { SessionStatus } from "@/app/SessionStatus";
import { APP_TITLE } from "@/shared/title";

const { Header, Sider, Content } = AntLayout;

/** What every page is shown inside: the name of the application, the menu, and the page. */
export function Layout() {
  const { pathname } = useLocation();
  const current = pageAt(pathname);
  const items: MenuProps["items"] = PAGES.map((page) => ({
    key: page.key,
    icon: page.icon,
    // The link of the page that is shown says so, for whoever cannot see the highlight.
    label: (
      <NavLink end={page.path === "/"} to={page.path}>
        {page.label}
      </NavLink>
    ),
  }));

  return (
    <AntLayout className="shell">
      <Sider breakpoint="lg" collapsedWidth="0" theme="light" className="shell-sider">
        <Menu items={items} mode="inline" selectedKeys={current ? [current.key] : []} />
      </Sider>
      <AntLayout>
        <Header className="shell-header">
          <h1 className="shell-title">
            <Link to="/">{APP_TITLE}</Link>
          </h1>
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
