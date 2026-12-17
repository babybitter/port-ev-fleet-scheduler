import type { ReplayFetcher } from "@/features/world";
import { ApiError, readRunEvents, readRunSnapshot } from "@/shared/api/client";
import type { EventPage } from "@/shared/api/generated/event-page.v1";
import type { Snapshot } from "@/shared/api/generated/snapshot.v1";

/**
 * Client-side caching wrapper over snapshot + event endpoints so timeline scrubbing across
 * completed runs resolves in single-digit milliseconds while still honoring generation drops.
 *
 * - Never reuses a cached snapshot whose `sim_time_min > requested atMin` (prevents backward
 *   scrub within the same minute bucket from pulling future state).
 * - Caches explicit HTTP 404 ("no snapshot at or before t") as `null`, while rethrowing
 *   transient 5xx/network errors so failures are never cached as "no snapshot".
 */
export function createCachedReplayFetcher(): ReplayFetcher & { clear: (runId?: string) => void } {
  const fullEventPages = new Map<string, EventPage>();
  const snapshotBucketCache = new Map<string, Snapshot | null>();
  const latestSnapshotSeqCache = new Map<string, Snapshot>();

  return {
    clear(runId?: string) {
      if (runId === undefined) {
        fullEventPages.clear();
        snapshotBucketCache.clear();
        latestSnapshotSeqCache.clear();
        return;
      }
      for (const key of fullEventPages.keys()) {
        if (key.startsWith(`${runId}:`)) {
          fullEventPages.delete(key);
        }
      }
      for (const key of snapshotBucketCache.keys()) {
        if (key.startsWith(`${runId}:`)) {
          snapshotBucketCache.delete(key);
        }
      }
      for (const key of latestSnapshotSeqCache.keys()) {
        if (key.startsWith(`${runId}:`)) {
          latestSnapshotSeqCache.delete(key);
        }
      }
    },

    async readRunSnapshot(runId, options) {
      if (options?.snapshotSeq !== undefined) {
        const seqKey = `${runId}:snap:seq:${options.snapshotSeq}`;
        if (snapshotBucketCache.has(seqKey)) {
          return snapshotBucketCache.get(seqKey) ?? null;
        }
        try {
          const snap = await readRunSnapshot(runId, options);
          snapshotBucketCache.set(seqKey, snap);
          return snap;
        } catch (err) {
          if (err instanceof ApiError && err.status === 404) {
            snapshotBucketCache.set(seqKey, null);
            return null;
          }
          throw err;
        }
      }

      if (options?.atMin !== undefined) {
        const atMin = options.atMin;
        const bucket = Math.floor(atMin);
        const key = `${runId}:snap:min:${bucket}`;
        if (snapshotBucketCache.has(key)) {
          const cached = snapshotBucketCache.get(key) ?? null;
          // Reuse only when cached snapshot is valid for every timestamp in this bucket <= cached.sim_time_min
          // (or when cached is null, meaning no snapshot exists at or before the earlier query in this minute).
          if (cached === null || cached.sim_time_min <= atMin) {
            return cached;
          }
        }
        try {
          const snap = await readRunSnapshot(runId, options);
          // Guard against a backend returning a snapshot strictly after requested atMin.
          const safeSnap = snap.sim_time_min <= atMin ? snap : null;
          const prev = snapshotBucketCache.get(key);
          // Keep the earliest safe upper bound if multiple queries hit the same minute bucket.
          if (prev === undefined) {
            snapshotBucketCache.set(key, safeSnap);
          } else if (
            prev !== null &&
            safeSnap !== null &&
            safeSnap.sim_time_min < prev.sim_time_min
          ) {
            snapshotBucketCache.set(key, safeSnap);
          }
          return safeSnap;
        } catch (err) {
          if (err instanceof ApiError && err.status === 404) {
            snapshotBucketCache.set(key, null);
            return null;
          }
          throw err;
        }
      }

      const latestKey = `${runId}:snap:latest`;
      if (latestSnapshotSeqCache.has(latestKey)) {
        return latestSnapshotSeqCache.get(latestKey) ?? null;
      }
      try {
        const snap = await readRunSnapshot(runId, options);
        latestSnapshotSeqCache.set(latestKey, snap);
        return snap;
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) {
          return null;
        }
        throw err;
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
