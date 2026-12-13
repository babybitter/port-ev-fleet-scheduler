import { useEffect } from "react";

import { APP_TITLE, titleOf } from "@/shared/title";

/** Name the page in the title of the tab, and give the title back when the page goes. */
export function usePageTitle(page: string): void {
  useEffect(() => {
    document.title = titleOf(page);
    return () => {
      document.title = APP_TITLE;
    };
  }, [page]);
}
