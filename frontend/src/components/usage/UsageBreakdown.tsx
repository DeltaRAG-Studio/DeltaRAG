import { BarChart3, Cpu, Layers, TrendingUp, Users } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { UsageSummary } from "@/api/types";
import { Badge, Card } from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import {
  convertFromUsd,
  formatMoney,
  formatUnitPricePerM,
  type CurrencyCode,
} from "@/lib/currency";
import { cn } from "@/lib/utils";
import { ModelPricingCard, PriceSourceBadge } from "./ModelPricingCard";

const SOURCE_LABEL: Record<string, MessageKey> = {
  "chat.followups": "usage.sourceChatFollowups",
  "settings.embed": "usage.sourceSettingsEmbed",
  "settings.rerank": "usage.sourceSettingsRerank",
  "settings.chat": "usage.sourceSettingsChat",
  chat: "usage.sourceChat",
  "search.embed": "usage.sourceSearchEmbed",
  "search.rerank": "usage.sourceSearchRerank",
  "ingest.embed": "usage.sourceIngest",
  editor: "usage.sourceEditor",
  "ingest.outline": "usage.sourceIngestOutline",
  "benchmark.ingest.embed": "usage.sourceBenchIndex",
  "benchmark.ingest.outline": "usage.sourceBenchOutline",
  "benchmark.search.embed": "usage.sourceBenchQuery",
  "benchmark.search.rerank": "usage.sourceBenchRerank",
};

const PALETTE = [
  "#3b82f6", // studio blue
  "#10b981", // emerald
  "#8b5cf6", // violet
  "#f59e0b", // amber
  "#06b6d4", // cyan
  "#ec4899", // rose
  "#6366f1", // indigo
  "#14b8a6", // teal
];

