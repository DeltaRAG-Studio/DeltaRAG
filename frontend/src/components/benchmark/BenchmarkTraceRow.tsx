import { Activity, Check, ChevronDown, X } from "lucide-react";
import { useState } from "react";
import type { BenchmarkPerQuery } from "@/api/types";
import { Badge, Button, Collapsible } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

function ChannelBars({ trace }: { trace: BenchmarkPerQuery }) {
  const channels = [
    { key: "dense_text", label: "dense·text", value: trace.channels.dense_text, color: "bg-delta-shifted" },
    { key: "dense_visual", label: "dense·visual", value: trace.channels.dense_visual, color: "bg-delta-reused" },
    { key: "lexical", label: "bm25", value: trace.channels.lexical, color: "bg-delta-inserted" },
    { key: "tree", label: "outline", value: trace.channels.tree, color: "bg-fg/65" },
  ];
  const max = Math.max(1, ...channels.map((c) => c.value));
  return (
    <div className="flex items-end gap-3 rounded-lg border border-hairline bg-sidebar/35 px-3 py-3">
      {channels.map((channel) => (
        <div key={channel.key} className="flex-1">
          <div className="flex h-16 items-end">
            <div
              className={cn(
                "w-full rounded-t-md transition-all duration-300",
                channel.value > 0 ? channel.color : "bg-muted",
              )}
              style={{
                height: `${channel.value > 0 ? Math.max(4, (channel.value / max) * 60) : 2}px`,
                opacity: channel.value > 0 ? 0.85 : 1,
              }}
            />
          </div>
          <div className="mt-1.5 text-center font-mono text-[10px] text-fg-muted">{channel.label}</div>
          <div className="text-center font-mono text-[10.5px] font-semibold text-fg tabular-nums">
            {channel.value}
          </div>
        </div>
      ))}
    </div>
  );
}

export function BenchmarkTraceRow({
  trace,
  index,
  selected = false,
  onInspect,
}: {
  trace: BenchmarkPerQuery;
  index: number;
  selected?: boolean;
  onInspect?: () => void;
}) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const expected = new Set(trace.expected);
  const hit = trace["ndcg@10"] >= 0.999;

  return (
    <div
      className={cn(
        "overflow-hidden rounded-xl border transition-colors",
        selected
          ? "border-accent/60 bg-accent/[0.03] ring-1 ring-accent/20"
          : open
            ? "border-hairline-strong bg-card"
            : "border-hairline bg-card/60 hover:border-hairline-strong",
      )}
    >
      <div className="flex items-center gap-1 pr-2">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((value) => !value)}
          className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 px-3.5 py-2.5 text-left transition-colors hover:bg-sidebar/40"
        >
          <span className="w-6 shrink-0 font-mono text-[11px] text-fg-muted tabular-nums">
            #{index + 1}
          </span>
          <span className="min-w-0 flex-1 truncate text-xs font-medium text-fg">{trace.query}</span>
          <Badge
            className={cn(
              "shrink-0 font-mono text-[10px] tabular-nums",
              hit
                ? "border-delta-reused/30 bg-delta-reused/10 text-delta-reused"
                : "border-hairline bg-muted/60 text-fg-secondary",
            )}
          >
            {hit ? <Check className="h-3 w-3" /> : <X className="h-3 w-3 opacity-70" />}
            nDCG {trace["ndcg@10"].toFixed(2)}
          </Badge>
          <span className="hidden w-14 shrink-0 text-right font-mono text-[11px] text-fg-muted tabular-nums sm:inline">
            {trace.latency_ms.toFixed(0)} ms
          </span>
          <ChevronDown
            className={cn("h-4 w-4 shrink-0 text-fg-muted transition-transform duration-200", open && "rotate-180")}
          />
        </button>
        {onInspect && (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onInspect}
            title={t("benchmark.inspectInPipeline")}
            className="h-7 shrink-0 gap-1 rounded-lg px-2 text-[10.5px] text-fg-muted hover:text-accent"
          >
            <Activity className="h-3 w-3" />
            <span className="hidden md:inline">{t("benchmark.inspectInPipeline")}</span>
          </Button>
        )}
      </div>

      <Collapsible open={open}>
        <div className="space-y-3 border-t border-hairline bg-sidebar/20 px-3.5 py-3.5">
          {trace.timings && (
            <div className="flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-fg-muted tabular-nums">
              <Badge className="font-mono text-[10px]">
                embed {trace.timings.embed_ms.toFixed(1)}ms
              </Badge>
              {trace.timings.tree_prior_ms > 0 && (
                <Badge className="font-mono text-[10px]">
                  outline {trace.timings.tree_prior_ms.toFixed(1)}ms
                </Badge>
              )}
              <Badge className="font-mono text-[10px]">
                recall {trace.timings.recall_ms.toFixed(1)}ms
              </Badge>
              {trace.timings.rerank_ms > 0 && (
                <Badge className="font-mono text-[10px]">
                  rerank {trace.timings.rerank_ms.toFixed(1)}ms
                </Badge>
              )}
            </div>
          )}
          <div className="grid gap-4 sm:grid-cols-[1fr_1.25fr]">
            <div>
              <div className="mb-2 text-[11px] font-medium text-fg-secondary">
                {t("benchmark.traceChannels")}
              </div>
              <ChannelBars trace={trace} />
              {trace.degradations.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {trace.degradations.map((item) => (
                    <Badge
                      key={item.code}
                      className="border-delta-inserted/30 bg-delta-inserted/10 font-mono text-[10px] text-delta-inserted"
                    >
                      {item.code}
                    </Badge>
                  ))}
                </div>
              )}
            </div>

            <div>
              <div className="mb-2 text-[11px] font-medium text-fg-secondary">
                {t("benchmark.traceRanking")}
              </div>
              <div className="space-y-1 rounded-lg border border-hairline bg-card/80 p-2.5">
                {trace.hits.slice(0, 10).map((entry, rank) => {
                  const isExpected = expected.has(entry.external_id);
                  return (
                    <div
                      key={entry.external_id}
                      className={cn(
                        "flex items-center gap-2 rounded-md px-2 py-1 text-[11px]",
                        isExpected && "bg-delta-reused/8",
                      )}
                    >
                      <span className="w-4 shrink-0 font-mono text-[10px] text-fg-muted tabular-nums">
                        {rank + 1}
                      </span>
                      <span
                        className={cn(
                          "flex-1 truncate",
                          isExpected ? "font-medium text-delta-reused" : "text-fg-secondary",
                        )}
                        title={entry.external_id}
                      >
                        {entry.title || entry.external_id}
                      </span>
                      <span className="shrink-0 font-mono text-[10px] text-fg-muted tabular-nums">
                        {entry.rerank !== null ? "rr" : entry.lexical !== null ? "bm25" : "vec"}{" "}
                        {entry.score.toFixed(3)}
                      </span>
                    </div>
                  );
                })}
                {trace.hits.length === 0 && (
                  <div className="py-2 text-center text-[11px] text-fg-muted">
                    {t("benchmark.traceEmpty")}
                  </div>
                )}
              </div>
              <div className="mt-2 text-[10.5px] text-fg-muted">
                {t("benchmark.traceExpected", {
                  count: trace.expected.length,
                  found: trace.retrieved.slice(0, 10).filter((id) => expected.has(id)).length,
                })}
              </div>
            </div>
          </div>
        </div>
      </Collapsible>
    </div>
  );
}
