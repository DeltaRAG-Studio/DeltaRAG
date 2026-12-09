import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { ResearchReport, ResearchStudy } from "@/api/types";
import { ReportDigestError, downloadVerifiedReport } from "@/components/benchmark/researchDownload";
import { researchCopy } from "@/components/benchmark/researchCopy";
import { Badge, Button, Card, Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";

const comparisonKey = {
  frozen_protocol: "frozenProtocol",
  within_protocol: "withinProtocol",
  not_comparable: "notComparable",
} as const;

export function ResearchPanel({ demo }: { demo: boolean }) {
  const { locale } = useI18n();
  const copy = researchCopy(locale);
  const zh = locale === "zh" || locale === "zh-TW";
  const text = (en: string, zhText: string) => (zh ? zhText : en);
  const catalog = useQuery({
    queryKey: ["benchmark-research", locale],
    queryFn: () => api.researchCatalog(),
    staleTime: 60_000,
  });
  const studies = catalog.data?.studies ?? [];
  const [selected, setSelected] = useState("");
  const [showRows, setShowRows] = useState(false);
  const [busy, setBusy] = useState("");
  const study = studies.find((item) => item.id === selected) ?? studies[0];
  const studyId = study?.id;
  const replay = useQuery({
    queryKey: ["benchmark-research-replay", studyId],
    queryFn: () => api.researchReplay(studyId ?? ""),
    enabled: Boolean(studyId && showRows && study?.verified),
  });

  const choose = (id: string) => {
    setSelected(id);
    setShowRows(false);
  };

  const download = async (report: ResearchReport) => {
    if (!study) return;
    setBusy(report.id);
    try {
      await downloadVerifiedReport(study.id, report);
      toast.success(copy.verifiedDownload);
    } catch (error) {
      toast.error(error instanceof ReportDigestError ? copy.mismatch : error instanceof Error ? error.message : copy.mismatch);
    } finally {
      setBusy("");
    }
  };

  return (
    <Card className="rounded-xl border-hairline bg-card p-4 sm:p-5">
      <div className="text-sm font-semibold tracking-tight text-fg">{copy.title}</div>
      <p className="mt-1 text-xs text-fg-muted">
        {copy.hint}{catalog.data ? ` · ${catalog.data.release_tag}` : ""}
      </p>
      {demo && <p className="mt-2 text-xs text-fg-secondary">{copy.demoNote}</p>}
      {catalog.isLoading && <p className="mt-3 text-xs text-fg-muted">{copy.loading}</p>}
      {catalog.error instanceof Error && <p className="mt-3 text-xs text-delta-danger">{catalog.error.message}</p>}
      {studies.length > 0 && study && (
        <>
          <div className="mt-3 flex flex-wrap gap-2">
            {studies.map((item) => (
              <button key={item.id} type="button" aria-pressed={item.id === study.id} onClick={() => choose(item.id)} className={cn("cursor-pointer rounded-lg border px-2.5 py-1 text-left text-xs", item.id === study.id ? "border-accent/60 bg-accent/[0.04]" : "border-hairline hover:bg-sidebar/40")}>
                {text(item.title, item.title_zh)}
              </button>
            ))}
          </div>
          <StudyBody study={study} copy={copy} text={text} showRows={showRows} demo={demo} busy={busy} onToggle={() => setShowRows((open) => !open)} onDownload={(report) => void download(report)} />
          <Dialog open={showRows} onOpenChange={setShowRows}>
            <DialogContent className="max-h-[94dvh] max-w-[min(1200px,calc(100vw-1.5rem))] overflow-y-auto">
              <DialogHeader>
                <DialogTitle>{text(study.title, study.title_zh)}</DialogTitle>
              </DialogHeader>
              {replay.data && <ReplayTable columns={replay.data.columns} rows={replay.data.rows} zh={zh} />}
              {replay.error instanceof Error && <p className="mt-2 text-xs text-delta-danger">{replay.error.message}</p>}
            </DialogContent>
          </Dialog>
        </>
      )}
    </Card>
  );
}

function StudyBody({
  study, copy, text, showRows, demo, busy, onToggle, onDownload,
}: {
  study: ResearchStudy;
  copy: ReturnType<typeof researchCopy>;
  text: (en: string, zhText: string) => string;
  showRows: boolean;
  demo: boolean;
  busy: string;
  onToggle: () => void;
  onDownload: (report: ResearchReport) => void;
}) {
  return (
    <div className="mt-4 space-y-3">
      <div className="flex flex-wrap gap-1.5">
        <Badge>{study.semantics === "candidate" ? copy.candidate : copy.frozen}</Badge>
        <Badge>{study.gold ? copy.gold : copy.notGold}</Badge>
        <Badge>{copy[comparisonKey[study.comparison]]}</Badge>
        <Badge>{copy.notRunnable}</Badge>
      </div>
      <p className="text-xs leading-relaxed text-fg-secondary"><span className="font-medium text-fg">{copy.method}. </span>{text(study.method, study.method_zh)}</p>
      <p className="text-xs leading-relaxed text-fg-secondary"><span className="font-medium text-fg">{copy.scope}. </span>{text(study.scope, study.scope_zh)}</p>
      {!study.verified && <p className="text-xs text-delta-danger">{copy.mismatch}</p>}
      {study.metrics.length > 0 && (
        <div className="grid gap-2 sm:grid-cols-2">
          {study.metrics.map((metric) => (
            <div key={metric.label} className="rounded-lg border border-hairline px-3 py-2">
              <div className="text-[11px] text-fg-muted">{text(metric.label, metric.label_zh)}{metric.comparable ? ` · ${copy.comparable}` : ""}</div>
              <div className="font-mono text-xs text-fg">{metric.value}</div>
            </div>
          ))}
        </div>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="button" size="sm" variant="secondary" disabled={!study.verified} onClick={onToggle}>{showRows ? copy.hideReplay : copy.showReplay}</Button>
        {study.reports.map((report) => (
          <Button key={report.id} type="button" size="sm" variant="secondary" disabled={demo || !study.verified || busy === report.id} onClick={() => onDownload(report)}>
            {copy.download}: {text(report.label, report.label_zh)}
          </Button>
        ))}
        <Button type="button" size="sm" variant="ghost" onClick={() => void navigator.clipboard.writeText(study.cli.join("\n")).then(() => toast.success(copy.copied))}>{copy.cli}</Button>
      </div>
      <p className="text-[11px] text-fg-muted">{copy.localCli}</p>
      <div className="flex flex-wrap gap-2 text-[11px]">
        <code className="rounded bg-sidebar px-1.5 py-0.5">{study.dataset_path}</code>
        {study.sources.map((source) => (
          <a key={source.href} href={source.href} target="_blank" rel="noreferrer" className="text-accent underline-offset-2 hover:underline">{text(source.label, source.label_zh)}</a>
        ))}
        {study.reports.map((report) => (
          <a key={report.release_url} href={report.release_url} target="_blank" rel="noreferrer" className="text-accent underline-offset-2 hover:underline">{report.asset}</a>
        ))}
      </div>
    </div>
  );
}

function ReplayTable({ columns, rows, zh }: { columns: ResearchReplayColumns; rows: Array<Record<string, string>>; zh: boolean }) {
  return (
    <div className="mt-3 max-h-[70vh] overflow-auto rounded-lg border border-hairline">
      <table className="w-full text-left text-[11px]">
        <thead className="sticky top-0 bg-sidebar text-fg-muted">
          <tr>{columns.map((column) => <th key={column.key} className="px-2 py-1.5 font-medium">{zh ? column.label_zh : column.label}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={`${row.query ?? row.doc_id ?? index}-${index}`} className="border-t border-hairline">
              {columns.map((column) => <td key={column.key} className="max-w-[280px] px-2 py-1.5 align-top text-fg-secondary">{row[column.key]}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

type ResearchReplayColumns = Array<{ key: string; label: string; label_zh: string }>;