export function formatTokens(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}k`;
  return String(Math.round(value));
}

function formatShortDate(isoDay: string): string {
  const parts = isoDay.split("-");
  if (parts.length !== 3) return isoDay;
  return `${parts[1]}/${parts[2]}`;
}

interface DayPoint {
  day: string;
  total_tokens: number;
  events: number;
  cost_usd: number;
}

function niceMax(rawMax: number): number {
  if (rawMax <= 0) return 4;
  const exp = Math.floor(Math.log10(rawMax));
  const base = Math.pow(10, exp);
  const frac = rawMax / base;
  const nice = frac <= 1 ? 1 : frac <= 2 ? 2 : frac <= 5 ? 5 : 10;
  return nice * base;
}

function smoothPath(points: { x: number; y: number }[]): string {
  if (points.length === 0) return "";
  if (points.length === 1) return `M ${points[0].x} ${points[0].y}`;
  let d = `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
  for (let i = 0; i < points.length - 1; i += 1) {
    const p0 = points[Math.max(0, i - 1)];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[Math.min(points.length - 1, i + 2)];
    const tension = 0.2;
    const cp1x = p1.x + (p2.x - p0.x) * tension;
    const cp1y = p1.y + (p2.y - p0.y) * tension;
    const cp2x = p2.x - (p3.x - p1.x) * tension;
    const cp2y = p2.y - (p3.y - p1.y) * tension;
    const minY = Math.min(p1.y, p2.y);
    const maxY = Math.max(p1.y, p2.y);
    const c1y = Math.max(minY, Math.min(maxY, cp1y));
    const c2y = Math.max(minY, Math.min(maxY, cp2y));
    d += ` C ${cp1x.toFixed(1)} ${c1y.toFixed(1)}, ${cp2x.toFixed(1)} ${c2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
  }
  return d;
}

function InteractiveTimelineChart({
  days,
  rangeDays,
  currency,
  fxRates,
}: {
  days: DayPoint[];
  rangeDays: number;
  currency: CurrencyCode;
  fxRates?: Record<string, number>;
}) {
  const { t, locale } = useI18n();
  const [chartType, setChartType] = useState<"bar" | "area">("bar");
  const [metric, setMetric] = useState<"cost" | "tokens" | "events">("cost");
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const [pinnedIdx, setPinnedIdx] = useState<number | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [containerWidth, setContainerWidth] = useState(720);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const update = () => {
      const next = Math.max(300, Math.round(el.getBoundingClientRect().width));
      setContainerWidth(next);
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  useEffect(() => {
    setHoveredIdx(null);
    setPinnedIdx(null);
  }, [days.length, rangeDays]);

  const values = useMemo(
    () =>
      days.map((d) =>
        metric === "cost"
          ? d.cost_usd
          : metric === "tokens"
            ? d.total_tokens
            : d.events,
      ),
    [days, metric],
  );

  const rawMax = Math.max(0, ...values);
  const yMax = useMemo(() => {
    if (metric === "cost") {
      if (rawMax <= 0) return 0.01;
      const converted = convertFromUsd(rawMax, currency, fxRates);
      const niceConverted = niceMax(converted);
      const rate = converted / rawMax;
      return rate > 0 ? niceConverted / rate : niceMax(rawMax);
    }
    return niceMax(rawMax);
  }, [metric, rawMax, currency, fxRates]);

  const totalVal = values.reduce((sum, v) => sum + v, 0);
  const activeDays = values.filter((v) => v > 0).length;
  const avgVal = days.length > 0 ? totalVal / days.length : 0;

  // Enforce a minimum per-day pixel budget so 90-day plots scroll horizontally instead of collapsing.
  const minReadableWidth = Math.max(360, days.length > 45 ? days.length * 10 + 70 : 360);
  const chartWidth = Math.max(containerWidth, minReadableWidth);
  const height = 224;
  const padLeft = metric === "cost" ? 58 : 46;
  const padRight = 14;
  const padTop = 16;
  const padBottom = 28;
  const plotW = Math.max(120, chartWidth - padLeft - padRight);
  const plotH = height - padTop - padBottom;

  const activeIdx = hoveredIdx ?? pinnedIdx;
  const activePoint = activeIdx !== null ? days[activeIdx] : null;
  const activeValue = activeIdx !== null ? values[activeIdx] : 0;

  const stepX = days.length > 0 ? plotW / days.length : plotW;
  const barWidth = Math.max(3, Math.min(28, stepX * (days.length > 45 ? 0.68 : 0.58)));

  const points = useMemo(
    () =>
      days.map((row, idx) => {
        const val =
          metric === "cost"
            ? row.cost_usd
            : metric === "tokens"
              ? row.total_tokens
              : row.events;
        const x = padLeft + stepX * (idx + 0.5);
        const y = padTop + plotH - (yMax > 0 ? (val / yMax) * plotH : 0);
        return { x, y, val, row };
      }),
    [days, metric, padLeft, padTop, plotH, stepX, yMax],
  );

  const tickIndices = useMemo(() => {
    if (days.length === 0) return [];
    const targetTicks = chartWidth < 460 ? 4 : days.length <= 7 ? days.length : 6;
    if (days.length <= targetTicks) return days.map((_, i) => i);
    const out = new Set<number>([0, days.length - 1]);
    for (let i = 1; i < targetTicks - 1; i += 1) {
      out.add(Math.round((i * (days.length - 1)) / (targetTicks - 1)));
    }
    return Array.from(out).sort((a, b) => a - b);
  }, [days, chartWidth]);

  const yTicks = [0, 0.25, 0.5, 0.75, 1];
  const lineD = useMemo(() => smoothPath(points), [points]);
  const areaD = useMemo(() => {
    if (points.length === 0) return "";
    const base = padTop + plotH;
    return `${lineD} L ${points[points.length - 1].x.toFixed(1)} ${base.toFixed(1)} L ${points[0].x.toFixed(1)} ${base.toFixed(1)} Z`;
  }, [lineD, points, padTop, plotH]);

  const activeX = activeIdx !== null && points[activeIdx] ? points[activeIdx].x : 0;
  const tooltipOnRight = activeX < chartWidth * 0.62;
  const vsAvgPct = avgVal > 0 ? Math.round(((activeValue - avgVal) / avgVal) * 100) : 0;

  const formatMetricVal = (v: number) =>
    metric === "cost"
      ? formatMoney(v, currency, fxRates, { compact: true })
      : formatTokens(v);

  const isCostMode = metric === "cost";
  const strokeColor = isCostMode ? "#10b981" : "#3b82f6";

  return (
    <Card className="flex max-h-[380px] min-w-0 flex-col overflow-hidden rounded-xl border-hairline bg-card p-4 sm:p-5">
      {/* Header row with summary stats & interactive controls */}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 space-y-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-sm font-semibold tracking-tight text-fg">
              {t("usage.timelineTitle")}
            </h2>
            {days.length > 0 && (
              <span className="rounded-full border border-hairline bg-sidebar px-2 py-0.5 font-mono text-[10px] text-fg-muted tabular-nums">
                {locale === "zh"
                  ? `峰值 ${formatMetricVal(rawMax)} · 日均 ${formatMetricVal(avgVal)} · ${activeDays}/${days.length} 天活跃`
                  : `Peak ${formatMetricVal(rawMax)} · Avg ${formatMetricVal(avgVal)}/d · ${activeDays}/${days.length}d active`}
              </span>
            )}
          </div>
          <p className="text-[11.5px] text-fg-muted">{t("usage.timelineHint")}</p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Metric switcher */}
          <div className="inline-flex items-center rounded-lg border border-hairline bg-sidebar p-0.5">
            {(
              [
                ["cost", t("usage.metricCost")],
                ["tokens", t("usage.metricTokens")],
                ["events", t("usage.metricCalls")],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setMetric(key)}
                className={cn(
                  "cursor-pointer rounded-md px-2.5 py-1 text-[11px] font-medium transition-all",
                  metric === key
                    ? "bg-card text-fg shadow-2xs"
                    : "text-fg-muted hover:text-fg",
                )}
              >
                {label}
              </button>
            ))}
          </div>

          {/* Chart type switcher */}
          <div className="inline-flex items-center rounded-lg border border-hairline bg-sidebar p-0.5">
            <button
              type="button"
              aria-label="Bar chart"
              title={locale === "zh" ? "柱状图" : "Bar chart"}
              onClick={() => setChartType("bar")}
              className={cn(
                "inline-flex h-6 w-7 cursor-pointer items-center justify-center rounded-md transition-all",
                chartType === "bar"
                  ? "bg-card text-fg shadow-2xs"
                  : "text-fg-muted hover:text-fg",
              )}
            >
              <BarChart3 className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              aria-label="Area chart"
              title={locale === "zh" ? "面积趋势图" : "Area chart"}
              onClick={() => setChartType("area")}
              className={cn(
                "inline-flex h-6 w-7 cursor-pointer items-center justify-center rounded-md transition-all",
                chartType === "area"
                  ? "bg-card text-fg shadow-2xs"
                  : "text-fg-muted hover:text-fg",
              )}
            >
              <TrendingUp className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </div>

      {/* Horizontally scrollable Chart Canvas */}
      <div
        ref={containerRef}
        className="relative mt-4 min-h-0 flex-1 select-none overflow-x-auto overflow-y-hidden"
      >
        {days.length === 0 ? (
          <div className="flex h-[200px] flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-hairline bg-sidebar/30 text-xs text-fg-muted">
            <BarChart3 className="h-5 w-5 opacity-45" />
            <span>{t("usage.empty")}</span>
          </div>
        ) : (
          <div className="relative" style={{ width: chartWidth }}>
            <svg
              width={chartWidth}
              height={height}
              viewBox={`0 0 ${chartWidth} ${height}`}
              className="block overflow-visible"
              onMouseLeave={() => setHoveredIdx(null)}
            >
              <defs>
                <linearGradient id="usage-bar-grad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={isCostMode ? "#10b981" : "#3b82f6"} stopOpacity="0.92" />
                  <stop offset="100%" stopColor={isCostMode ? "#06b6d4" : "#6366f1"} stopOpacity="0.45" />
                </linearGradient>
                <linearGradient id="usage-bar-grad-active" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={isCostMode ? "#059669" : "#2563eb"} stopOpacity="1" />
                  <stop offset="100%" stopColor={isCostMode ? "#0891b2" : "#4f46e5"} stopOpacity="0.72" />
                </linearGradient>
                <linearGradient id="usage-area-grad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={strokeColor} stopOpacity="0.32" />
                  <stop offset="75%" stopColor={isCostMode ? "#06b6d4" : "#6366f1"} stopOpacity="0.06" />
                  <stop offset="100%" stopColor={isCostMode ? "#06b6d4" : "#6366f1"} stopOpacity="0" />
                </linearGradient>
              </defs>

              {/* Horizontal gridlines + Y labels */}
              {yTicks.map((ratio) => {
                const y = padTop + plotH * (1 - ratio);
                const val = yMax * ratio;
                return (
                  <g key={ratio}>
                    <line
                      x1={padLeft}
                      y1={y}
                      x2={chartWidth - padRight}
                      y2={y}
                      stroke="currentColor"
                      strokeOpacity={ratio === 0 ? 0.14 : 0.07}
                      strokeDasharray={ratio === 0 ? undefined : "3 3"}
                    />
                    <text
                      x={padLeft - 8}
                      y={y + 3.5}
                      textAnchor="end"
                      className="fill-fg-muted font-mono text-[10px]"
                    >
                      {formatMetricVal(val)}
                    </text>
                  </g>
                );
              })}

              {/* Daily average dashed reference line */}
              {avgVal > 0 && (
                <line
                  x1={padLeft}
                  y1={padTop + plotH - (avgVal / yMax) * plotH}
                  x2={chartWidth - padRight}
                  y2={padTop + plotH - (avgVal / yMax) * plotH}
                  stroke="#f59e0b"
                  strokeOpacity="0.5"
                  strokeWidth="1"
                  strokeDasharray="4 4"
                />
              )}

              {/* Hover vertical crosshair */}
              {activeIdx !== null && points[activeIdx] && (
                <line
                  x1={points[activeIdx].x}
                  y1={padTop}
                  x2={points[activeIdx].x}
                  y2={padTop + plotH}
                  stroke="currentColor"
                  strokeOpacity="0.2"
                  strokeWidth="1"
                  strokeDasharray="2 2"
                />
              )}

              {/* Bar mode */}
              {chartType === "bar" &&
                points.map((pt, idx) => {
                  const isActive = activeIdx === idx;
                  const barH = pt.val > 0 ? Math.max(3, (pt.val / yMax) * plotH) : 0;
                  const barY = padTop + plotH - barH;
                  return (
                    <g key={pt.row.day}>
                      {isActive && (
                        <rect
                          x={padLeft + idx * stepX + 1}
                          y={padTop}
                          width={Math.max(2, stepX - 2)}
                          height={plotH}
                          rx={4}
                          fill="currentColor"
                          fillOpacity={0.04}
                        />
                      )}
                      {barH > 0 ? (
                        <rect
                          x={pt.x - barWidth / 2}
                          y={barY}
                          width={barWidth}
                          height={barH}
                          rx={Math.min(4, barWidth / 2)}
                          fill={isActive ? "url(#usage-bar-grad-active)" : "url(#usage-bar-grad)"}
                          opacity={activeIdx === null || isActive ? 1 : 0.45}
                          className="transition-opacity duration-150"
                        />
                      ) : (
                        <rect
                          x={pt.x - Math.min(barWidth / 2, 3)}
                          y={padTop + plotH - 2}
                          width={Math.min(barWidth, 6)}
                          height={2}
                          rx={1}
                          fill="currentColor"
                          fillOpacity={0.12}
                        />
                      )}
                    </g>
                  );
                })}

              {/* Area mode */}
              {chartType === "area" && points.length > 0 && (
                <g>
                  <path d={areaD} fill="url(#usage-area-grad)" />
                  <path
                    d={lineD}
                    fill="none"
                    stroke={strokeColor}
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                  {points.map((pt, idx) => {
                    const isActive = activeIdx === idx;
                    if (!isActive && (pt.val === 0 || days.length > 35)) return null;
                    return (
                      <g key={pt.row.day}>
                        {isActive && (
                          <circle
                            cx={pt.x}
                            cy={pt.y}
                            r={7}
                            fill={strokeColor}
                            fillOpacity={0.18}
                          />
                        )}
                        <circle
                          cx={pt.x}
                          cy={pt.y}
                          r={isActive ? 4 : 2.5}
                          fill={strokeColor}
                          stroke="var(--surface-card)"
                          strokeWidth="1.5"
                        />
                      </g>
                    );
                  })}
                </g>
              )}

              {/* Invisible interactive hit columns */}
              {points.map((pt, idx) => (
                <rect
                  key={`hit-${pt.row.day}`}
                  x={padLeft + idx * stepX}
                  y={padTop}
                  width={stepX}
                  height={plotH}
                  fill="transparent"
                  className="cursor-pointer"
                  onMouseEnter={() => setHoveredIdx(idx)}
                  onClick={() => setPinnedIdx((prev) => (prev === idx ? null : idx))}
                />
              ))}

              {/* X-axis tick labels */}
              {tickIndices.map((idx) => {
                const pt = points[idx];
                if (!pt) return null;
                return (
                  <text
                    key={`tick-${pt.row.day}`}
                    x={pt.x}
                    y={height - 6}
                    textAnchor={idx === 0 ? "start" : idx === days.length - 1 ? "end" : "middle"}
                    className="fill-fg-muted font-mono text-[10px]"
                  >
                    {formatShortDate(pt.row.day)}
                  </text>
                );
              })}
            </svg>

            {/* Floating Interactive Tooltip */}
            {activePoint && activeIdx !== null && (
              <div
                className="pointer-events-none absolute top-2 z-20 min-w-[186px] rounded-xl border border-hairline-strong bg-elevated/95 px-3 py-2.5 text-xs shadow-lg backdrop-blur-md transition-[left] duration-75"
                style={{
                  left: tooltipOnRight
                    ? Math.min(chartWidth - 198, activeX + 12)
                    : Math.max(padLeft, activeX - 198),
                }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-[11px] font-semibold text-fg">
                    {activePoint.day}
                  </span>
                  {pinnedIdx === activeIdx && (
                    <span className="rounded bg-muted px-1 py-0.2 text-[9.5px] text-fg-muted">
                      {locale === "zh" ? "已固定" : "Pinned"}
                    </span>
                  )}
                </div>
                <div className="mt-1.5 space-y-1 tabular-nums">
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-[11px] text-fg-muted">
                      {t("usage.colCost")}
                    </span>
                    <span className="font-mono text-[11.5px] font-semibold text-delta-reused">
                      {formatMoney(activePoint.cost_usd, currency, fxRates)}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-[11px] text-fg-muted">Tokens</span>
                    <span className="font-mono text-[11.5px] font-semibold text-fg">
                      {activePoint.total_tokens.toLocaleString()}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-3">
                    <span className="text-[11px] text-fg-muted">
                      {locale === "zh" ? "调用次数" : "Calls"}
                    </span>
                    <span className="font-mono text-[11.5px] font-medium text-fg-secondary">
                      {activePoint.events.toLocaleString()}
                    </span>
                  </div>
                  {avgVal > 0 && (
                    <div className="flex items-center justify-between gap-3 border-t border-hairline pt-1">
                      <span className="text-[10.5px] text-fg-muted">
                        {locale === "zh" ? "相对日均" : "vs Daily Avg"}
                      </span>
                      <span
                        className={cn(
                          "font-mono text-[10.5px] font-medium",
                          vsAvgPct >= 0 ? "text-delta-shifted" : "text-fg-muted",
                        )}
                      >
                        {vsAvgPct >= 0 ? `+${vsAvgPct}%` : `${vsAvgPct}%`}
                      </span>
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </Card>
  );
}

export function UsageBreakdown({
  data,
  currency,
  fxRates,
}: {
  data?: UsageSummary;
  currency: CurrencyCode;
  fxRates?: Record<string, number>;
}) {
  const { t, locale } = useI18n();
  const [activeSource, setActiveSource] = useState<string | null>(null);
  const [sourceMode, setSourceMode] = useState<"cost" | "tokens">("cost");
  const [modelMode, setModelMode] = useState<"cost" | "tokens">("cost");

  const bySource = data?.by_source || [];
  const byModel = data?.by_model || [];
  const byUser = data?.by_user || [];
  const totalTokens = Math.max(0, data?.totals.total_tokens ?? 0);
  const totalCostUsd = Math.max(0, data?.totals.cost_usd ?? 0);

  const effectiveSourceMode = sourceMode === "cost" && totalCostUsd <= 0 ? "tokens" : sourceMode;
  const effectiveModelMode = modelMode === "cost" && totalCostUsd <= 0 ? "tokens" : modelMode;

  const sortedSources = useMemo(
    () =>
      [...bySource].sort((a, b) =>
        effectiveSourceMode === "cost"
          ? (b.cost_usd ?? 0) - (a.cost_usd ?? 0) || b.total_tokens - a.total_tokens
          : b.total_tokens - a.total_tokens,
      ),
    [bySource, effectiveSourceMode],
  );

  const sortedModels = useMemo(
    () =>
      [...byModel].sort((a, b) =>
        effectiveModelMode === "cost"
          ? (b.cost_usd ?? 0) - (a.cost_usd ?? 0) || b.total_tokens - a.total_tokens
          : b.total_tokens - a.total_tokens,
      ),
    [byModel, effectiveModelMode],
  );

  const maxSourceVal = Math.max(
    effectiveSourceMode === "cost" ? 0.000001 : 1,
    ...sortedSources.map((row) =>
      effectiveSourceMode === "cost" ? (row.cost_usd ?? 0) : row.total_tokens,
    ),
  );
  const maxModelVal = Math.max(
    effectiveModelMode === "cost" ? 0.000001 : 1,
    ...sortedModels.map((row) =>
      effectiveModelMode === "cost" ? (row.cost_usd ?? 0) : row.total_tokens,
    ),
  );

  const daysShown = useMemo<DayPoint[]>(() => {
    if (!data) return [];
    const recorded = new Map(data.by_day.map((row) => [row.day, row]));
    if (recorded.size === 0) return [];
    return Array.from({ length: data.days }, (_, index) => {
      const day = new Date();
      day.setUTCDate(day.getUTCDate() - data.days + 1 + index);
      const key = day.toISOString().slice(0, 10);
      const hit = recorded.get(key);
      return hit
        ? {
            day: hit.day,
            total_tokens: hit.total_tokens,
            events: hit.events,
            cost_usd: hit.cost_usd ?? 0,
          }
        : { day: key, total_tokens: 0, events: 0, cost_usd: 0 };
    });
  }, [data]);

  const donutTotal = effectiveSourceMode === "cost" ? totalCostUsd : totalTokens;

  const donutSegments = useMemo(() => {
    if (sortedSources.length === 0 || donutTotal <= 0) return [];
    const radius = 50;
    const circumference = 2 * Math.PI * radius;
    let offset = 0;
    return sortedSources.map((row, index) => {
      const val = effectiveSourceMode === "cost" ? (row.cost_usd ?? 0) : row.total_tokens;
      const share = val / donutTotal;
      const length = val > 0 ? Math.max(2, share * circumference) : 0;
      const seg = {
        ...row,
        color: PALETTE[index % PALETTE.length],
        share,
        dasharray: `${length} ${Math.max(0, circumference - length)}`,
        dashoffset: -offset,
      };
      offset += share * circumference;
      return seg;
    });
  }, [sortedSources, donutTotal, effectiveSourceMode]);

  const focusedSource = donutSegments.find((s) => s.source === activeSource) ?? null;

  return (
    <div className="space-y-4">
      <InteractiveTimelineChart
        days={daysShown}
        rangeDays={data?.days ?? 30}
        currency={currency}
        fxRates={fxRates}
      />

      <div className="grid gap-4 lg:grid-cols-2">
        {/* Source Breakdown: Donut + Interactive Two-Tone Stacked Bars (bounded height & width) */}
        <Card className="flex max-h-[460px] min-w-0 flex-col overflow-hidden rounded-xl border-hairline bg-card p-4 sm:p-5">
          <div className="flex shrink-0 flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <Layers className="h-4 w-4 shrink-0 text-fg-muted" />
                <h2 className="truncate text-sm font-semibold tracking-tight text-fg">
                  {t("usage.bySource")}
                </h2>
              </div>
              <p className="mt-1 text-[11.5px] text-fg-muted">{t("usage.bySourceHint")}</p>
            </div>
            <div className="inline-flex shrink-0 items-center rounded-lg border border-hairline bg-sidebar p-0.5">
              {(
                [
                  ["cost", t("usage.byCost")],
                  ["tokens", t("usage.byTokens")],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setSourceMode(key)}
                  className={cn(
                    "cursor-pointer rounded-md px-2 py-0.5 text-[10.5px] font-medium transition-all",
                    effectiveSourceMode === key
                      ? "bg-card text-fg shadow-2xs"
                      : "text-fg-muted hover:text-fg",
                  )}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {sortedSources.length === 0 ? (
            <div className="mt-4 flex flex-1 items-center justify-center rounded-lg border border-dashed border-hairline bg-sidebar/30 py-10 text-xs text-fg-muted">
              {t("usage.empty")}
            </div>
          ) : (
            <div className="mt-4 min-h-0 flex-1 overflow-auto pr-1">
              <div className="grid min-w-[300px] gap-5 sm:grid-cols-[140px_1fr] sm:items-start">
                {/* Interactive SVG Donut */}
                <div className="relative mx-auto h-[132px] w-[132px] shrink-0 sm:sticky sm:top-2">
                  <svg viewBox="0 0 132 132" className="h-full w-full -rotate-90">
                    <circle
                      cx="66"
                      cy="66"
                      r="50"
                      fill="none"
                      stroke="currentColor"
                      strokeOpacity="0.08"
                      strokeWidth="14"
                    />
                    {donutSegments.map((seg) => {
                      const isFocused = activeSource === seg.source;
                      const dimmed = activeSource !== null && !isFocused;
                      return (
                        <circle
                          key={seg.source}
                          cx="66"
                          cy="66"
                          r="50"
                          fill="none"
                          stroke={seg.color}
                          strokeWidth={isFocused ? 17 : 14}
                          strokeDasharray={seg.dasharray}
                          strokeDashoffset={seg.dashoffset}
                          strokeLinecap="butt"
                          opacity={dimmed ? 0.28 : 0.92}
                          className="cursor-pointer transition-all duration-150"
                          onMouseEnter={() => setActiveSource(seg.source)}
                          onMouseLeave={() => setActiveSource(null)}
                        />
                      );
                    })}
                  </svg>
                  <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center px-3 text-center">
                    <span className="max-w-[84px] truncate font-mono text-xs font-semibold text-fg tabular-nums sm:text-sm">
                      {focusedSource
                        ? `${Math.round(focusedSource.share * 100)}%`
                        : effectiveSourceMode === "cost"
                          ? formatMoney(totalCostUsd, currency, fxRates, { compact: true })
                          : formatTokens(totalTokens)}
                    </span>
                    <span className="mt-0.5 max-w-[82px] truncate text-[10px] text-fg-muted">
                      {focusedSource
                        ? SOURCE_LABEL[focusedSource.source]
                          ? t(SOURCE_LABEL[focusedSource.source])
                          : focusedSource.source
                        : effectiveSourceMode === "cost"
                          ? t("usage.metricCost")
                          : "Total"}
                    </span>
                  </div>
                </div>

                {/* Synchronized Source Rows */}
                <div className="min-w-0 space-y-2">
                  {donutSegments.map((row) => {
                    const isFocused = activeSource === row.source;
                    const primaryVal =
                      effectiveSourceMode === "cost" ? (row.cost_usd ?? 0) : row.total_tokens;
                    const totalWidthPct =
                      primaryVal > 0 ? Math.max(3, Math.round((primaryVal / maxSourceVal) * 100)) : 0;
                    const inRatio =
                      effectiveSourceMode === "cost"
                        ? (row.cost_usd ?? 0) > 0
                          ? ((row.input_cost_usd ?? 0) / (row.cost_usd ?? 1)) * 100
                          : 100
                        : row.total_tokens > 0
                          ? (row.prompt_tokens / row.total_tokens) * 100
                          : 100;
                    return (
                      <div
                        key={row.source}
                        onMouseEnter={() => setActiveSource(row.source)}
                        onMouseLeave={() => setActiveSource(null)}
                        className={cn(
                          "rounded-lg border px-2.5 py-2 transition-colors",
                          isFocused
                            ? "border-hairline-strong bg-sidebar/80"
                            : "border-transparent hover:bg-sidebar/50",
                        )}
                      >
                        <div className="flex items-center justify-between gap-2 text-xs">
                          <span className="flex min-w-0 items-center gap-2 font-medium text-fg">
                            <span
                              className="h-2.5 w-2.5 shrink-0 rounded-full"
                              style={{ backgroundColor: row.color }}
                            />
                            <span className="truncate">
                              {SOURCE_LABEL[row.source] ? t(SOURCE_LABEL[row.source]) : row.source}
                            </span>
                          </span>
                          <span className="shrink-0 font-mono text-[11.5px] font-semibold text-fg tabular-nums">
                            {effectiveSourceMode === "cost"
                              ? formatMoney(row.cost_usd ?? 0, currency, fxRates)
                              : formatTokens(row.total_tokens)}
                            <span className="ml-1.5 font-normal text-fg-muted">
                              {Math.round(row.share * 100)}%
                            </span>
                          </span>
                        </div>
                        {/* Two-tone Prompt vs Output proportional bar */}
                        <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-muted">
                          {totalWidthPct > 0 && (
                            <div
                              className="flex h-full overflow-hidden rounded-full transition-all duration-300"
                              style={{ width: `${totalWidthPct}%` }}
                            >
                              <div
                                className="h-full bg-delta-shifted"
                                style={{ width: `${inRatio}%` }}
                              />
                              <div className="h-full flex-1 bg-delta-reused" />
                            </div>
                          )}
                        </div>
                        <div className="mt-1 flex flex-wrap items-center justify-between gap-x-2 text-[10.5px] text-fg-muted tabular-nums">
                          <span>
                            {t("usage.eventsCount", { count: row.events })}
                            {" · "}
                            {effectiveSourceMode === "cost"
                              ? `${formatTokens(row.total_tokens)} tok`
                              : formatMoney(row.cost_usd ?? 0, currency, fxRates)}
                          </span>
                          <span className="font-mono">
                            ↑{formatTokens(row.prompt_tokens)} · ↓{formatTokens(row.output_tokens)}
                          </span>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          )}
        </Card>

        {/* Model Breakdown (bounded height & width) */}
        <Card className="flex max-h-[460px] min-w-0 flex-col overflow-hidden rounded-xl border-hairline bg-card p-4 sm:p-5">
          <div className="flex shrink-0 flex-wrap items-start justify-between gap-2">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <Cpu className="h-4 w-4 shrink-0 text-fg-muted" />
                <h2 className="truncate text-sm font-semibold tracking-tight text-fg">
                  {t("usage.byModel")}
                </h2>
              </div>
              <p className="mt-1 text-[11.5px] text-fg-muted">{t("usage.byModelHint")}</p>
            </div>
            <div className="inline-flex shrink-0 items-center rounded-lg border border-hairline bg-sidebar p-0.5">
              {(
                [
                  ["cost", t("usage.byCost")],
                  ["tokens", t("usage.byTokens")],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setModelMode(key)}
                  className={cn(
                    "cursor-pointer rounded-md px-2 py-0.5 text-[10.5px] font-medium transition-all",
                    effectiveModelMode === key
                      ? "bg-card text-fg shadow-2xs"
                      : "text-fg-muted hover:text-fg",
                  )}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {sortedModels.length === 0 ? (
            <div className="mt-4 flex flex-1 items-center justify-center rounded-lg border border-dashed border-hairline bg-sidebar/30 py-10 text-xs text-fg-muted">
              {t("usage.empty")}
            </div>
          ) : (
            <div className="mt-4 min-h-0 flex-1 space-y-2.5 overflow-auto pr-1">
              {sortedModels.map((row, index) => {
                const denom = effectiveModelMode === "cost" ? totalCostUsd : totalTokens;
                const val = effectiveModelMode === "cost" ? (row.cost_usd ?? 0) : row.total_tokens;
                const sharePct = denom > 0 ? Math.round((val / denom) * 100) : 0;
                const widthPct = val > 0 ? Math.max(3, Math.round((val / maxModelVal) * 100)) : 0;
                const accent = PALETTE[index % PALETTE.length];
                return (
                  <div
                    key={row.model}
                    className="min-w-[260px] rounded-xl border border-hairline bg-sidebar/25 px-3.5 py-2.5 transition-colors hover:border-hairline-strong hover:bg-sidebar/55"
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span
                            className="h-2 w-2 shrink-0 rounded-full"
                            style={{ backgroundColor: accent }}
                          />
                          <span
                            className="truncate font-mono text-xs font-medium text-fg"
                            title={row.model}
                          >
                            {row.model}
                          </span>
                          <PriceSourceBadge source={row.price_source} priced={row.priced} />
                        </div>
                        <div className="mt-1.5 flex flex-wrap items-center gap-1">
                          {row.sources.map((source) => (
                            <Badge key={source} className="text-[10px]">
                              {SOURCE_LABEL[source] ? t(SOURCE_LABEL[source]) : source}
                            </Badge>
                          ))}
                          {row.priced && (row.input_price_per_m ?? 0) > 0 && (
                            <span className="ml-1 font-mono text-[10px] text-fg-muted tabular-nums">
                              ↑{formatUnitPricePerM(row.input_price_per_m, currency, fxRates)}
                              {(row.output_price_per_m ?? 0) > 0
                                ? ` · ↓${formatUnitPricePerM(row.output_price_per_m, currency, fxRates)}`
                                : ""}
                              /1M
                            </span>
                          )}
                        </div>
                      </div>
                      <div className="shrink-0 text-right tabular-nums">
                        <div className="font-mono text-xs font-semibold text-fg">
                          {effectiveModelMode === "cost"
                            ? row.priced === false
                              ? "—"
                              : formatMoney(row.cost_usd ?? 0, currency, fxRates)
                            : formatTokens(row.total_tokens)}
                        </div>
                        <div className="mt-0.5 text-[10.5px] text-fg-muted">
                          {effectiveModelMode === "cost"
                            ? `${formatTokens(row.total_tokens)} tok · ${sharePct}%`
                            : `${row.priced === false ? "—" : formatMoney(row.cost_usd ?? 0, currency, fxRates)} · ${sharePct}%`}
                        </div>
                      </div>
                    </div>
                    <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-muted">
                      {widthPct > 0 && (
                        <div
                          className="h-full rounded-full transition-all duration-300"
                          style={{ width: `${widthPct}%`, backgroundColor: accent, opacity: 0.82 }}
                        />
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </Card>
      </div>

      {/* Model Cost & Unit Pricing Matrix (bounded height & width) */}
      <ModelPricingCard
        models={byModel}
        totalCostUsd={totalCostUsd}
        currency={currency}
        fxRates={fxRates}
      />

      {/* User Attribution Table (bounded height & width) */}
      <Card className="flex max-h-[380px] min-w-0 flex-col overflow-hidden rounded-xl border-hairline bg-card">
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-hairline px-4 py-3.5 sm:px-5">
          <div className="flex items-center gap-2">
            <Users className="h-4 w-4 text-fg-muted" />
            <h2 className="text-sm font-semibold tracking-tight text-fg">
              {t("usage.byUser")}
            </h2>
          </div>
          <span className="text-[11.5px] text-fg-muted">{t("usage.byUserHint")}</span>
        </div>
        <div className="min-h-0 flex-1 overflow-auto">
          <table className="w-full min-w-[620px] text-left text-xs">
            <thead className="sticky top-0 z-10 bg-sidebar/95 text-[11px] uppercase tracking-wider text-fg-muted backdrop-blur-xs">
              <tr>
                <th className="px-4 py-2.5 font-medium sm:px-5">{t("usage.colUser")}</th>
                <th className="px-3 py-2.5 font-medium text-right">{t("usage.colCost")}</th>
                <th className="px-3 py-2.5 font-medium text-right">{t("usage.colTotal")}</th>
                <th className="hidden px-3 py-2.5 font-medium text-right sm:table-cell">
                  {locale === "zh" ? "输入 / 输出" : "Prompt / Output"}
                </th>
                <th className="px-3 py-2.5 font-medium text-right">{t("usage.colEvents")}</th>
                <th className="px-4 py-2.5 font-medium sm:px-5">{t("usage.colShare")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-hairline">
              {byUser.map((row) => {
                const denom = totalTokens || 1;
                const pct = Math.round((row.total_tokens / denom) * 100);
                const actorName = row.username || row.user_id || t("usage.workspaceActor");
                return (
                  <tr
                    key={row.user_id || "workspace"}
                    className="transition-colors hover:bg-sidebar/35"
                  >
                    <td className="max-w-[200px] px-4 py-2.5 sm:px-5">
                      <div className="flex items-center gap-2">
                        <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-hairline bg-sidebar font-mono text-[10px] font-semibold uppercase text-fg-secondary">
                          {actorName.slice(0, 2)}
                        </span>
                        <span className="truncate font-medium text-fg" title={actorName}>
                          {actorName}
                        </span>
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono font-semibold text-delta-reused tabular-nums">
                      {formatMoney(row.cost_usd ?? 0, currency, fxRates)}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono font-semibold text-fg tabular-nums">
                      {formatTokens(row.total_tokens)}
                    </td>
                    <td className="hidden whitespace-nowrap px-3 py-2.5 text-right font-mono text-[11px] text-fg-muted tabular-nums sm:table-cell">
                      ↑{formatTokens(row.prompt_tokens)} · ↓{formatTokens(row.output_tokens)}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono text-fg-secondary tabular-nums">
                      {row.events.toLocaleString()}
                    </td>
                    <td className="px-4 py-2.5 sm:px-5">
                      <div className="flex items-center gap-2.5">
                        <div className="h-1.5 min-w-[72px] flex-1 overflow-hidden rounded-full bg-muted">
                          <div
                            className="h-full rounded-full bg-delta-shifted transition-all duration-300"
                            style={{ width: `${Math.max(row.total_tokens > 0 ? 3 : 0, pct)}%` }}
                          />
                        </div>
                        <span className="w-9 text-right font-mono text-[11px] text-fg-muted tabular-nums">
                          {pct}%
                        </span>
                      </div>
                    </td>
                  </tr>
                );
              })}
              {byUser.length === 0 && (
                <tr>
                  <td colSpan={6} className="px-4 py-8 text-center text-xs text-fg-muted">
                    {t("usage.empty")}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
