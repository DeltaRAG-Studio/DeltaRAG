import { Activity, Clock, Image as ImageIcon, Layers, Type } from "lucide-react";
import type { FusionMode, SearchResponse, SearchTemporalMode } from "@/api/types";
import { Badge, Card } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, formatMs } from "@/lib/utils";

interface PrismRetrievalFlowProps {
  query: string;
  hasImage: boolean;
  temporalMode: SearchTemporalMode;
  fusionMode: FusionMode;
  treeBoost: boolean;
  isSearching: boolean;
  result: SearchResponse | null;
}

/**
 * Multi-Channel Retrieval Breakdown & Score Attribution Pipeline.
 * Shows live recall activity across Text Vector, Visual Multimodal, and BM25 channels,
 * stage timings, and stacked per-channel score contribution for Top-K results.
 */
export function PrismRetrievalFlow({
  query,
  hasImage,
  temporalMode,
  fusionMode,
  treeBoost,
  isSearching,
  result,
}: PrismRetrievalFlowProps) {
  const { t } = useI18n();

  if (!isSearching && !result) return null;

  const hits = result?.hits ?? [];
  const totalHits = Math.max(1, hits.length);
  const vecHits = hits.filter((h) => h.vector_score != null);
  const visHits = hits.filter((h) => h.visual_score != null || h.chunk.modality === "visual_region");
  const bm25Hits = hits.filter((h) => h.bm25_score != null);
  const topVec = vecHits.reduce((m, h) => Math.max(m, h.vector_score ?? 0), 0);
  const topVis = visHits.reduce((m, h) => Math.max(m, h.visual_score ?? 0), 0);
  const topBm25 = bm25Hits.reduce((m, h) => Math.max(m, h.bm25_score ?? 0), 0);

  const channels = [
    {
      id: "vector",
      label: t("atlas.rayVector"),
      icon: Type,
      count: vecHits.length,
      ratio: vecHits.length / totalHits,
      peak: topVec > 0 ? topVec.toFixed(3) : "—",
      color: "#3b82f6",
      active: isSearching || vecHits.length > 0,
    },
    {
      id: "visual",
      label: t("atlas.rayVisual"),
      icon: ImageIcon,
      count: visHits.length,
      ratio: visHits.length / totalHits,
      peak: topVis > 0 ? topVis.toFixed(3) : "—",
      color: "#f59e0b",
      active: isSearching || hasImage || visHits.length > 0,
    },
    {
      id: "bm25",
      label: t("atlas.rayBm25"),
      icon: Layers,
      count: bm25Hits.length,
      ratio: bm25Hits.length / totalHits,
      peak: topBm25 > 0 ? topBm25.toFixed(2) : "—",
      color: "#22c55e",
      active: isSearching || bm25Hits.length > 0,
    },
  ];

  return (
    <Card className="overflow-hidden border-hairline bg-card p-4">
      {/* Header & Stage Timings */}
      <div className="mb-3.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Activity
            className={cn(
              "h-3.5 w-3.5 text-fg-secondary",
              isSearching && "animate-pulse text-delta-shifted",
            )}
          />
          <span className="text-xs font-semibold text-fg">{t("atlas.rayTitle")}</span>
          <Badge className="font-mono text-[10px] uppercase">
            {result?.fusion_mode ?? fusionMode}
          </Badge>
          {(result?.tree_boost_enabled ?? treeBoost) && (
            <Badge className="border-delta-reused/30 bg-delta-reused/10 font-mono text-[10px] text-delta-reused">
              TOC Boost
            </Badge>
          )}
          <Badge className="font-mono text-[10px]">
            <Clock className="h-2.5 w-2.5" />
            {temporalMode}
          </Badge>
        </div>

        {result && (
          <div className="flex flex-wrap items-center gap-2 font-mono text-[10.5px] text-fg-muted tabular-nums">
            <span>
              {t("search.embed")} {formatMs(result.timings.embed_ms)}
            </span>
            <span className="opacity-50">/</span>
            <span>
              {t("search.recall")} {formatMs(result.timings.recall_ms)}
            </span>
            <span className="opacity-50">/</span>
            <span>
              {t("search.rerank")} {formatMs(result.timings.rerank_ms)}
            </span>
            <span className="rounded bg-sidebar px-1.5 py-0.5 font-semibold text-fg">
              {formatMs(result.timings.total_ms)}
            </span>
          </div>
        )}
      </div>

      {/* 3-Column Retrieval Pipeline */}
      <div className="grid grid-cols-1 items-stretch gap-3 lg:grid-cols-[1fr_auto_1.6fr_auto_1.3fr]">
        {/* Stage 1: Query Input */}
        <div className="flex flex-col justify-center rounded-lg border border-hairline bg-sidebar/45 px-3.5 py-3 space-y-1.5">
          <div className="text-[10px] font-medium uppercase tracking-wider text-fg-muted">
            {t("atlas.rayQuery")}
          </div>
          <div className="line-clamp-2 text-xs font-medium text-fg">
            {query || (hasImage ? "[Visual Query]" : "—")}
          </div>
          {hasImage && (
            <Badge className="w-fit font-mono text-[9.5px] border-delta-inserted/30 bg-delta-inserted/10 text-delta-inserted">
              <ImageIcon className="h-2.5 w-2.5" /> +Image
            </Badge>
          )}
        </div>

        {/* Animated Fan-Out Flow Conduits */}
        <div className="hidden lg:flex items-center justify-center">
          <svg width="48" height="92" viewBox="0 0 48 92" fill="none" aria-hidden="true">
            {channels.map((ch, idx) => {
              const targetY = idx === 0 ? 16 : idx === 1 ? 46 : 76;
              const d = `M 0 46 C 22 46, 26 ${targetY}, 48 ${targetY}`;
              return (
                <g key={ch.id}>
                  <path
                    d={d}
                    stroke={ch.color}
                    strokeWidth={ch.active ? 2 : 1.2}
                    opacity={ch.active ? 0.35 : 0.14}
                  />
                  {(isSearching || ch.count > 0) && (
                    <path
                      d={d}
                      stroke={ch.color}
                      strokeWidth={1.8}
                      opacity={isSearching ? 0.9 : 0.65}
                      className={cn(isSearching && "anim-beam-dash")}
                    />
                  )}
                </g>
              );
            })}
          </svg>
        </div>

        {/* Stage 2: Parallel Recall Channels with Live Fill Bars */}
        <div className="flex flex-col justify-center space-y-2">
          {channels.map((ch) => {
            const Icon = ch.icon;
            const fillPct = isSearching ? 65 : Math.max(ch.count > 0 ? 14 : 0, ch.ratio * 100);
            return (
              <div
                key={ch.id}
                className={cn(
                  "rounded-lg border px-3 py-2 transition-all",
                  ch.active
                    ? "border-hairline-strong bg-canvas/70"
                    : "border-hairline bg-sidebar/25 opacity-55",
                )}
              >
                <div className="flex items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className={cn("h-2 w-2 shrink-0 rounded-full", isSearching && "animate-pulse")}
                      style={{ backgroundColor: ch.color }}
                    />
                    <Icon className="h-3.5 w-3.5 shrink-0 text-fg-muted" />
                    <span className="truncate font-medium text-fg">{ch.label}</span>
                  </div>
                  <div className="flex items-center gap-2 font-mono text-[10.5px] text-fg-muted tabular-nums shrink-0">
                    {isSearching ? (
                      <span className="thinking-shimmer">{t("atlas.raySearching")}</span>
                    ) : (
                      <>
                        <span>{t("atlas.rayHits", { count: ch.count })}</span>
                        <span className="font-semibold text-fg">{ch.peak}</span>
                      </>
                    )}
                  </div>
                </div>
                <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-muted">
                  <div
                    className={cn(
                      "h-full rounded-full transition-all duration-500",
                      isSearching && "animate-pulse",
                    )}
                    style={{ width: `${fillPct}%`, backgroundColor: ch.color }}
                  />
                </div>
              </div>
            );
          })}
        </div>

        {/* Converging Conduits */}
        <div className="hidden lg:flex items-center justify-center">
          <svg width="44" height="92" viewBox="0 0 44 92" fill="none" aria-hidden="true">
            {channels.map((ch, idx) => {
              const startY = idx === 0 ? 16 : idx === 1 ? 46 : 76;
              const d = `M 0 ${startY} C 20 ${startY}, 24 46, 44 46`;
              return (
                <path
                  key={`conv-${ch.id}`}
                  d={d}
                  stroke={ch.color}
                  strokeWidth={ch.count > 0 || isSearching ? 1.8 : 1.1}
                  opacity={ch.count > 0 || isSearching ? 0.65 : 0.16}
                  className={cn(isSearching && "anim-beam-dash")}
                />
              );
            })}
          </svg>
        </div>

        {/* Stage 3: Top-K Stacked Channel Score Attribution */}
        <div className="flex flex-col justify-center rounded-lg border border-hairline bg-sidebar/45 px-3.5 py-3 space-y-2">
          <div className="flex items-center justify-between text-[10px] font-medium uppercase tracking-wider text-fg-muted">
            <span>{t("atlas.rayRerank", { k: hits.length })}</span>
          </div>
          {isSearching ? (
            <div className="space-y-2 py-1">
              <div className="h-2 w-full animate-pulse rounded bg-muted" />
              <div className="h-2 w-4/5 animate-pulse rounded bg-muted" />
              <div className="h-2 w-3/5 animate-pulse rounded bg-muted" />
            </div>
          ) : hits.length === 0 ? (
            <div className="text-[11px] text-fg-muted">—</div>
          ) : (
            <div className="space-y-1.5">
              {hits.slice(0, 5).map((h, i) => {
                const maxScore = Math.max(0.001, hits[0]?.final_score ?? 1);
                const totalPct = Math.min(100, Math.max(14, (h.final_score / maxScore) * 100));
                const vVal = Math.max(0, h.vector_score ?? 0);
                const visVal = Math.max(0, h.visual_score ?? 0);
                const bVal = Math.max(0, Math.min(1, (h.bm25_score ?? 0) / 10));
                const sum = vVal + visVal + bVal || 1;
                return (
                  <div key={h.chunk.chunk_id} className="flex items-center gap-2 text-[10.5px]">
                    <span className="w-4 font-mono text-fg-muted">#{i + 1}</span>
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                      <div
                        className="flex h-full overflow-hidden rounded-full transition-all duration-500"
                        style={{ width: `${totalPct}%` }}
                      >
                        {vVal > 0 && (
                          <div
                            style={{ width: `${(vVal / sum) * 100}%`, backgroundColor: "#3b82f6" }}
                          />
                        )}
                        {visVal > 0 && (
                          <div
                            style={{ width: `${(visVal / sum) * 100}%`, backgroundColor: "#f59e0b" }}
                          />
                        )}
                        {bVal > 0 && (
                          <div
                            style={{ width: `${(bVal / sum) * 100}%`, backgroundColor: "#22c55e" }}
                          />
                        )}
                        {vVal === 0 && visVal === 0 && bVal === 0 && (
                          <div className="w-full bg-fg/60" />
                        )}
                      </div>
                    </div>
                    <span className="w-9 text-right font-mono text-fg-secondary tabular-nums">
                      {h.final_score.toFixed(2)}
                    </span>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}
