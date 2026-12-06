import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import type { BenchmarkLiveState, BenchmarkRun } from "@/api/types";

/**
 * Streams real-time benchmark pipeline telemetry via SSE while a run is queued or running.
 * Falls back cleanly to TanStack Query polling if the stream drops or EventSource is unavailable.
 */
export function useBenchmarkStream({
  runId,
  status,
  queryKey,
  onTerminal,
}: {
  runId?: string;
  status?: BenchmarkRun["status"];
  queryKey: readonly unknown[];
  onTerminal?: () => void;
}) {
  const qc = useQueryClient();
  const [connected, setConnected] = useState(false);

  const shouldStream = Boolean(runId) && (status === "queued" || status === "running" || status === undefined);

  useEffect(() => {
    if (!runId || !shouldStream || typeof EventSource === "undefined") {
      setConnected(false);
      return;
    }

    const url = `/api/v1/benchmark/runs/${encodeURIComponent(runId)}/stream`;
    const es = new EventSource(url, { withCredentials: true });

    const mergeLive = (patch: {
      progress?: BenchmarkRun["progress"];
      live?: BenchmarkLiveState;
      activeQuery?: { index: number; query: string };
    }) => {
      qc.setQueryData<BenchmarkRun>(queryKey, (prev) => {
        if (!prev) return prev;
        const nextLive = patch.live
          ? patch.live
          : patch.activeQuery && prev.live
            ? {
                ...prev.live,
                stage: "querying" as const,
                active_item: patch.activeQuery.query,
                active_index: patch.activeQuery.index,
              }
            : prev.live;
        return {
          ...prev,
          status: prev.status === "queued" ? "running" : prev.status,
          progress: patch.progress ?? prev.progress,
          live: nextLive,
        };
      });
    };

    es.onopen = () => setConnected(true);

    es.addEventListener("snapshot", (ev) => {
      try {
        const full = JSON.parse((ev as MessageEvent).data) as BenchmarkRun;
        qc.setQueryData(queryKey, full);
        if (full.status === "completed" || full.status === "failed") {
          es.close();
          setConnected(false);
          onTerminal?.();
        }
      } catch {
        // Ignore malformed frame
      }
    });

    const handleProgressEvent = (ev: Event) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data) as {
          progress?: BenchmarkRun["progress"];
          live?: BenchmarkLiveState;
        };
        mergeLive(data);
      } catch {
        // Ignore malformed frame
      }
    };

    es.addEventListener("stage", handleProgressEvent);
    es.addEventListener("doc_indexed", handleProgressEvent);
    es.addEventListener("query_completed", handleProgressEvent);

    es.addEventListener("query_started", (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data) as {
          index: number;
          query: string;
          progress?: BenchmarkRun["progress"];
        };
        mergeLive({
          progress: data.progress,
          activeQuery: { index: data.index, query: data.query },
        });
      } catch {
        // Ignore malformed frame
      }
    });

    const handleTerminal = (ev: Event) => {
      try {
        const full = JSON.parse((ev as MessageEvent).data) as BenchmarkRun;
        qc.setQueryData(queryKey, full);
      } catch {
        // Ignore malformed frame
      } finally {
        es.close();
        setConnected(false);
        onTerminal?.();
      }
    };

    es.addEventListener("completed", handleTerminal);
    es.addEventListener("failed", handleTerminal);

    es.onerror = () => {
      setConnected(false);
      es.close();
    };

    return () => {
      es.close();
      setConnected(false);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId, shouldStream]);

  return { connected };
}
