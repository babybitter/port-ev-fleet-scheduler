import { useQuery } from "@tanstack/react-query";

import { ApiError, openSession } from "@/shared/api/client";

/** The session the page has with the API, opened when the page is first shown. */
export function useSession() {
  return useQuery({
    queryKey: ["session"],
    queryFn: () => openSession(),
    // A session lasts a day; the page does not ask for it again.
    staleTime: Infinity,
    // Once more when the API may come back: not for a refusal, which is final.
    retry: (failures, error) =>
      failures < 1 && !(error instanceof ApiError && error.status > 0 && error.status < 500),
  });
}
