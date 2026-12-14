import type { ReplayFetcher } from "@/features/world";
import { readRunEvents, readRunSnapshot } from "@/shared/api/client";
import type { EventPage } from "@/shared/api/generated/event-page.v1";
import type { Snapshot } from "@/shared/api/generated/snapshot.v1";

/**
 * Client-side caching wrapper over snapshot + event endpoints so timeline scrubbing across
 * completed runs resolves in single-digit milliseconds while still honoring generation drops.
 */
export function createCachedReplayFetcher(): ReplayFetcher & { clear: (runId?: string) => void } {
  const fullEventPages = new Map<string, EventPage>();
  const snapshotCache = new Map<string, Snapshot | null>();

  return {
    clear(runId?: string) {
      if (runId === undefined) {
        fullEventPages.clear();
        snapshotCache.clear();
        return;
      }
      for (const key of fullEventPages.keys()) {
        if (key.startsWith(`${runId}:`)) {
          fullEventPages.delete(key);
        }
      }
      for (const key of snapshotCache.keys()) {
        if (key.startsWith(`${runId}:`)) {
          snapshotCache.delete(key);
        }
      }
    },

    async readRunSnapshot(runId, options) {
      const bucket = options?.atMin !== undefined ? Math.floor(options.atMin) : "latest";
      const key = `${runId}:snap:${options?.snapshotSeq ?? bucket}`;
      if (snapshotCache.has(key)) {
        return snapshotCache.get(key) ?? null;
      }
      try {
        const snap = await readRunSnapshot(runId, options);
        snapshotCache.set(key, snap);
        return snap;
      } catch {
        snapshotCache.set(key, null);
        return null;
      }
    },

    async readRunEvents(runId, afterSeq = 0, limit = 2000) {
      const key = `${runId}:ev:${afterSeq}:${limit}`;
      const cached = fullEventPages.get(key);
      if (cached && cached.events.length > 0 && cached.events.length < limit) {
        // Complete tail page already loaded for this run.
        return cached;
      }
      const firstPage = await readRunEvents(runId, afterSeq, limit);
      const merged = [...firstPage.events];
      let cursor = merged.length > 0 ? merged[merged.length - 1]!.seq : afterSeq;
      let lastSeq = firstPage.last_seq;

      // Paginate automatically when a run exceeds a single page limit (e.g. > 2000 events).
      while (cursor < lastSeq && merged.length < 10000) {
        const nextPage = await readRunEvents(runId, cursor, limit);
        if (nextPage.events.length === 0) {
          break;
        }
        merged.push(...nextPage.events);
        cursor = nextPage.events[nextPage.events.length - 1]!.seq;
        lastSeq = nextPage.last_seq;
      }

      const full: EventPage = {
        run_id: firstPage.run_id,
        after_seq: firstPage.after_seq,
        last_seq: lastSeq,
        events: merged,
      };
      if (merged.length > 0 && cursor >= lastSeq) {
        fullEventPages.set(key, full);
      }
      return full;
    },
  };
}
