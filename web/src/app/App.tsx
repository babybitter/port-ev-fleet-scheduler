import { useState } from "react";
import { RouterProvider } from "react-router";

import { Crash } from "@/app/Crash";
import { ErrorBoundary } from "@/app/ErrorBoundary";
import { Providers } from "@/app/providers";
import { createRouter } from "@/app/router";

/**
 * The application: what surrounds every page, and the pages themselves behind
 * the router. A failure outside the pages is caught here, so that a page is
 * never left blank without a word.
 */
export function App() {
  const [router] = useState(createRouter);
  return (
    <ErrorBoundary fallback={(error, reset) => <Crash error={error} onRetry={reset} />}>
      <Providers>
        <RouterProvider router={router} />
      </Providers>
    </ErrorBoundary>
  );
}
