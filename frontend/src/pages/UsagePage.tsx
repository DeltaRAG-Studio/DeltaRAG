import { useQuery } from "@tanstack/react-query";
import {
  ArrowDownRight,
  ArrowUpRight,
  Building2,
  Coins,
  Gauge,
  Info,
  RefreshCw,
} from "lucide-react";
import { useState } from "react";
import { api } from "@/api/client";
import { Button, Card } from "@/components/ui/primitives";
import { UsageBreakdown, formatTokens } from "@/components/usage/UsageBreakdown";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";

const RANGES = [7, 30, 90] as const;

export function UsagePage() {
  const { t } = useI18n();
  const currentUser = useAuthStore((s) => s.currentUser);
  const activeTenant = useAuthStore((s) => s.activeTenant);
  const isAdmin =
    currentUser?.role === "admin" ||
    currentUser?.effective_role === "admin" ||
    currentUser?.tenant_roles?.[activeTenant?.tenant_id || ""] === "admin";
  const [days, setDays] = useState<number>(30);
  const [scope, setScope] = useState<"workspace" | "me">("me");

  const summary = useQuery({
    queryKey: ["usage-summary", activeTenant?.tenant_id, currentUser?.user_id, days, scope],
    queryFn: () => api.getUsageSummary(days, scope),
    staleTime: 20_000,
  });

  const data = summary.data;
  const totals = data?.totals;
  const totalTokens = totals?.total_tokens ?? 0;
  const promptPct = totalTokens > 0 ? Math.round(((totals?.prompt_tokens ?? 0) / totalTokens) * 100) : 0;
  const outputPct = totalTokens > 0 ? Math.round(((totals?.output_tokens ?? 0) / totalTokens) * 100) : 0;
  const estimatedPct = Math.round((data?.estimated_share ?? 0) * 100);
  const activeScope = data?.scope ?? scope;

  return (
    <div className="mx-auto w-full max-w-[1440px] space-y-5 px-3.5 py-4 sm:px-6 sm:py-5">
      {/* Studio Page Header */}
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-hairline pb-4">
        <div className="space-y-1">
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
          </div>
          <p className="max-w-2xl text-xs leading-relaxed text-fg-muted sm:text-[13px]">
            {t("usage.subtitle")}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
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
            onClick={() => void summary.refetch()}
            disabled={summary.isFetching}
            className="h-8 rounded-lg"
          >
            <RefreshCw className={cn("h-3.5 w-3.5", summary.isFetching && "animate-spin")} />
            {summary.isFetching ? t("usage.refreshing") : t("usage.refresh")}
          </Button>
        </div>
      </div>

      {summary.isError && (
        <Card className="rounded-xl border-delta-danger/30 bg-delta-danger/8 p-4 text-xs text-delta-danger">
          {(summary.error as Error).message}
        </Card>
      )}

      {/* 4-Card KPI Strip */}
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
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
            <div className="mt-2.5 flex items-baseline gap-2">
              <span className="font-mono text-2xl font-semibold tracking-tight text-fg tabular-nums">
                {card.value}
              </span>
              {card.badge && (
                <span className="rounded-md bg-sidebar px-1.5 py-0.5 font-mono text-[10.5px] font-medium text-fg-muted tabular-nums">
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

      <UsageBreakdown data={data} />

      <Card className="flex gap-3 rounded-xl border-hairline bg-sidebar/35 p-4 text-[11.5px] leading-relaxed text-fg-muted">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-fg-muted" />
        <div className="space-y-1">
          <p>{t("usage.disclaimer")}</p>
          <p>{t("usage.attribution")}</p>
        </div>
      </Card>
    </div>
  );
}
