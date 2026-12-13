import { isRouteErrorResponse, useRouteError } from "react-router";

import { BackToStart, Crash } from "@/app/Crash";
import { NotFoundPage } from "@/pages/NotFoundPage";

/**
 * What the router shows when its own work fails: the layout itself, or a page
 * that failed before it could be shown inside the layout. A page that fails
 * while it is shown is caught one level down, where the menu still stands.
 */
export function RouteError() {
  const error = useRouteError();
  if (isRouteErrorResponse(error) && error.status === 404) {
    return <NotFoundPage />;
  }
  const shown = isRouteErrorResponse(error)
    ? new Error(`${error.status} ${error.statusText}`)
    : error;
  return <Crash back={<BackToStart />} error={shown} />;
}
