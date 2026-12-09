import {
  Activity,
  ArrowRight,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Cpu,
  Database,
  FileText,
  GitBranch,
  Layers,
  Loader2,
  Pause,
  Play,
  Radio,
  Search,
  Sparkles,
  Target,
  TriangleAlert,
  XCircle,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type {
  BenchmarkPerQuery,
  BenchmarkRun,
  BenchmarkTraceHit,
} from "@/api/types";
import { Badge, Button, Card } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

function fmtMs(value: number | undefined): string {
  const n = value ?? 0;
  if (n < 1 && n > 0) return `${n.toFixed(2)}ms`;
  if (n < 100) return `${n.toFixed(1)}ms`;
  return `${Math.round(n)}ms`;
}

function fmtPct(value: number | undefined): string {
  return `${((value ?? 0) * 100).toFixed(1)}%`;
}

function fmtScore(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return Math.abs(value) < 0.01 && value !== 0 ? value.toFixed(4) : value.toFixed(3);
}

function formatClock(iso: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function PipelineArrow({ active }: { active: boolean }) {
  return (
    <div className="hidden shrink-0 items-center justify-center lg:flex">
      <div className="relative flex w-6 items-center justify-center">
        <div
          className={cn(
            "h-[2px] w-full rounded-full transition-colors duration-300",
            active ? "bg-accent/70" : "bg-hairline-strong",
          )}
        />
        {active && (
          <span className="absolute h-1.5 w-1.5 animate-ping rounded-full bg-accent" />
        )}
        <ArrowRight
          className={cn(
            "absolute -right-1 h-3 w-3 transition-colors",
            active ? "text-accent" : "text-fg-muted/60",
          )}
        />
      </div>
    </div>
  );
}

function CandidateRow({
  hit,
  rank,
  isExpected,
}: {
  hit: BenchmarkTraceHit;
  rank: number;
  isExpected: boolean;
}) {
  const [expanded, setExpanded] = useState(false);

  return (
    <div
      className={cn(
        "rounded-lg border px-3 py-2 transition-colors",
        isExpected
          ? "border-delta-reused/35 bg-delta-reused/[0.06]"
          : "border-hairline bg-sidebar/25 hover:border-hairline-strong",
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <button
          type="button"
          onClick={() => hit.snippet && setExpanded((prev) => !prev)}
          className={cn(
            "flex min-w-0 flex-1 items-start gap-2 text-left",
            hit.snippet && "cursor-pointer",
          )}
        >
          <span
            className={cn(
              "mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-md font-mono text-[10px] font-semibold tabular-nums",
              isExpected
                ? "bg-delta-reused/15 text-delta-reused"
                : "bg-muted text-fg-muted",
            )}
          >
            {rank + 1}
          </span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5">
              <span
                className={cn(
                  "truncate text-xs font-medium",
                  isExpected ? "text-delta-reused" : "text-fg",
                )}
                title={hit.title || hit.external_id}
              >
                {hit.title || hit.external_id}
              </span>
              {isExpected && (
                <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-delta-reused" />
              )}
              {hit.modality && hit.modality !== "text" && (
                <Badge className="font-mono text-[9.5px]">{hit.modality}</Badge>
              )}
            </div>
            {hit.section && (
              <div className="mt-0.5 truncate font-mono text-[10px] text-fg-muted">
                § {hit.section}
              </div>
            )}
          </div>
        </button>

        <div className="shrink-0 text-right font-mono tabular-nums">
          <div className="text-xs font-semibold text-fg">{fmtScore(hit.score)}</div>
          <div className="text-[9.5px] text-fg-muted">final</div>
        </div>
      </div>

      {/* Multi-signal score decomposition pills */}
      <div className="mt-1.5 flex flex-wrap items-center gap-1 font-mono text-[10px] tabular-nums">
        {hit.vector !== null && hit.vector !== undefined && (
          <span className="rounded bg-delta-shifted/10 px-1.5 py-0.5 text-delta-shifted">
            vec {fmtScore(hit.vector)}
          </span>
        )}
        {hit.visual !== null && hit.visual !== undefined && (
          <span className="rounded bg-delta-reused/10 px-1.5 py-0.5 text-delta-reused">
            vis {fmtScore(hit.visual)}
          </span>
        )}
        {hit.lexical !== null && hit.lexical !== undefined && (
          <span className="rounded bg-delta-inserted/10 px-1.5 py-0.5 text-delta-inserted">
            bm25 {fmtScore(hit.lexical)}
          </span>
        )}
        {hit.tree_prior !== null && hit.tree_prior !== undefined && hit.tree_prior > 0 && (
          <span className="rounded bg-muted px-1.5 py-0.5 text-fg-secondary">
            tree {fmtScore(hit.tree_prior)}
          </span>
        )}
        {hit.rrf !== null && hit.rrf !== undefined && (
          <span className="rounded bg-sidebar px-1.5 py-0.5 text-fg-muted">
            fuse {fmtScore(hit.rrf)}
          </span>
        )}
        {hit.rerank !== null && hit.rerank !== undefined && (
          <span className="rounded bg-accent/12 px-1.5 py-0.5 font-medium text-accent">
            rerank {fmtScore(hit.rerank)}
          </span>
        )}
      </div>

      {expanded && hit.snippet && (
        <p className="mt-2 rounded-md border border-hairline bg-card/80 px-2.5 py-1.5 text-[11px] leading-relaxed text-fg-secondary">
          {hit.snippet}
          {hit.snippet.length >= 178 ? "…" : ""}
        </p>
      )}
    </div>
  );
}

export function RagPipelineVisualizer({
  run,
  streamConnected,
  inspectedQueryIndex,
  onSelectQueryIndex,
}: {
  run: BenchmarkRun;
  streamConnected: boolean;
  inspectedQueryIndex: number | null;
  onSelectQueryIndex: (index: number | null) => void;
}) {
  const { t, locale } = useI18n();
  const isRunning = run.status === "queued" || run.status === "running";
  const live = run.live;
  const result = run.result;

  const indexingSummary = live?.indexing ?? result?.indexing_summary;
  const hasIndexingStats = Boolean(indexingSummary && !indexingSummary.skipped);
  const [viewMode, setViewMode] = useState<"retrieval" | "indexing">("retrieval");
  const [autoReplay, setAutoReplay] = useState(false);

  // Auto-follow indexing stage while live indexing is running, then switch smoothly to retrieval.
  useEffect(() => {
    if (!isRunning) return;
    if (live?.stage === "indexing") {
      setViewMode("indexing");
    } else if (live?.stage === "querying") {
      setViewMode("retrieval");
    }
  }, [isRunning, live?.stage]);

  // All available traces (live stream while running, full per_query after completion)
  const traces: BenchmarkPerQuery[] = useMemo(() => {
    if (result?.per_query && result.per_query.length > 0) return result.per_query;
    if (live?.querying.recent_traces && live.querying.recent_traces.length > 0) {
      return live.querying.recent_traces;
    }
    return [];
  }, [result?.per_query, live?.querying.recent_traces]);

  // Auto-replay stepper for completed runs
  useEffect(() => {
    if (!autoReplay || isRunning || traces.length <= 1) return;
    const timer = window.setInterval(() => {
      const current = inspectedQueryIndex ?? 0;
      const next = (current + 1) % traces.length;
      onSelectQueryIndex(next);
    }, 2400);
    return () => window.clearInterval(timer);
  }, [autoReplay, isRunning, traces.length, inspectedQueryIndex, onSelectQueryIndex]);

  useEffect(() => {
    if (isRunning) setAutoReplay(false);
  }, [isRunning]);

  // Resolve active trace displayed inside the pipeline diagram
  const resolvedIndex = useMemo(() => {
    if (traces.length === 0) return -1;
    if (isRunning && inspectedQueryIndex === null) return traces.length - 1;
    if (inspectedQueryIndex !== null && inspectedQueryIndex >= 0 && inspectedQueryIndex < traces.length) {
      return inspectedQueryIndex;
    }
    return 0;
  }, [traces.length, isRunning, inspectedQueryIndex]);

  const activeTrace: BenchmarkPerQuery | null =
    resolvedIndex >= 0 ? traces[resolvedIndex] : live?.querying.latest_trace ?? null;

  const cfg = (result?.retrieval_config ?? live?.retrieval_config ?? {}) as Record<string, unknown>;
  const embedModel = String(cfg.embedding_model || "embedder");
  const rerankEnabled = Boolean(
    cfg.rerank_enabled ?? (cfg.latency_mode === "accurate" && cfg.reranker_provider !== "none"),
  );
  const rerankModel = String(cfg.reranker || "reranker");
  const fusionMode = String(cfg.fusion_mode || "rrf").toUpperCase();

  const progress = run.progress;
  const progressPct =
    progress && progress.total > 0 ? Math.round((progress.done / progress.total) * 100) : 0;

  // Compute waterfall timing segments for the active trace (or indexing averages)
  const timings = activeTrace?.timings;
  const totalStageMs = Math.max(
    0.01,
    timings
      ? timings.embed_ms + timings.tree_prior_ms + timings.recall_ms + timings.rerank_ms
      : activeTrace?.latency_ms ?? 0,
  );
  const retrievalSegments = timings
    ? [
        { key: "embed", label: t("benchmark.stageEmbed"), ms: timings.embed_ms, color: "bg-delta-shifted" },
        { key: "tree", label: "Outline Tree", ms: timings.tree_prior_ms, color: "bg-violet-500" },
        { key: "recall", label: t("benchmark.stageRecall"), ms: timings.recall_ms, color: "bg-delta-inserted" },
        { key: "rerank", label: t("benchmark.stageRerank"), ms: timings.rerank_ms, color: "bg-delta-reused" },
      ]
    : [];

  const indexingTotalAvgMs = indexingSummary
    ? Math.max(
        0.01,
        indexingSummary.avg_parse_ms +
          indexingSummary.avg_diff_ms +
          indexingSummary.avg_embed_ms +
          indexingSummary.avg_commit_ms,
      )
    : 0;
  const indexingSegments = indexingSummary
    ? [
        { key: "parse", label: t("benchmark.stageParse"), ms: indexingSummary.avg_parse_ms, color: "bg-delta-shifted" },
        { key: "diff", label: t("benchmark.stageDiff"), ms: indexingSummary.avg_diff_ms, color: "bg-violet-500" },
        { key: "embed", label: t("benchmark.stageIndexEmbed"), ms: indexingSummary.avg_embed_ms, color: "bg-delta-inserted" },
        { key: "commit", label: t("benchmark.stageCommit"), ms: indexingSummary.avg_commit_ms, color: "bg-delta-reused" },
      ]
    : [];

  const expectedSet = useMemo(() => new Set(activeTrace?.expected ?? []), [activeTrace]);
  const missedExpected = useMemo(() => {
    if (!activeTrace) return [];
    const retrievedTop = new Set(activeTrace.retrieved.slice(0, 10));
    return activeTrace.expected.filter((id) => !retrievedTop.has(id));
  }, [activeTrace]);

  const rawCandidates = activeTrace
    ? activeTrace.channels.dense_text +
      activeTrace.channels.dense_visual +
      activeTrace.channels.lexical +
      activeTrace.channels.tree
    : 0;

  const verdict = !activeTrace
    ? "idle"
    : activeTrace["ndcg@10"] >= 0.999
      ? "perfect"
      : activeTrace["ndcg@10"] > 0
        ? "partial"
        : "missed";

  const liveMetrics = live?.querying;
  const runningNdcg = result?.metrics["ndcg@10"] ?? liveMetrics?.running_ndcg10 ?? 0;
  const runningMrr = result?.metrics["mrr@10"] ?? liveMetrics?.running_mrr10 ?? 0;
  const runningRecall5 = result?.metrics["recall@5"] ?? liveMetrics?.running_recall5 ?? 0;
  const runningAvgMs = result?.metrics.p50_latency_ms ?? liveMetrics?.avg_total_ms ?? 0;

  return (
    <Card className="overflow-hidden rounded-xl border-hairline bg-card">
      {/* Top Studio Header Bar */}
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-hairline bg-sidebar/30 px-4 py-3.5 sm:px-5">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Activity className="h-4 w-4 shrink-0 text-accent" />
            <h2 className="text-sm font-semibold tracking-tight text-fg">
              {t("benchmark.pipelineTitle")}
            </h2>
            {isRunning ? (
              <Badge className="gap-1.5 border-delta-reused/40 bg-delta-reused/12 font-mono text-[10px] text-delta-reused">
                <Radio className={cn("h-3 w-3", streamConnected && "animate-pulse")} />
                {t("benchmark.pipelineLive")}
              </Badge>
            ) : (
              <Badge className="font-mono text-[10px] text-fg-muted">
                {t("benchmark.pipelineReplay")}
              </Badge>
            )}
          </div>
          <p className="text-[11.5px] leading-relaxed text-fg-muted">
            {t("benchmark.pipelineSubtitle")}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Retrieval / Indexing Phase Switcher */}
          {hasIndexingStats && (
            <div className="inline-flex items-center rounded-lg border border-hairline bg-sidebar p-0.5">
              <button
                type="button"
                onClick={() => setViewMode("retrieval")}
                className={cn(
                  "cursor-pointer rounded-md px-2.5 py-1 text-[11px] font-medium transition-all",
                  viewMode === "retrieval"
                    ? "bg-card text-fg shadow-2xs"
                    : "text-fg-muted hover:text-fg",
                )}
              >
                {t("benchmark.pipelineTabRetrieval")}
              </button>
              <button
                type="button"
                onClick={() => setViewMode("indexing")}
                className={cn(
                  "cursor-pointer rounded-md px-2.5 py-1 text-[11px] font-medium transition-all",
                  viewMode === "indexing"
                    ? "bg-card text-fg shadow-2xs"
                    : "text-fg-muted hover:text-fg",
                )}
              >
                {t("benchmark.pipelineTabIndexing")}
              </button>
            </div>
          )}

          {/* Step / Auto-Replay Controls when traces exist */}
          {viewMode === "retrieval" && traces.length > 0 && (
            <div className="inline-flex items-center gap-1 rounded-lg border border-hairline bg-sidebar p-0.5">
              <button
                type="button"
                aria-label="Previous query"
                onClick={() => {
                  setAutoReplay(false);
                  const prev = resolvedIndex <= 0 ? traces.length - 1 : resolvedIndex - 1;
                  onSelectQueryIndex(prev);
                }}
                className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-md text-fg-muted hover:bg-card hover:text-fg"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </button>
              <span className="px-1.5 font-mono text-[10.5px] text-fg-secondary tabular-nums">
                Q#{resolvedIndex + 1}/{traces.length}
              </span>
              <button
                type="button"
                aria-label="Next query"
                onClick={() => {
                  setAutoReplay(false);
                  const next = (resolvedIndex + 1) % traces.length;
                  onSelectQueryIndex(next);
                }}
                className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-md text-fg-muted hover:bg-card hover:text-fg"
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
              {!isRunning && traces.length > 1 && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setAutoReplay((v) => !v)}
                  className="h-6 rounded-md px-2 text-[10.5px]"
                >
                  {autoReplay ? (
                    <>
                      <Pause className="h-3 w-3" />
                      {t("benchmark.replayPause")}
                    </>
                  ) : (
                    <>
                      <Play className="h-3 w-3" />
                      {t("benchmark.replayAuto")}
                    </>
                  )}
                </Button>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Live Progress & Running KPI Ribbon while active */}
      {isRunning && (
        <div className="space-y-2.5 border-b border-hairline bg-accent/[0.03] px-4 py-3 sm:px-5">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="flex min-w-0 items-center gap-2 font-medium text-fg">
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-accent" />
              <span className="shrink-0">
                {progress?.phase === "indexing"
                  ? t("benchmark.phaseIndexing", {
                      done: progress.done,
                      total: progress.total,
                    })
                  : progress?.phase === "querying"
                    ? t("benchmark.phaseQuerying", {
                        done: progress.done,
                        total: progress.total,
                      })
                    : t("benchmark.phaseQueued")}
              </span>
              {live?.active_item && (
                <span className="truncate font-mono text-[11px] text-fg-muted">
                  · {live.active_item}
                </span>
              )}
            </span>
            <div className="flex shrink-0 items-center gap-3 font-mono text-[11px] tabular-nums">
              {live && live.queries_done > 0 && (
                <>
                  <span className="text-delta-reused">nDCG {fmtPct(runningNdcg)}</span>
                  <span className="text-delta-shifted">MRR {fmtPct(runningMrr)}</span>
                  <span className="hidden text-fg-muted sm:inline">
                    R@5 {fmtPct(runningRecall5)} · {Math.round(runningAvgMs)}ms
                  </span>
                </>
              )}
              <span className="font-semibold text-fg">{progressPct}%</span>
            </div>
          </div>
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
            <div
              className="h-full rounded-full bg-accent transition-all duration-300"
              style={{ width: `${Math.max(3, progressPct)}%` }}
            />
          </div>
        </div>
      )}

      {/* Main Anti-Black-Box Stage Body */}
      <div className="space-y-4 p-4 sm:p-5">
        {viewMode === "indexing" ? (
          indexingSummary?.skipped ? (
            <div className="rounded-xl border border-dashed border-hairline bg-sidebar/30 px-4 py-8 text-center text-xs text-fg-muted">
              {t("benchmark.indexingSkipped")}
            </div>
          ) : (
            <>
              {/* 4-Stage Indexing Pipeline Diagram */}
              <div className="overflow-x-auto pb-1">
                <div className="flex min-w-[720px] items-stretch gap-2">
                  {[
                    {
                      step: "01",
                      title: t("benchmark.stageParse"),
                      icon: FileText,
                      metric: fmtMs(indexingSummary?.avg_parse_ms),
                      sub: `${live?.docs_done ?? result?.documents ?? 0}/${live?.docs_total ?? result?.documents ?? 0} ${locale === "zh" ? "篇文档" : "docs"}`,
                      tone: "border-delta-shifted/35 bg-delta-shifted/[0.04]",
                      iconColor: "text-delta-shifted",
                    },
                    {
                      step: "02",
                      title: t("benchmark.stageDiff"),
                      icon: GitBranch,
                      metric: fmtMs(indexingSummary?.avg_diff_ms),
                      sub: `${indexingSummary?.chunks_reused ?? 0} ${locale === "zh" ? "分块复用" : "reused"}`,
                      tone: "border-violet-500/35 bg-violet-500/[0.04]",
                      iconColor: "text-violet-500",
                    },
                    {
                      step: "03",
                      title: t("benchmark.stageIndexEmbed"),
                      icon: Cpu,
                      metric: fmtMs(indexingSummary?.avg_embed_ms),
                      sub: `${indexingSummary?.chunks_inserted ?? 0} ${locale === "zh" ? "新增嵌入" : "embedded"}`,
                      tone: "border-delta-inserted/35 bg-delta-inserted/[0.04]",
                      iconColor: "text-delta-inserted",
                    },
                    {
                      step: "04",
                      title: t("benchmark.stageCommit"),
                      icon: Database,
                      metric: fmtMs(indexingSummary?.avg_commit_ms),
                      sub: `${indexingSummary?.chunks_total ?? 0} ${locale === "zh" ? "总分块" : "total chunks"}`,
                      tone: "border-delta-reused/35 bg-delta-reused/[0.04]",
                      iconColor: "text-delta-reused",
                    },
                  ].map((node, idx, arr) => (
                    <div key={node.step} className="flex flex-1 items-center gap-2">
                      <div
                        className={cn(
                          "flex h-full min-w-0 flex-1 flex-col justify-between rounded-xl border p-3.5 transition-all",
                          node.tone,
                        )}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-[10px] font-semibold text-fg-muted">
                            STAGE {node.step}
                          </span>
                          <node.icon className={cn("h-4 w-4", node.iconColor)} />
                        </div>
                        <div className="mt-2 text-xs font-semibold text-fg">{node.title}</div>
                        <div className="mt-2 font-mono text-base font-semibold text-fg tabular-nums">
                          {node.metric}
                        </div>
                        <div className="mt-1 truncate text-[11px] text-fg-muted">{node.sub}</div>
                      </div>
                      {idx < arr.length - 1 && (
                        <PipelineArrow active={isRunning && live?.stage === "indexing"} />
                      )}
                    </div>
                  ))}
                </div>
              </div>

              {/* Indexing Latency Waterfall */}
              {indexingSegments.length > 0 && indexingTotalAvgMs > 0 && (
                <div className="space-y-1.5 rounded-xl border border-hairline bg-sidebar/30 px-3.5 py-2.5">
                  <div className="flex items-center justify-between text-[11px]">
                    <span className="font-medium text-fg-secondary">{t("benchmark.waterfallTitle")}</span>
                    <span className="font-mono text-fg-muted tabular-nums">
                      avg {fmtMs(indexingTotalAvgMs)} / doc
                    </span>
                  </div>
                  <div className="flex h-2 w-full overflow-hidden rounded-full bg-muted">
                    {indexingSegments.map((seg) => {
                      const pct = (seg.ms / indexingTotalAvgMs) * 100;
                      if (pct <= 0) return null;
                      return (
                        <div
                          key={seg.key}
                          className={cn("h-full transition-all duration-300", seg.color)}
                          style={{ width: `${Math.max(1.5, pct)}%` }}
                          title={`${seg.label}: ${fmtMs(seg.ms)}`}
                        />
                      );
                    })}
                  </div>
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-[10.5px] text-fg-muted tabular-nums">
                    {indexingSegments.map((seg) => (
                      <span key={seg.key} className="inline-flex items-center gap-1.5">
                        <span className={cn("h-2 w-2 rounded-full", seg.color)} />
                        <span>{seg.label}</span>
                        <span className="font-mono text-fg">{fmtMs(seg.ms)}</span>
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {/* Recently Indexed Docs Stream */}
              {indexingSummary?.recent_docs && indexingSummary.recent_docs.length > 0 && (
                <div className="rounded-xl border border-hairline bg-sidebar/20">
                  <div className="border-b border-hairline px-3.5 py-2 text-[11px] font-medium text-fg-secondary">
                    {t("benchmark.indexedDocsTitle")}
                  </div>
                  <div className="max-h-[min(42vh,420px)] divide-y divide-hairline overflow-y-auto">
                    {[...indexingSummary.recent_docs].reverse().map((doc) => (
                      <div
                        key={`${doc.index}-${doc.external_id}`}
                        className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2 text-[11px]"
                      >
                        <div className="flex min-w-0 flex-1 items-center gap-2">
                          <span className="font-mono text-[10px] text-fg-muted">#{doc.index}</span>
                          <span className="truncate font-medium text-fg" title={doc.title}>
                            {doc.title}
                          </span>
                        </div>
                        <div className="flex shrink-0 items-center gap-2 font-mono text-[10.5px] text-fg-muted tabular-nums">
                          <span>{doc.chunks} chunks</span>
                          <span>·</span>
                          <span className="text-delta-reused">{Math.round(doc.reuse_ratio * 100)}% reuse</span>
                          <span>·</span>
                          <span className="text-fg">{fmtMs(doc.timings.total_ms)}</span>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          )
        ) : !activeTrace ? (
          <div className="flex flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-hairline bg-sidebar/30 px-4 py-10 text-center text-xs text-fg-muted">
            <Search className="h-5 w-5 opacity-45" />
            <span>{t("benchmark.awaitingQuery")}</span>
          </div>
        ) : (
          <>
            {/* Active Query Banner */}
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-hairline bg-sidebar/35 px-3.5 py-2.5">
              <div className="flex min-w-0 flex-1 items-center gap-2">
                <Badge className="shrink-0 font-mono text-[10px]">
                  Q#{activeTrace.index ?? resolvedIndex + 1}
                </Badge>
                <span className="truncate text-xs font-medium text-fg" title={activeTrace.query}>
                  {activeTrace.query}
                </span>
              </div>
              <div className="flex shrink-0 items-center gap-2 font-mono text-[11px] tabular-nums">
                <Badge
                  className={cn(
                    "text-[10px]",
                    verdict === "perfect"
                      ? "border-delta-reused/35 bg-delta-reused/12 text-delta-reused"
                      : verdict === "partial"
                        ? "border-delta-shifted/35 bg-delta-shifted/12 text-delta-shifted"
                        : "border-delta-danger/35 bg-delta-danger/10 text-delta-danger",
                  )}
                >
                  {verdict === "perfect"
                    ? t("benchmark.verdictPerfect")
                    : verdict === "partial"
                      ? t("benchmark.verdictPartial")
                      : t("benchmark.verdictMissed")}
                </Badge>
                <span className="text-fg-muted">{fmtMs(activeTrace.latency_ms)}</span>
              </div>
            </div>

            {/* 5-Stage Visual Retrieval Pipeline Diagram */}
            <div className="overflow-x-auto pb-1">
              <div className="flex min-w-[860px] items-stretch gap-2">
                {/* Stage 1: Query Embed */}
                <div className="flex flex-1 items-center gap-2">
                  <div className="flex h-full min-w-0 flex-1 flex-col justify-between rounded-xl border border-delta-shifted/35 bg-delta-shifted/[0.04] p-3">
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="font-mono text-[10px] font-semibold text-fg-muted">01</span>
                      <Cpu className="h-3.5 w-3.5 text-delta-shifted" />
                    </div>
                    <div className="mt-1.5 text-xs font-semibold text-fg">
                      {t("benchmark.stageEmbed")}
                    </div>
                    <div
                      className="mt-1 truncate font-mono text-[10.5px] text-fg-secondary"
                      title={embedModel}
                    >
                      {embedModel}
                    </div>
                    <div className="mt-2 font-mono text-sm font-semibold text-delta-shifted tabular-nums">
                      {timings ? fmtMs(timings.embed_ms) : "—"}
                    </div>
                  </div>
                  <PipelineArrow active={isRunning && live?.stage === "querying"} />
                </div>

                {/* Stage 2: 4-Channel Parallel Recall */}
                <div className="flex flex-[1.45] items-center gap-2">
                  <div className="flex h-full min-w-0 flex-1 flex-col justify-between rounded-xl border border-delta-inserted/35 bg-delta-inserted/[0.04] p-3">
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="font-mono text-[10px] font-semibold text-fg-muted">02</span>
                      <Layers className="h-3.5 w-3.5 text-delta-inserted" />
                    </div>
                    <div className="mt-1 flex items-center justify-between gap-1">
                      <span className="text-xs font-semibold text-fg">
                        {t("benchmark.stageRecall")}
                      </span>
                      <span className="font-mono text-[11px] font-semibold text-delta-inserted tabular-nums">
                        {timings ? fmtMs(timings.recall_ms + timings.tree_prior_ms) : "—"}
                      </span>
                    </div>
                    <div className="mt-2 space-y-1 font-mono text-[10px] tabular-nums">
                      {[
                        { label: "dense·txt", val: activeTrace.channels.dense_text, color: "bg-delta-shifted" },
                        { label: "dense·vis", val: activeTrace.channels.dense_visual, color: "bg-delta-reused" },
                        { label: "bm25", val: activeTrace.channels.lexical, color: "bg-delta-inserted" },
                        { label: "outline", val: activeTrace.channels.tree, color: "bg-violet-500" },
                      ].map((ch) => {
                        const maxCh = Math.max(
                          1,
                          activeTrace.channels.dense_text,
                          activeTrace.channels.dense_visual,
                          activeTrace.channels.lexical,
                          activeTrace.channels.tree,
                        );
                        return (
                          <div key={ch.label} className="flex items-center gap-1.5">
                            <span className="w-14 shrink-0 text-fg-muted">{ch.label}</span>
                            <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
                              <div
                                className={cn("h-full rounded-full transition-all duration-300", ch.color)}
                                style={{
                                  width: ch.val > 0 ? `${Math.max(8, (ch.val / maxCh) * 100)}%` : "0%",
                                }}
                              />
                            </div>
                            <span className="w-6 shrink-0 text-right font-semibold text-fg">
                              {ch.val}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                  <PipelineArrow active={isRunning && live?.stage === "querying"} />
                </div>

                {/* Stage 3: Multi-Channel Fusion */}
                <div className="flex flex-1 items-center gap-2">
                  <div className="flex h-full min-w-0 flex-1 flex-col justify-between rounded-xl border border-violet-500/35 bg-violet-500/[0.04] p-3">
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="font-mono text-[10px] font-semibold text-fg-muted">03</span>
                      <GitBranch className="h-3.5 w-3.5 text-violet-500" />
                    </div>
                    <div className="mt-1.5 text-xs font-semibold text-fg">
                      {t("benchmark.stageFusion")}
                    </div>
                    <div className="mt-1 font-mono text-[10.5px] text-fg-secondary">
                      {fusionMode}
                    </div>
                    <div className="mt-2 font-mono text-[11.5px] font-semibold text-fg tabular-nums">
                      {rawCandidates} → {activeTrace.fused_candidates ?? activeTrace.hits.length}
                    </div>
                    <div className="text-[10px] text-fg-muted tabular-nums">
                      {activeTrace.unique_docs ?? activeTrace.retrieved.length}{" "}
                      {locale === "zh" ? "篇去重文档" : "unique docs"}
                    </div>
                  </div>
                  <PipelineArrow active={isRunning && live?.stage === "querying"} />
                </div>

                {/* Stage 4: Cross-Encoder Rerank */}
                <div className="flex flex-1 items-center gap-2">
                  <div
                    className={cn(
                      "flex h-full min-w-0 flex-1 flex-col justify-between rounded-xl border p-3",
                      rerankEnabled
                        ? "border-accent/35 bg-accent/[0.04]"
                        : "border-hairline bg-sidebar/30 opacity-75",
                    )}
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="font-mono text-[10px] font-semibold text-fg-muted">04</span>
                      <Sparkles
                        className={cn(
                          "h-3.5 w-3.5",
                          rerankEnabled ? "text-accent" : "text-fg-muted",
                        )}
                      />
                    </div>
                    <div className="mt-1.5 text-xs font-semibold text-fg">
                      {t("benchmark.stageRerank")}
                    </div>
                    <div
                      className="mt-1 truncate font-mono text-[10.5px] text-fg-secondary"
                      title={rerankEnabled ? rerankModel : t("benchmark.rerankSkipped")}
                    >
                      {rerankEnabled ? rerankModel : t("benchmark.rerankSkipped")}
                    </div>
                    <div className="mt-2 font-mono text-sm font-semibold text-fg tabular-nums">
                      {rerankEnabled && timings ? fmtMs(timings.rerank_ms) : "—"}
                    </div>
                  </div>
                  <PipelineArrow active={isRunning && live?.stage === "querying"} />
                </div>

                {/* Stage 5: Final Ranking & Qrel Verdict */}
                <div className="flex flex-1 items-center">
                  <div
                    className={cn(
                      "flex h-full min-w-0 flex-1 flex-col justify-between rounded-xl border p-3",
                      verdict === "perfect"
                        ? "border-delta-reused/40 bg-delta-reused/[0.06]"
                        : verdict === "partial"
                          ? "border-delta-shifted/40 bg-delta-shifted/[0.05]"
                          : "border-delta-danger/35 bg-delta-danger/[0.05]",
                    )}
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <span className="font-mono text-[10px] font-semibold text-fg-muted">05</span>
                      <Target
                        className={cn(
                          "h-3.5 w-3.5",
                          verdict === "perfect"
                            ? "text-delta-reused"
                            : verdict === "partial"
                              ? "text-delta-shifted"
                              : "text-delta-danger",
                        )}
                      />
                    </div>
                    <div className="mt-1.5 text-xs font-semibold text-fg">
                      {t("benchmark.stageVerdict")}
                    </div>
                    <div className="mt-1.5 font-mono text-base font-semibold text-fg tabular-nums">
                      nDCG {activeTrace["ndcg@10"].toFixed(2)}
                    </div>
                    <div className="mt-0.5 font-mono text-[10px] text-fg-muted tabular-nums">
                      MRR {activeTrace["mrr@10"].toFixed(2)} · R@5 {activeTrace["recall@5"].toFixed(2)}
                    </div>
                  </div>
                </div>
              </div>
            </div>

            {/* Stage Latency Waterfall Bar */}
            {retrievalSegments.length > 0 && (
              <div className="space-y-1.5 rounded-xl border border-hairline bg-sidebar/30 px-3.5 py-2.5">
                <div className="flex items-center justify-between text-[11px]">
                  <span className="font-medium text-fg-secondary">{t("benchmark.waterfallTitle")}</span>
                  <span className="font-mono text-fg-muted tabular-nums">
                    {fmtMs(activeTrace.latency_ms)}
                  </span>
                </div>
                <div className="flex h-2 w-full overflow-hidden rounded-full bg-muted">
                  {retrievalSegments.map((seg) => {
                    const pct = (seg.ms / totalStageMs) * 100;
                    if (pct <= 0) return null;
                    return (
                      <div
                        key={seg.key}
                        className={cn("h-full transition-all duration-300", seg.color)}
                        style={{ width: `${Math.max(1.5, pct)}%` }}
                        title={`${seg.label}: ${fmtMs(seg.ms)}`}
                      />
                    );
                  })}
                </div>
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-[10.5px] text-fg-muted tabular-nums">
                  {retrievalSegments.map((seg) => (
                    <span key={seg.key} className="inline-flex items-center gap-1.5">
                      <span className={cn("h-2 w-2 rounded-full", seg.color)} />
                      <span>{seg.label}</span>
                      <span className="font-mono text-fg">{fmtMs(seg.ms)}</span>
                    </span>
                  ))}
                </div>
              </div>
            )}

            {/* Interactive Per-Query Quality Sparkline Strip */}
            {traces.length > 1 && (
              <div className="space-y-2 rounded-xl border border-hairline bg-sidebar/20 px-3.5 py-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                  <span className="font-medium text-fg-secondary">{t("benchmark.sparklineTitle")}</span>
                  <span className="font-mono text-[10.5px] text-fg-muted tabular-nums">
                    {traces.filter((item) => item["ndcg@10"] >= 0.999).length}/{traces.length}{" "}
                    {t("benchmark.verdictPerfect")}
                  </span>
                </div>
                <div className="flex h-10 items-end gap-1 overflow-x-auto pb-0.5">
                  {traces.map((tr, idx) => {
                    const score = tr["ndcg@10"];
                    const isSelected = idx === resolvedIndex;
                    const barColor =
                      score >= 0.999
                        ? "bg-delta-reused"
                        : score >= 0.5
                          ? "bg-delta-shifted"
                          : score > 0
                            ? "bg-delta-inserted"
                            : "bg-delta-danger/70";
                    return (
                      <button
                        key={`${tr.query}-${idx}`}
                        type="button"
                        title={`Q#${idx + 1}: ${tr.query} (nDCG@10=${score.toFixed(2)}, ${Math.round(tr.latency_ms)}ms)`}
                        onClick={() => {
                          setAutoReplay(false);
                          onSelectQueryIndex(idx);
                        }}
                        className={cn(
                          "group relative flex h-full min-w-[8px] flex-1 max-w-[22px] cursor-pointer items-end rounded-sm transition-all",
                          isSelected ? "bg-accent/15 ring-1 ring-accent" : "hover:bg-muted/60",
                        )}
                      >
                        <span
                          className={cn(
                            "w-full rounded-t-xs transition-all duration-200",
                            barColor,
                            isSelected ? "opacity-100" : "opacity-75 group-hover:opacity-100",
                          )}
                          style={{ height: `${Math.max(14, Math.round(score * 100))}%` }}
                        />
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {/* 2-Column Deep Inspection: Candidate Score Breakdown + Execution Log */}
            <div className="grid gap-4 lg:grid-cols-[1.35fr_1fr]">
              {/* Candidate Score Decomposition */}
              <div className="flex max-h-[min(68vh,760px)] min-w-0 flex-col overflow-hidden rounded-xl border border-hairline bg-card">
                <div className="flex shrink-0 items-center justify-between gap-2 border-b border-hairline bg-sidebar/30 px-3.5 py-2.5">
                  <span className="text-xs font-semibold text-fg">
                    {t("benchmark.candidatePanelTitle")}
                  </span>
                  <span className="font-mono text-[10.5px] text-fg-muted tabular-nums">
                    {t("benchmark.traceExpected", {
                      count: activeTrace.expected.length,
                      found: activeTrace.retrieved
                        .slice(0, 10)
                        .filter((id) => expectedSet.has(id)).length,
                    })}
                  </span>
                </div>
                <div className="min-h-0 flex-1 space-y-2 overflow-y-auto p-3">
                  {activeTrace.hits.slice(0, 10).map((hit, rank) => (
                    <CandidateRow
                      key={`${hit.external_id}-${rank}`}
                      hit={hit}
                      rank={rank}
                      isExpected={expectedSet.has(hit.external_id)}
                    />
                  ))}
                  {activeTrace.hits.length === 0 && (
                    <div className="py-6 text-center text-xs text-fg-muted">
                      {t("benchmark.traceEmpty")}
                    </div>
                  )}
                  {missedExpected.length > 0 && (
                    <div className="rounded-lg border border-delta-danger/30 bg-delta-danger/[0.06] px-3 py-2 text-[11px]">
                      <div className="flex items-center gap-1.5 font-medium text-delta-danger">
                        <XCircle className="h-3.5 w-3.5 shrink-0" />
                        <span>{t("benchmark.missedExpected")}</span>
                      </div>
                      <div className="mt-1 flex flex-wrap gap-1.5 font-mono text-[10px] text-fg-secondary">
                        {missedExpected.map((docId) => (
                          <span
                            key={docId}
                            className="rounded border border-delta-danger/25 bg-card/80 px-1.5 py-0.5"
                          >
                            {docId}
                          </span>
                        ))}
                      </div>
                    </div>
                  )}
                  {activeTrace.degradations.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-delta-inserted/30 bg-delta-inserted/[0.07] px-3 py-2 text-[11px] text-delta-inserted">
                      <TriangleAlert className="h-3.5 w-3.5 shrink-0" />
                      {activeTrace.degradations.map((d) => (
                        <Badge
                          key={d.code}
                          className="border-delta-inserted/30 bg-card/80 font-mono text-[10px] text-delta-inserted"
                        >
                          {d.code}
                        </Badge>
                      ))}
                    </div>
                  )}
                </div>
              </div>

              {/* Real-Time Pipeline Execution Event Log */}
              <div className="flex max-h-[min(68vh,760px)] min-w-0 flex-col overflow-hidden rounded-xl border border-hairline bg-card">
                <div className="flex shrink-0 items-center justify-between gap-2 border-b border-hairline bg-sidebar/30 px-3.5 py-2.5">
                  <span className="text-xs font-semibold text-fg">
                    {t("benchmark.eventStreamTitle")}
                  </span>
                  <span className="font-mono text-[10px] text-fg-muted tabular-nums">
                    {live?.events.length ?? traces.length} events
                  </span>
                </div>
                <div className="min-h-0 flex-1 divide-y divide-hairline overflow-y-auto font-mono text-[11px]">
                  {live?.events && live.events.length > 0 ? (
                    [...live.events].reverse().map((evt, i) => (
                      <div
                        key={`${evt.ts}-${i}`}
                        className="flex items-start gap-2 px-3 py-2 hover:bg-sidebar/30"
                      >
                        <span className="shrink-0 text-[10px] text-fg-muted tabular-nums">
                          {formatClock(evt.ts)}
                        </span>
                        <span
                          className={cn(
                            "mt-1 h-1.5 w-1.5 shrink-0 rounded-full",
                            evt.kind === "completed"
                              ? "bg-delta-reused"
                              : evt.kind === "failed"
                                ? "bg-delta-danger"
                                : evt.kind === "query_completed"
                                  ? "bg-delta-shifted"
                                  : "bg-accent",
                          )}
                        />
                        <span className="min-w-0 flex-1 break-words text-fg-secondary">
                          {evt.message}
                        </span>
                      </div>
                    ))
                  ) : (
                    traces.map((tr, idx) => (
                      <button
                        key={`${tr.query}-${idx}`}
                        type="button"
                        onClick={() => {
                          setAutoReplay(false);
                          onSelectQueryIndex(idx);
                        }}
                        className={cn(
                          "flex w-full cursor-pointer items-center justify-between gap-2 px-3 py-2 text-left transition-colors hover:bg-sidebar/40",
                          idx === resolvedIndex && "bg-accent/[0.06]",
                        )}
                      >
                        <span className="truncate text-fg-secondary">
                          Q#{idx + 1} · {tr.query}
                        </span>
                        <span className="shrink-0 text-[10.5px] text-fg-muted tabular-nums">
                          {tr["ndcg@10"].toFixed(2)} · {Math.round(tr.latency_ms)}ms
                        </span>
                      </button>
                    ))
                  )}
                </div>
              </div>
            </div>
          </>
        )}
      </div>
    </Card>
  );
}
