import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Database,
  Download,
  FileDiff,
  HardDrive,
  Loader2,
  MessageSquare,
  RefreshCw,
  Search,
  Sparkles,
  Zap,
} from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { SampleDatasetInfo } from "@/api/types";
import {
  Badge,
  Button,
  Card,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, formatBytes, formatDateTime, formatMs, formatPercent } from "@/lib/utils";
import { useWorkspaceStore } from "@/stores/workspaceStore";

export function OverviewPage() {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { locale, t } = useI18n();
  const { activeCollection, openUploadModal } = useWorkspaceStore();

  const [datasetsOpen, setDatasetsOpen] = useState(false);
  const [importingId, setImportingId] = useState<string | null>(null);

  const { data: collections = [] } = useQuery({
    queryKey: ["collections"],
    queryFn: api.listCollections,
  });

  const { data: commits = [], isLoading: commitsLoading } = useQuery({
    queryKey: ["commits", activeCollection],
    queryFn: () => api.listCommits(activeCollection, 15),
  });

  const { data: health } = useQuery({
    queryKey: ["system-health"],
    queryFn: () => api.getHealth(false),
  });

  const { data: datasets = [] } = useQuery({
    queryKey: ["sample-datasets"],
    queryFn: api.listSampleDatasets,
  });

  const handleImportDataset = async (datasetId: string, displayName: string) => {
    setImportingId(datasetId);
    try {
      const receipts = await api.seedDemo(activeCollection, datasetId);
      qc.invalidateQueries({ queryKey: ["collections"] });
      qc.invalidateQueries({ queryKey: ["commits", activeCollection] });
      qc.invalidateQueries({ queryKey: ["documents", activeCollection] });
      qc.invalidateQueries({ queryKey: ["system-health"] });
      toast.success(t("datasets.imported", { name: displayName, count: receipts.length }));
      setDatasetsOpen(false);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err));
    } finally {
      setImportingId(null);
    }
  };

  const compactMutation = useMutation({
    mutationFn: () => api.compactCollection(activeCollection),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ["collections"] });
      toast.success(t("overview.compacted", { ms: formatMs(res.elapsed_ms) }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const col = collections.find((c) => c.name === activeCollection);
  const churnRatio =
    col && col.active_chunks > 0 ? col.churn_deletes / col.active_chunks : 0;

  const avgReuseRatio = (() => {
    const incremental = commits.filter((c) => c.version > 1);
    if (incremental.length === 0) return null;
    const sum = incremental.reduce(
      (acc, c) => acc + (c.diff_summary?.reuse_ratio ?? 0),
      0,
    );
    return sum / incremental.length;
  })();

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-6">
      {/* Cinematic Prism Cover Hero Banner */}
      <section className="relative overflow-hidden rounded-2xl border border-hairline bg-black text-white shadow-[0_8px_30px_rgba(0,0,0,0.16)] dark:shadow-[0_10px_36px_rgba(0,0,0,0.5)]">
        <div className="grid grid-cols-1 items-center gap-4 md:grid-cols-[1.15fr_1fr]">
          <div className="relative z-10 space-y-3 p-6 sm:p-7">
            <div className="inline-flex items-center gap-1.5 rounded-full border border-white/15 bg-white/8 px-2.5 py-0.5 text-[11px] font-medium text-neutral-200">
              <Sparkles className="h-3 w-3 text-emerald-400" />
              <span>{t("overview.heroBadge")}</span>
            </div>
            <h1 className="text-xl sm:text-2xl font-semibold tracking-tight text-white">
              {t("overview.heroTitle")}
            </h1>
            <p className="max-w-lg text-xs sm:text-[13px] leading-relaxed text-neutral-300">
              {t("overview.subtitle", { collection: activeCollection })}
            </p>
            <div className="flex flex-wrap items-center gap-2 pt-1.5">
              <button
                type="button"
                onClick={() => navigate("/chat")}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-white px-3.5 text-xs font-medium text-neutral-950 hover:bg-neutral-200 transition-colors cursor-pointer"
              >
                <MessageSquare className="h-3.5 w-3.5" />
                {t("nav.chat")}
              </button>
              <button
                type="button"
                onClick={() => navigate("/playground")}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/20 bg-white/8 px-3 text-xs font-medium text-white hover:bg-white/15 transition-colors cursor-pointer"
              >
                <Search className="h-3.5 w-3.5" />
                {t("overview.goSearch")}
              </button>
              <button
                type="button"
                onClick={() => setDatasetsOpen(true)}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-white/15 bg-transparent px-3 text-xs font-medium text-neutral-200 hover:bg-white/10 hover:text-white transition-colors cursor-pointer"
              >
                <Download className="h-3.5 w-3.5" />
                {t("datasets.title")}
              </button>
            </div>
          </div>

          <div className="relative flex items-center justify-center bg-black px-4 pb-5 md:py-3 md:pr-6">
            <img
              src="/deltarag-cover.png"
              alt="DeltaRAG Prism Spectrum"
              className="max-h-[190px] w-auto object-contain select-none"
            />
          </div>
        </div>
      </section>

      {/* 4 KPI Cards */}
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Card className="p-4">
          <div className="flex items-center justify-between text-xs text-fg-muted">
            <span>{t("overview.kpiChunks")}</span>
            <Database className="h-3.5 w-3.5" />
          </div>
          <div className="mt-2 flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-2xl font-semibold text-fg">{col?.active_chunks ?? 0}</span>
          </div>
          <div className="mt-1.5 text-[11px] text-fg-muted">
            {t("overview.kpiChunksSub", {
              active: col?.active_chunks ?? 0,
              staged: col?.staged_chunks ?? 0,
              history: col?.history_chunks ?? 0,
            })}
          </div>
          <div className="mt-1 text-[11px] text-fg-muted">
            {t("overview.kpiDim", { dim: col?.embedding_dim ?? 1024 })}
          </div>
        </Card>

        <Card className="p-4">
          <div className="flex items-center justify-between text-xs text-fg-muted">
            <span>{t("overview.kpiReuse")}</span>
            <Zap className="h-3.5 w-3.5 text-delta-reused" />
          </div>
          <div className="mt-2 flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-2xl font-semibold text-delta-reused">
              {avgReuseRatio !== null ? formatPercent(avgReuseRatio) : "—"}
            </span>
            <span className="text-xs text-fg-muted">{t("overview.kpiReuseSub")}</span>
          </div>
          <div className="mt-2 text-[11px] text-fg-muted">{t("overview.kpiZeroLlm")}</div>
        </Card>

        <Card className="p-4">
          <div className="flex items-center justify-between text-xs text-fg-muted">
            <span>{t("overview.kpiAssets")}</span>
            <HardDrive className="h-3.5 w-3.5" />
          </div>
          <div className="mt-2 flex items-baseline gap-2 font-mono tabular-nums">
            <span className="text-2xl font-semibold text-fg">
              {health?.cas_blob_count ?? 0}
            </span>
            <span className="text-xs text-fg-muted">
              {t("overview.kpiAssetsUnit")} · {formatBytes(health?.cas_total_bytes ?? 0)}
            </span>
          </div>
          <div className="mt-2 text-[11px] text-fg-muted">{t("overview.kpiAssetsSub")}</div>
        </Card>

        <Card className="p-4">
          <div className="flex items-center justify-between text-xs text-fg-muted">
            <span>{t("overview.kpiIndexHealth")}</span>
            <button
              type="button"
              onClick={() => compactMutation.mutate()}
              disabled={compactMutation.isPending}
              className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium text-fg-secondary hover:bg-muted cursor-pointer"
            >
              <RefreshCw
                className={cn("h-3 w-3", compactMutation.isPending && "animate-spin")}
              />
              {t("overview.compact")}
            </button>
          </div>
          <div className="mt-2 flex items-baseline gap-2 font-mono tabular-nums">
            <span
              className={cn(
                "text-2xl font-semibold",
                churnRatio > 0.25 ? "text-delta-inserted" : "text-fg",
              )}
            >
              {formatPercent(Math.min(churnRatio, 1))}
            </span>
            <span className="text-xs text-fg-muted">
              {t("overview.deletes", { count: col?.churn_deletes ?? 0 })}
            </span>
          </div>
          <div className="mt-2 text-[11px] text-fg-muted">
            {t("overview.storageBackend", { backend: health?.storage_backend ?? "sqlite" })}
          </div>
        </Card>
      </div>

      {/* Empty State OR Recent Updates */}
      {!commitsLoading && commits.length === 0 ? (
        <Card className="p-6 space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-fg">{t("overview.emptyTitle")}</h2>
              <p className="mt-1 text-xs text-fg-muted">{t("overview.emptyDesc")}</p>
            </div>
            <div className="flex items-center gap-2">
              <Button variant="secondary" size="sm" onClick={() => openUploadModal()}>
                {t("overview.uploadOwn")}
              </Button>
              <Button
                variant="primary"
                size="sm"
                disabled={importingId !== null}
                onClick={() => handleImportDataset("all", t("datasets.importAll"))}
              >
                {importingId === "all" ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Download className="h-3.5 w-3.5" />
                )}
                {t("datasets.importAll")}
              </Button>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {datasets.map((ds) => (
              <DatasetCard
                key={ds.id}
                dataset={ds}
                locale={locale}
                importing={importingId === ds.id}
                disabled={importingId !== null}
                onImport={() =>
                  handleImportDataset(ds.id, locale === "zh" ? ds.title_zh : ds.title_en)
                }
              />
            ))}
          </div>
        </Card>
      ) : (
        <Card className="overflow-hidden">
          <div className="flex items-center justify-between border-b border-hairline px-4 py-3">
            <div className="flex items-center gap-2">
              <FileDiff className="h-4 w-4 text-fg-muted" />
              <h2 className="text-[13px] font-semibold text-fg">
                {t("overview.recentCommits")}
              </h2>
            </div>
            <Button variant="ghost" size="sm" onClick={() => navigate("/documents")}>
              {t("overview.allDocs")} <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </div>

          <div className="divide-y divide-hairline">
            {commits.map((item) => {
              const s = item.diff_summary;
              const tot = Math.max(
                1,
                (s.reused || 0) + (s.shifted || 0) + (s.inserted || 0) + (s.expired || 0),
              );
              return (
                <div
                  key={item.version_id}
                  onClick={() => navigate(`/diff/${item.lineage_id}`)}
                  className="flex flex-wrap items-center justify-between gap-4 px-4 py-3 hover:bg-elevated/60 transition-colors cursor-pointer"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-[13px] font-medium text-fg">
                        {item.title}
                      </span>
                      <Badge className="font-mono text-[10px]">v{item.version}</Badge>
                      <Badge className="font-mono text-[10px] uppercase">
                        {item.source_format}
                      </Badge>
                    </div>
                    <div className="mt-0.5 flex items-center gap-2 font-mono text-[11px] text-fg-muted">
                      <span className="truncate">{item.external_id}</span>
                      <span>·</span>
                      <span>{formatDateTime(item.committed_at)}</span>
                    </div>
                  </div>

                  <div className="flex items-center gap-4">
                    <div className="hidden sm:flex flex-col items-end gap-1">
                      <div className="flex h-1.5 w-28 overflow-hidden rounded-full bg-muted">
                        <div
                          style={{ width: `${((s.reused || 0) / tot) * 100}%` }}
                          className="bg-delta-reused"
                        />
                        <div
                          style={{ width: `${((s.shifted || 0) / tot) * 100}%` }}
                          className="bg-delta-shifted"
                        />
                        <div
                          style={{ width: `${((s.inserted || 0) / tot) * 100}%` }}
                          className="bg-delta-inserted"
                        />
                        <div
                          style={{ width: `${((s.expired || 0) / tot) * 100}%` }}
                          className="bg-delta-expired"
                        />
                      </div>
                      <div className="font-mono text-[10px] text-fg-muted tabular-nums">
                        {s.reused}R · {s.shifted}S · {s.inserted}E · {s.expired}A
                      </div>
                    </div>

                    <div className="w-20 text-right font-mono tabular-nums">
                      <div className="text-xs font-medium text-delta-reused">
                        {formatPercent(s.reuse_ratio || 0)}
                      </div>
                      <div className="text-[10px] text-fg-muted">
                        {formatMs(s.timings?.total_ms || 0)}
                      </div>
                    </div>

                    <ArrowRight className="h-3.5 w-3.5 text-fg-muted" />
                  </div>
                </div>
              );
            })}
          </div>
        </Card>
      )}

      {/* Sample Datasets Modal */}
      <Dialog open={datasetsOpen} onOpenChange={setDatasetsOpen}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>{t("datasets.title")}</DialogTitle>
            <DialogDescription>{t("datasets.subtitle")}</DialogDescription>
          </DialogHeader>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {datasets.map((ds) => (
              <DatasetCard
                key={ds.id}
                dataset={ds}
                locale={locale}
                importing={importingId === ds.id}
                disabled={importingId !== null}
                onImport={() =>
                  handleImportDataset(ds.id, locale === "zh" ? ds.title_zh : ds.title_en)
                }
              />
            ))}
          </div>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="ghost" onClick={() => setDatasetsOpen(false)}>
              {t("shell.cancel")}
            </Button>
            <Button
              variant="primary"
              disabled={importingId !== null}
              onClick={() => handleImportDataset("all", t("datasets.importAll"))}
            >
              {importingId === "all" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Download className="h-3.5 w-3.5" />
              )}
              {t("datasets.importAll")}
            </Button>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function DatasetCard({
  dataset,
  locale,
  importing,
  disabled,
  onImport,
}: {
  dataset: SampleDatasetInfo;
  locale: "zh" | "en";
  importing: boolean;
  disabled: boolean;
  onImport: () => void;
}) {
  const { t } = useI18n();
  return (
    <div className="flex flex-col justify-between gap-3 rounded-lg border border-hairline bg-canvas p-3.5">
      <div className="space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <span className="text-[13px] font-medium text-fg">
            {locale === "zh" ? dataset.title_zh : dataset.title_en}
          </span>
        </div>
        <p className="text-[11.5px] leading-relaxed text-fg-muted">
          {locale === "zh" ? dataset.desc_zh : dataset.desc_en}
        </p>
        <div className="flex flex-wrap items-center gap-1 pt-0.5">
          {dataset.tags.map((tag) => (
            <Badge key={tag} className="text-[10px]">
              {tag}
            </Badge>
          ))}
        </div>
      </div>

      <div className="flex items-center justify-between border-t border-hairline pt-2.5">
        <span className="text-[11px] text-fg-muted">
          {t("datasets.meta", { docs: dataset.docs_count, commits: dataset.commits_count })}
        </span>
        <Button variant="secondary" size="sm" disabled={disabled} onClick={onImport}>
          {importing ? (
            <Loader2 className="h-3 w-3 animate-spin" />
          ) : (
            <Download className="h-3 w-3" />
          )}
          {importing ? t("datasets.importing") : t("datasets.import")}
        </Button>
      </div>
    </div>
  );
}
