import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDownRight,
  ArrowUpRight,
  Building2,
  Coins,
  Gauge,
  Info,
  RefreshCw,
  Wallet,
} from "lucide-react";
import { useMemo, useState } from "react";
import { api } from "@/api/client";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Button, Card } from "@/components/ui/primitives";
import { KpiCardsSkeleton, Skeleton } from "@/components/ui/Skeleton";
import { UsageBreakdown, formatTokens } from "@/components/usage/UsageBreakdown";
import { useI18n } from "@/i18n";
import {
  CURRENCIES,
  formatMoney,
  fxRateFor,
  isCurrencyCode,
  readStoredCurrency,
  writeStoredCurrency,
  type CurrencyCode,
} from "@/lib/currency";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";

const RANGES = [7, 30, 90] as const;

export function UsagePage() {
  const { t, locale } = useI18n();
  const qc = useQueryClient();
  const currentUser = useAuthStore((s) => s.currentUser);
  const activeTenant = useAuthStore((s) => s.activeTenant);
  const isAdmin =
    currentUser?.role === "admin" ||
    currentUser?.effective_role === "admin" ||
    currentUser?.tenant_roles?.[activeTenant?.tenant_id || ""] === "admin";
  const [days, setDays] = useState<number>(30);
  const [scope, setScope] = useState<"workspace" | "me">("me");
  const [currency, setCurrency] = useState<CurrencyCode>(() => readStoredCurrency(locale));
  const [refreshingPricing, setRefreshingPricing] = useState(false);

  const queryKey = ["usage-summary", activeTenant?.tenant_id, currentUser?.user_id, days, scope];

  const summary = useQuery({
    queryKey,
    queryFn: () => api.getUsageSummary(days, scope),
    staleTime: 20_000,
  });

  const handleCurrencyChange = (next: string) => {
    if (!isCurrencyCode(next)) return;
    setCurrency(next);
    writeStoredCurrency(next);
  };

  const handleRefresh = async () => {
    setRefreshingPricing(true);
    try {
      const fresh = await api.getUsageSummary(days, scope, true);
      qc.setQueryData(queryKey, fresh);
    } catch {
      await summary.refetch();
    } finally {
      setRefreshingPricing(false);
    }
  };

  const currencyOptions = useMemo(
    () =>
      CURRENCIES.map((item) => ({
        value: item.code,
        label: `${item.code} ${item.symbol}`,
        description: locale === "zh" ? item.labelZh : item.labelEn,
      })),
    [locale],
  );

  const data = summary.data;
  const totals = data?.totals;
  const pricing = data?.pricing;
  const fxRates = pricing?.fx_rates;
  const totalTokens = totals?.total_tokens ?? 0;
  const totalCostUsd = totals?.cost_usd ?? 0;
  const inputCostUsd = totals?.input_cost_usd ?? 0;
  const outputCostUsd = totals?.output_cost_usd ?? 0;
  const promptPct = totalTokens > 0 ? Math.round(((totals?.prompt_tokens ?? 0) / totalTokens) * 100) : 0;
  const outputPct = totalTokens > 0 ? Math.round(((totals?.output_tokens ?? 0) / totalTokens) * 100) : 0;
  const inputCostPct = totalCostUsd > 0 ? Math.round((inputCostUsd / totalCostUsd) * 100) : 100;
  const estimatedPct = Math.round((data?.estimated_share ?? 0) * 100);
  const pricedPct = Math.round((pricing?.priced_token_share ?? 1) * 100);
  const activeScope = data?.scope ?? scope;
  const currentRate = fxRateFor(currency, fxRates);
  const fxSourceLabel =
    pricing?.fx_source && pricing.fx_source !== "builtin"
      ? `${t("usage.fxLive")} (${pricing.fx_source})`
      : t("usage.fxReference");
  const isBusy = summary.isFetching || refreshingPricing;

  return (
    <div className="mx-auto w-full max-w-[1440px] space-y-5 overflow-x-hidden px-3.5 py-4 sm:px-6 sm:py-5">
      {/* Studio Page Header */}
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-hairline pb-4">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-lg font-semibold tracking-tight text-fg sm:text-xl">
              {t("page.usage")}
            </h1>
            {activeTenant?.name && (
              <span className="inline-flex items-center gap-1 rounded-full border border-hairline bg-sidebar px-2 py-0.5 text-[11px] font-medium text-fg-secondary">
                <Building2 className="h-3 w-3 text-fg-muted" />
                <span>{activeTenant.name}</span>
              </span>
            )}
            {currency !== "USD" && (
              <span
                className="inline-flex items-center gap-1 rounded-full border border-hairline bg-sidebar px-2 py-0.5 font-mono text-[10.5px] text-fg-muted tabular-nums"
                title={fxSourceLabel}
              >
                {t("usage.fxRateBadge", {
                  rate: currentRate >= 100 ? currentRate.toFixed(1) : currentRate.toFixed(2),
                  currency,
                })}
                <span className="text-[9.5px] opacity-75">
                  · {pricing?.fx_source && pricing.fx_source !== "builtin" ? t("usage.fxLive") : t("usage.fxReference")}
                </span>
              </span>
            )}
          </div>
          <p className="max-w-2xl text-xs leading-relaxed text-fg-muted sm:text-[13px]">
            {t("usage.subtitle")}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Currency selector */}
          <div className="w-[126px]">
            <OptionSelect
              size="sm"
              value={currency}
              onValueChange={handleCurrencyChange}
              options={currencyOptions}
              ariaLabel={t("usage.currency")}
            />
          </div>

          {/* Range segmented control */}
          <div className="inline-flex items-center rounded-lg border border-hairline bg-sidebar p-0.5">
            {RANGES.map((range) => (
              <button
                key={range}
                type="button"
                onClick={() => setDays(range)}
                className={cn(
                  "cursor-pointer rounded-md px-2.5 py-1 text-xs font-medium transition-all",
                  days === range
                    ? "bg-card text-fg shadow-2xs"
                    : "text-fg-muted hover:text-fg",
                )}
              >
                {t("usage.rangeDays", { count: range })}
              </button>
            ))}
          </div>

          {/* Scope segmented control (Admin) */}
          {isAdmin && (
            <div className="inline-flex items-center rounded-lg border border-hairline bg-sidebar p-0.5">
              {(["workspace", "me"] as const).map((value) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => setScope(value)}
                  className={cn(
                    "cursor-pointer rounded-md px-2.5 py-1 text-xs font-medium transition-all",
                    activeScope === value
                      ? "bg-card text-fg shadow-2xs"
                      : "text-fg-muted hover:text-fg",
                  )}
                >
                  {value === "workspace" ? t("usage.scopeWorkspace") : t("usage.scopeMe")}
                </button>
              ))}
            </div>
          )}

          <Button
            variant="secondary"
            size="sm"
            onClick={() => void handleRefresh()}
            disabled={isBusy}
            className="h-8 rounded-lg"
          >
            <RefreshCw className={cn("h-3.5 w-3.5", isBusy && "animate-spin")} />
            {isBusy ? t("usage.refreshing") : t("usage.refresh")}
          </Button>
        </div>
      </div>

      {summary.isError && (
        <Card className="max-h-[140px] min-w-0 overflow-auto rounded-xl border-delta-danger/30 bg-delta-danger/8 p-4 text-xs text-delta-danger">
          {(summary.error as Error).message}
        </Card>
      )}

      {/* 5-Card KPI Strip (with Estimated Cost highlight + bounded card dimensions) */}
      {summary.isLoading && !summary.data ? (
        <div className="space-y-4">
          <KpiCardsSkeleton count={4} />
          <Skeleton className="h-64 w-full rounded-xl" />
        </div>
      ) : (
      <>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        {/* Estimated Cost Card */}
        <Card className="flex max-h-[176px] min-w-0 flex-col overflow-auto rounded-xl border-hairline bg-card p-4 transition-colors hover:border-hairline-strong">
          <div className="flex items-center justify-between gap-2">
            <span className="truncate text-xs font-medium text-fg-secondary">
              {t("usage.estimatedCost")}
            </span>
            <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-delta-reused/20 bg-delta-reused/10 text-delta-reused">
              <Wallet className="h-3.5 w-3.5" />
            </span>
          </div>
          <div className="mt-2.5 flex items-baseline gap-2">
            <span
              className="truncate font-mono text-2xl font-semibold tracking-tight text-delta-reused tabular-nums"
              title={formatMoney(totalCostUsd, currency, fxRates)}
            >
              {formatMoney(totalCostUsd, currency, fxRates)}
            </span>
            <span className="shrink-0 rounded-md bg-sidebar px-1.5 py-0.5 font-mono text-[10.5px] font-medium text-fg-muted">
              {currency}
            </span>
          </div>
          <div className="mt-2.5 flex h-1 w-full overflow-hidden rounded-full bg-muted">
            {totalCostUsd > 0 && (
              <>
                <div
                  className="h-full bg-delta-shifted transition-all duration-300"
                  style={{ width: `${Math.min(100, Math.max(0, inputCostPct))}%` }}
                />
                <div className="h-full flex-1 bg-delta-reused transition-all duration-300" />
              </>
            )}
          </div>
          <p className="mt-2 text-[11px] leading-relaxed text-fg-muted tabular-nums">
            {t("usage.costSplitHint", {
              input: formatMoney(inputCostUsd, currency, fxRates),
              output: formatMoney(outputCostUsd, currency, fxRates),
            })}
            {pricedPct < 100 && ` · ${t("usage.costCoverageHint", { pct: pricedPct })}`}
          </p>
        </Card>

        {[
          {
            key: "total",
            label: t("usage.totalTokens"),
            value: formatTokens(totalTokens),
            badge: null as string | null,
            hint: t("usage.totalHint", { count: totals?.events ?? 0 }),
            icon: Coins,
            tone: "text-accent bg-accent/10 border-accent/20",
            barPct: null as number | null,
            barColor: "bg-accent",
          },
          {
            key: "prompt",
            label: t("usage.promptTokens"),
            value: formatTokens(totals?.prompt_tokens ?? 0),
            badge: totalTokens > 0 ? `${promptPct}%` : null,
            hint: t("usage.promptHint"),
            icon: ArrowUpRight,
            tone: "text-delta-shifted bg-delta-shifted/10 border-delta-shifted/20",
            barPct: totalTokens > 0 ? promptPct : 0,
            barColor: "bg-delta-shifted",
          },
          {
            key: "output",
            label: t("usage.outputTokens"),
            value: formatTokens(totals?.output_tokens ?? 0),
            badge: totalTokens > 0 ? `${outputPct}%` : null,
            hint: t("usage.outputHint"),
            icon: ArrowDownRight,
            tone: "text-delta-reused bg-delta-reused/10 border-delta-reused/20",
            barPct: totalTokens > 0 ? outputPct : 0,
            barColor: "bg-delta-reused",
          },
          {
            key: "estimated",
            label: t("usage.estimatedShare"),
            value: `${estimatedPct}%`,
            badge: null,
            hint: t("usage.estimatedHint"),
            icon: Gauge,
            tone: "text-delta-inserted bg-delta-inserted/10 border-delta-inserted/20",
            barPct: estimatedPct,
            barColor: "bg-delta-inserted",
          },
        ].map((card) => (
          <Card
            key={card.key}
            className="flex max-h-[176px] min-w-0 flex-col overflow-auto rounded-xl border-hairline bg-card p-4 transition-colors hover:border-hairline-strong"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="truncate text-xs font-medium text-fg-secondary">{card.label}</span>
              <span
                className={cn(
                  "inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border",
                  card.tone,
                )}
              >
                <card.icon className="h-3.5 w-3.5" />
              </span>
            </div>
            <div className="mt-2.5 flex items-baseline gap-2">
              <span className="truncate font-mono text-2xl font-semibold tracking-tight text-fg tabular-nums">
                {card.value}
              </span>
              {card.badge && (
                <span className="shrink-0 rounded-md bg-sidebar px-1.5 py-0.5 font-mono text-[10.5px] font-medium text-fg-muted tabular-nums">
                  {card.badge}
                </span>
              )}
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
      </div>

      <UsageBreakdown data={data} currency={currency} fxRates={fxRates} />

      <Card className="flex max-h-[180px] min-w-0 gap-3 overflow-auto rounded-xl border-hairline bg-sidebar/35 p-4 text-[11.5px] leading-relaxed text-fg-muted">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-fg-muted" />
        <div className="min-w-0 space-y-1">
          <p>{t("usage.disclaimer")}</p>
          <p>{t("usage.pricingNote", { fxSource: fxSourceLabel })}</p>
          {pricing && pricing.unpriced_models.length > 0 && (
            <p className="font-mono text-[11px] text-delta-inserted">
              {t("usage.unpricedModelsNotice", {
                models: pricing.unpriced_models.join(", "),
              })}
            </p>
          )}
          <p>{t("usage.attribution")}</p>
        </div>
      </Card>
      </>
      )}
    </div>
  );
}
