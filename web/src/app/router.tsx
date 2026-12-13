import { createBrowserRouter, type RouteObject } from "react-router";

import { Layout } from "@/app/Layout";
import { PAGES } from "@/app/pages";
import { RouteError } from "@/app/RouteError";
import { NotFoundPage } from "@/pages/NotFoundPage";

const pageRoutes: RouteObject[] = PAGES.map((page) =>
  page.path === "/"
    ? { index: true, element: page.element }
    : { path: page.path.slice(1), element: page.element },
);

/** The routes of the application: every page inside the layout, and a page for what is no page. */
export function createRouter() {
  return createBrowserRouter([
    {
      path: "/",
      element: <Layout />,
      errorElement: <RouteError />,
      children: [...pageRoutes, { path: "*", element: <NotFoundPage /> }],
    },
  ]);
}
