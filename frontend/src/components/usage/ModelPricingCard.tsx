import { Receipt } from "lucide-react";
import { useMemo } from "react";
import type { UsageByModel } from "@/api/types";
import { Badge, Card } from "@/components/ui/primitives";
import { useI18n, type MessageKey } from "@/i18n";
import {
  formatMoney,
  formatUnitPricePerM,
  type CurrencyCode,
} from "@/lib/currency";
import { cn } from "@/lib/utils";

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

function formatTokensCompact(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}k`;
  return String(Math.round(value));
}

export function PriceSourceBadge({
  source,
  priced,
}: {
  source?: string;
  priced?: boolean;
}) {
  const { t } = useI18n();
  if (!priced || source === "unpriced") {
    return (
      <Badge className="border-delta-inserted/30 bg-delta-inserted/10 text-[10px] text-delta-inserted">
        {t("usage.priceSourceUnpriced")}
      </Badge>
    );
  }
  if (source === "local_free") {
    return (
      <Badge className="border-delta-reused/30 bg-delta-reused/10 text-[10px] text-delta-reused">
        {t("usage.priceSourceLocal")}
      </Badge>
    );
  }
  if (source === "models.dev" || source === "openrouter") {
    return (
      <Badge className="border-delta-shifted/30 bg-delta-shifted/10 font-mono text-[10px] text-delta-shifted">
        {source}
      </Badge>
    );
  }
  return (
    <Badge className="text-[10px] text-fg-muted">
      {t("usage.priceSourceBuiltin")}
    </Badge>
  );
}

export function ModelPricingCard({
  models,
  totalCostUsd,
  currency,
  fxRates,
}: {
  models: UsageByModel[];
  totalCostUsd: number;
  currency: CurrencyCode;
  fxRates?: Record<string, number>;
}) {
  const { t, locale } = useI18n();

  const sorted = useMemo(
    () =>
      [...models].sort(
        (a, b) =>
          (b.cost_usd ?? 0) - (a.cost_usd ?? 0) ||
          b.total_tokens - a.total_tokens,
      ),
    [models],
  );

  const maxCost = useMemo(
    () => Math.max(0.000001, ...sorted.map((m) => m.cost_usd ?? 0)),
    [sorted],
  );

  return (
    <Card className="flex max-h-[460px] min-w-0 flex-col overflow-hidden rounded-xl border-hairline bg-card">
      <div className="flex shrink-0 flex-wrap items-start justify-between gap-2 border-b border-hairline px-4 py-3.5 sm:px-5">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <Receipt className="h-4 w-4 shrink-0 text-fg-muted" />
            <h2 className="truncate text-sm font-semibold tracking-tight text-fg">
              {t("usage.pricingMatrixTitle")}
            </h2>
          </div>
          <p className="mt-1 text-[11.5px] text-fg-muted">
            {t("usage.pricingMatrixHint")}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-3 text-[10.5px] text-fg-muted">
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-delta-shifted" />
            {locale === "zh" ? "输入费用" : "Input cost"}
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full bg-delta-reused" />
            {locale === "zh" ? "输出费用" : "Output cost"}
          </span>
        </div>
      </div>

      {sorted.length === 0 ? (
        <div className="m-4 flex items-center justify-center rounded-lg border border-dashed border-hairline bg-sidebar/30 py-10 text-xs text-fg-muted">
          {t("usage.empty")}
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-auto">
          <table className="w-full min-w-[760px] text-left text-xs">
            <thead className="sticky top-0 z-10 bg-sidebar/95 text-[11px] uppercase tracking-wider text-fg-muted backdrop-blur-xs">
              <tr>
                <th className="px-4 py-2.5 font-medium sm:px-5">{t("usage.colModel")}</th>
                <th className="px-3 py-2.5 font-medium">{t("usage.colSources")}</th>
                <th className="px-3 py-2.5 font-medium text-right">{t("usage.colInputPrice")}</th>
                <th className="px-3 py-2.5 font-medium text-right">{t("usage.colOutputPrice")}</th>
                <th className="px-3 py-2.5 font-medium text-right">{t("usage.colTokenSplit")}</th>
                <th className="px-3 py-2.5 font-medium text-right">{t("usage.colCost")}</th>
                <th className="px-3 py-2.5 font-medium">{t("usage.colShare")}</th>
                <th className="px-4 py-2.5 font-medium sm:px-5">{t("usage.colPriceSource")}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-hairline">
              {sorted.map((row) => {
                const cost = row.cost_usd ?? 0;
                const inCost = row.input_cost_usd ?? 0;
                const costShare =
                  totalCostUsd > 0 ? Math.round((cost / totalCostUsd) * 100) : 0;
                const barWidth =
                  cost > 0 ? Math.max(4, Math.round((cost / maxCost) * 100)) : 0;
                const inPct = cost > 0 ? (inCost / cost) * 100 : 100;
                return (
                  <tr
                    key={row.model}
                    className="transition-colors hover:bg-sidebar/35"
                  >
                    <td className="max-w-[210px] px-4 py-2.5 sm:px-5">
                      <div
                        className="truncate font-mono text-xs font-medium text-fg"
                        title={row.model}
                      >
                        {row.model}
                      </div>
                      <div className="mt-0.5 text-[10.5px] text-fg-muted tabular-nums">
                        {t("usage.eventsCount", { count: row.events })}
                      </div>
                    </td>
                    <td className="max-w-[180px] px-3 py-2.5">
                      <div className="flex flex-wrap gap-1">
                        {row.sources.map((src) => (
                          <Badge key={src} className="text-[10px]">
                            {SOURCE_LABEL[src] ? t(SOURCE_LABEL[src]) : src}
                          </Badge>
                        ))}
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono text-[11.5px] text-fg-secondary tabular-nums">
                      {formatUnitPricePerM(row.input_price_per_m, currency, fxRates)}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono text-[11.5px] text-fg-secondary tabular-nums">
                      {formatUnitPricePerM(row.output_price_per_m, currency, fxRates)}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono text-[11px] text-fg-muted tabular-nums">
                      ↑{formatTokensCompact(row.prompt_tokens ?? row.total_tokens)} · ↓
                      {formatTokensCompact(row.output_tokens ?? 0)}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-right font-mono font-semibold text-fg tabular-nums">
                      {row.priced === false
                        ? "—"
                        : formatMoney(cost, currency, fxRates)}
                    </td>
                    <td className="min-w-[130px] px-3 py-2.5">
                      <div className="flex items-center gap-2">
                        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
                          {barWidth > 0 && (
                            <div
                              className="flex h-full overflow-hidden rounded-full transition-all duration-300"
                              style={{ width: `${barWidth}%` }}
                            >
                              <div
                                className="h-full bg-delta-shifted"
                                style={{ width: `${inPct}%` }}
                              />
                              <div className="h-full flex-1 bg-delta-reused" />
                            </div>
                          )}
                        </div>
                        <span
                          className={cn(
                            "w-8 text-right font-mono text-[11px] tabular-nums",
                            costShare > 0 ? "text-fg-secondary" : "text-fg-muted",
                          )}
                        >
                          {costShare}%
                        </span>
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-4 py-2.5 sm:px-5">
                      <PriceSourceBadge
                        source={row.price_source}
                        priced={row.priced}
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
