import {
  BarChart3,
  Clock,
  ExternalLink,
  Gauge,
  Search,
  Target,
  TriangleAlert,
  Trophy,
  Zap,
} from "lucide-react";
import { useMemo, useState } from "react";
import type { BenchmarkResult } from "@/api/types";
import { Badge, Card, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { BenchmarkTraceRow } from "./BenchmarkTraceRow";

function pct(value: number | undefined): string {
  return `${((value ?? 0) * 100).toFixed(1)}%`;
}

export function BenchmarkResults({
  result,
  selectedQueryIndex,
  onInspectQuery,
}: {
  result: BenchmarkResult;
  selectedQueryIndex?: number | null;
  onInspectQuery?: (index: number) => void;
}) {
  const { t } = useI18n();
  const [traceFilter, setTraceFilter] = useState<"all" | "perfect" | "partial" | "missed">("all");
  const [traceSearch, setTraceSearch] = useState("");
  const smoke = result.dataset === "deltarag_core";
  const ndcgScore = result.metrics["ndcg@10"] ?? 0;

  const indexedTraces = useMemo(
    () => result.per_query.map((trace, index) => ({ trace, index })),
    [result.per_query],
  );

  const filteredTraces = useMemo(() => {
    const q = traceSearch.trim().toLowerCase();
    return indexedTraces.filter(({ trace }) => {
      const score = trace["ndcg@10"];
      if (traceFilter === "perfect" && score < 0.999) return false;
      if (traceFilter === "partial" && (score <= 0 || score >= 0.999)) return false;
      if (traceFilter === "missed" && score > 0) return false;
      if (!q) return true;
      return (
        trace.query.toLowerCase().includes(q) ||
        trace.expected.some((id) => id.toLowerCase().includes(q)) ||
        trace.retrieved.some((id) => id.toLowerCase().includes(q))
      );
    });
  }, [indexedTraces, traceFilter, traceSearch]);

  const kpis = [
    {
      label: "nDCG@10",
      value: pct(result.metrics["ndcg@10"]),
      hint: t("benchmark.metricNdcgHint"),
      icon: Trophy,
      tone: "text-delta-reused bg-delta-reused/10 border-delta-reused/20",
      barPct: Math.round((result.metrics["ndcg@10"] ?? 0) * 100),
      barColor: "bg-delta-reused",
    },
    {
      label: "MRR@10",
      value: pct(result.metrics["mrr@10"]),
      hint: t("benchmark.metricMrrHint"),
      icon: Target,
      tone: "text-delta-shifted bg-delta-shifted/10 border-delta-shifted/20",
      barPct: Math.round((result.metrics["mrr@10"] ?? 0) * 100),
      barColor: "bg-delta-shifted",
    },
    {
      label: "Recall@5 / Recall@10",
      value: `${pct(result.metrics["recall@5"])} / ${pct(result.metrics["recall@10"])}`,
      hint: t("benchmark.metricRecallHint"),
      icon: Zap,
      tone: "text-accent bg-accent/10 border-accent/20",
      barPct: Math.round((result.metrics["recall@10"] ?? 0) * 100),
      barColor: "bg-accent",
    },
    {
      label: t("benchmark.latency"),
      value: `${result.metrics.p50_latency_ms.toFixed(0)} / ${result.metrics.p95_latency_ms.toFixed(0)} ms`,
      hint: t("benchmark.latencyHint"),
      icon: Clock,
      tone: "text-delta-inserted bg-delta-inserted/10 border-delta-inserted/20",
      barPct: null as number | null,
      barColor: "bg-delta-inserted",
    },
  ];

  const config = result.retrieval_config;
  const rerankEnabled = config.rerank_enabled ?? (
    config.latency_mode === "accurate" && config.reranker_provider !== "none"
  );
  const rerankStatus = config.latency_mode === "fast" ? "benchmark.rerankOff"
    : rerankEnabled ? "benchmark.rerankApplied" : "benchmark.rerankUnavailable";
  const degraded = result.degraded_queries ?? 0;
  const comparisonMessage = result.comparison_blocker === "degraded"
    ? t("benchmark.degradedComparison", { count: degraded })
    : result.comparison_blocker === "mock" ? t("benchmark.mockComparison")
      : t(result.mode === "sample" ? "benchmark.sampleNoComparison" : "benchmark.noComparison");

  const retrievalChips = [
    result.retrieval_config.embedding_model,
    t(rerankStatus),
    rerankEnabled ? config.reranker : undefined,
    result.retrieval_config.fusion_mode,
  ].filter((value): value is string => typeof value === "string" && value.length > 0);

  return (
    <div className="space-y-4">
      {smoke && (
        <Card className="space-y-3 rounded-xl border-hairline bg-card p-4">
          <h2 className="text-sm font-semibold text-fg">{t("benchmark.smokeTitle")}</h2>
          <p className="text-xs leading-relaxed text-fg-muted">{t("benchmark.smokeResultScope", {
            perfect: result.per_query.filter((row) => row["ndcg@10"] === 1).length,
            queries: result.queries,
            docs: result.documents,
          })}</p>
          {config.embedding_provider === "mock" && (
            <p className="text-xs text-fg-muted">{t("benchmark.smokeMock")}</p>
          )}
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {kpis.map(({ label, value }) => (
              <div key={label}>
                <dt className="text-[11px] text-fg-muted">{label}</dt>
                <dd className="font-mono text-sm tabular-nums text-fg">{value}</dd>
              </div>
            ))}
          </dl>
        </Card>
      )}
      {!smoke && <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {kpis.map((card) => (
          <Card
            key={card.label}
            className="rounded-xl border-hairline bg-card p-4 transition-colors hover:border-hairline-strong"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-fg-secondary">{card.label}</span>
              <span
                className={cn(
                  "inline-flex h-7 w-7 items-center justify-center rounded-lg border",
                  card.tone,
                )}
              >
                <card.icon className="h-3.5 w-3.5" />
              </span>
            </div>
            <div className="mt-2.5 font-mono text-2xl font-semibold tracking-tight text-fg tabular-nums">
              {card.value}
            </div>
            {card.barPct !== null && (
              <div className="mt-2.5 h-1 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className={cn("h-full rounded-full transition-all duration-300", card.barColor)}
                  style={{ width: `${Math.min(100, Math.max(0, card.barPct))}%` }}
                />
              </div>
            )}
            <p className="mt-2 text-[11px] leading-relaxed text-fg-muted">{card.hint}</p>
          </Card>
        ))}
      </div>}

      {/* Baseline Comparison */}
      <Card className="rounded-xl border-hairline bg-card p-4 sm:p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <BarChart3 className="h-4 w-4 text-fg-muted" />
            <h2 className="text-sm font-semibold tracking-tight text-fg">
              {t(smoke ? "benchmark.smokeComparisonTitle" : "benchmark.comparisonTitle")}
            </h2>
          </div>
          <span className="font-mono text-[11px] text-fg-muted tabular-nums">
            {t("benchmark.runMeta", {
              docs: result.documents,
              queries: result.queries,
              seconds: Math.round(result.duration_ms / 1000),
            })}
          </span>
        </div>

        {result.comparable ? (
          <div className="mt-4 space-y-2.5">
            {result.comparisons.map((row) => {
              const delta = row.delta ?? 0;
              const positive = delta >= 0;
              const baselinePct = Math.min(100, Math.max(0, row.value * 100));
              const metricsMap = result.metrics as Record<string, number>;
              const oursPct = Math.min(
                100,
                Math.max(0, (metricsMap[row.metric] ?? ndcgScore) * 100),
              );
              return (
                <div
                  key={row.system}
                  className="rounded-xl border border-hairline bg-sidebar/25 px-3.5 py-3 transition-colors hover:border-hairline-strong"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div className="min-w-0">
                      <a
                        href={row.url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 font-medium text-fg underline-offset-2 hover:underline"
                      >
                        <span>{row.system}</span>
                        <ExternalLink className="h-3 w-3 text-fg-muted" />
                      </a>
                      <div className="mt-0.5 text-[10.5px] text-fg-muted">{row.source}</div>
                    </div>
                    <div className="flex items-center gap-2.5 tabular-nums">
                      <span className="font-mono text-[11.5px] text-fg-secondary">
                        {row.metric} {(row.value * 100).toFixed(1)}%
                      </span>
                      <Badge
                        className={cn(
                          "font-mono text-[10.5px]",
                          positive
                            ? "border-delta-reused/30 bg-delta-reused/10 text-delta-reused"
                            : "border-delta-danger/30 bg-delta-danger/10 text-delta-danger",
                        )}
                      >
                        {positive ? "+" : ""}
                        {(delta * 100).toFixed(1)} pt
                      </Badge>
                    </div>
                  </div>
                  {/* Visual side-by-side comparison bar */}
                  <div className="mt-2.5 space-y-1.5">
                    <div className="flex items-center gap-2 text-[10px]">
                      <span className="w-16 shrink-0 font-medium text-fg">DeltaRAG</span>
                      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
                        <div
                          className="h-full rounded-full bg-delta-shifted transition-all duration-300"
                          style={{ width: `${oursPct}%` }}
                        />
                      </div>
                      <span className="w-11 shrink-0 text-right font-mono font-semibold text-fg tabular-nums">
                        {oursPct.toFixed(1)}%
                      </span>
                    </div>
                    <div className="flex items-center gap-2 text-[10px]">
                      <span className="w-16 shrink-0 truncate text-fg-muted">Baseline</span>
                      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
                        <div
                          className="h-full rounded-full bg-fg-muted/45 transition-all duration-300"
                          style={{ width: `${baselinePct}%` }}
                        />
                      </div>
                      <span className="w-11 shrink-0 text-right font-mono text-fg-muted tabular-nums">
                        {baselinePct.toFixed(1)}%
                      </span>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          <div className="mt-3.5 flex gap-2.5 rounded-xl border border-delta-inserted/25 bg-delta-inserted/8 p-3 text-[11.5px] leading-relaxed text-fg-secondary">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0 text-delta-inserted" />
            <div>{comparisonMessage}</div>
          </div>
        )}

        {degraded > 0 && result.comparison_blocker !== "degraded" && (
          <p className="mt-3 text-xs text-delta-inserted">{t("benchmark.degradedQueries", { count: degraded })}</p>
        )}
        {retrievalChips.length > 0 && (
          <div className="mt-3.5 flex flex-wrap items-center gap-1.5 border-t border-hairline pt-3">
            {retrievalChips.map((chip) => (
              <Badge key={chip} className="font-mono text-[10px] text-fg-muted">
                {chip}
              </Badge>
            ))}
          </div>
        )}
      </Card>

      {/* Per-Query Trace List (filterable + bounded scrollable height) */}
      <Card className="flex max-h-[620px] min-w-0 flex-col overflow-hidden rounded-xl border-hairline bg-card p-4 sm:p-5">
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Gauge className="h-4 w-4 text-fg-muted" />
            <h2 className="text-sm font-semibold tracking-tight text-fg">
              {t("benchmark.traceTitle")}
            </h2>
            <Badge className="font-mono text-[10px] tabular-nums">
              {filteredTraces.length}/{result.per_query.length}
            </Badge>
          </div>
          <span className="text-[11.5px] text-fg-muted">{t("benchmark.traceHint")}</span>
        </div>

        <div className="mt-3 flex shrink-0 flex-wrap items-center justify-between gap-2">
          <div className="inline-flex items-center rounded-lg border border-hairline bg-sidebar p-0.5">
            {(
              [
                ["all", t("benchmark.filterAll")],
                ["perfect", t("benchmark.filterPerfect")],
                ["partial", t("benchmark.filterPartial")],
                ["missed", t("benchmark.filterMissed")],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setTraceFilter(key)}
                className={cn(
                  "cursor-pointer rounded-md px-2.5 py-1 text-[11px] font-medium transition-all",
                  traceFilter === key
                    ? "bg-card text-fg shadow-2xs"
                    : "text-fg-muted hover:text-fg",
                )}
              >
                {label}
              </button>
            ))}
          </div>

          <div className="relative w-full sm:w-64">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-muted" />
            <Input
              value={traceSearch}
              onChange={(e) => setTraceSearch(e.target.value)}
              placeholder={t("benchmark.filterSearch")}
              className="h-8 pl-8 text-xs"
            />
          </div>
        </div>

        <div className="mt-3.5 min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
          {filteredTraces.map(({ trace, index }) => (
            <BenchmarkTraceRow
              key={`${trace.query}-${index}`}
              trace={trace}
              index={index}
              selected={selectedQueryIndex === index}
              onInspect={onInspectQuery ? () => onInspectQuery(index) : undefined}
            />
          ))}
          {filteredTraces.length === 0 && (
            <div className="rounded-lg border border-dashed border-hairline bg-sidebar/30 py-8 text-center text-xs text-fg-muted">
              {t("benchmark.traceEmpty")}
            </div>
          )}
        </div>
      </Card>
    </div>
  );
}
