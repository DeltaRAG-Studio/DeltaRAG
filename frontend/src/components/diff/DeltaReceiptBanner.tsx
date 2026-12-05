import { Clock, Cpu, Zap } from "lucide-react";
import type { DiffSummary } from "@/api/types";
import { Card } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { formatMs, formatPercent } from "@/lib/utils";

export function DeltaReceiptBanner({
  summary,
  version,
}: {
  summary: DiffSummary;
  version: number;
}) {
  const { t } = useI18n();
  const totalBar = Math.max(
    1,
    summary.reused + summary.shifted + summary.inserted + summary.expired,
  );
  const wReused = (summary.reused / totalBar) * 100;
  const wShifted = (summary.shifted / totalBar) * 100;
  const wInserted = (summary.inserted / totalBar) * 100;
  const wExpired = (summary.expired / totalBar) * 100;

  return (
    <Card className="p-3.5 sm:p-4">
      <div className="flex flex-wrap items-center justify-between gap-3 sm:gap-4">
        <div className="flex flex-wrap items-center gap-3 sm:gap-4">
          <div>
            <div className="text-[11px] font-medium text-fg-muted">
              {t("diff.reuseRatio", { ver: version })}
            </div>
            <div className="mt-0.5 flex flex-wrap items-baseline gap-2">
              <span className="font-mono text-xl sm:text-2xl font-semibold tabular-nums text-delta-reused">
                {formatPercent(summary.reuse_ratio)}
              </span>
              <span className="text-xs text-fg-muted">
                {t("diff.skippedCount", {
                  skipped: summary.reused + summary.shifted,
                  total: summary.total_new_units,
                })}
              </span>
            </div>
          </div>

          <div className="hidden sm:block h-9 w-px bg-hairline" />

          <div className="flex flex-wrap items-center gap-3 text-xs tabular-nums">
            <div className="flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-delta-reused" />
              <span className="text-fg-muted">{t("delta.reused")}</span>
              <span className="font-mono font-medium text-fg">{summary.reused}</span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-delta-shifted" />
              <span className="text-fg-muted">{t("delta.shifted")}</span>
              <span className="font-mono font-medium text-fg">{summary.shifted}</span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-delta-inserted" />
              <span className="text-fg-muted">{t("delta.inserted")}</span>
              <span className="font-mono font-medium text-fg">{summary.inserted}</span>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="h-2 w-2 rounded-full bg-delta-expired" />
              <span className="text-fg-muted">{t("delta.expired")}</span>
              <span className="font-mono font-medium text-fg">{summary.expired}</span>
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] tabular-nums">
          <span className="inline-flex items-center gap-1 rounded-md border border-hairline bg-sidebar px-2 py-1 text-fg-secondary">
            <Clock className="h-3 w-3 text-fg-muted" />
            {formatMs(summary.timings.total_ms)}
          </span>
          {summary.pages_total > 0 && (
            <span className="inline-flex items-center gap-1 rounded-md border border-hairline bg-sidebar px-2 py-1 text-fg-secondary">
              <Zap className="h-3 w-3 text-fg-muted" />
              {t("diff.pagesSkipped", {
                skipped: summary.pages_skipped,
                total: summary.pages_total,
              })}
            </span>
          )}
        </div>
      </div>

      <div className="mt-3 flex h-1.5 w-full overflow-hidden rounded-full bg-muted">
        {wReused > 0 && <div style={{ width: `${wReused}%` }} className="bg-delta-reused" />}
        {wShifted > 0 && <div style={{ width: `${wShifted}%` }} className="bg-delta-shifted" />}
        {wInserted > 0 && <div style={{ width: `${wInserted}%` }} className="bg-delta-inserted" />}
        {wExpired > 0 && <div style={{ width: `${wExpired}%` }} className="bg-delta-expired" />}
      </div>

      <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-[11px] text-fg-muted tabular-nums">
        <span className="inline-flex items-center gap-1">
          <Cpu className="h-3 w-3" /> {t("diff.stageTimings")}
        </span>
        <span>
          {t("diff.stageParse")} {formatMs(summary.timings.parse_ms)}
        </span>
        <span>
          {t("diff.stageDiff")} {formatMs(summary.timings.diff_ms)}
        </span>
        <span>
          {t("diff.stageEmbed")} {formatMs(summary.timings.embed_ms)}
        </span>
        <span>
          {t("diff.stageAlign")} {formatMs(summary.timings.align_ms)}
        </span>
        <span>
          {t("diff.stageCommit")} {formatMs(summary.timings.commit_ms)}
        </span>
      </div>
    </Card>
  );
}
