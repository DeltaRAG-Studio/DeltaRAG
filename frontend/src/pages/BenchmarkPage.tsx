import { useMutation, useQuery } from "@tanstack/react-query";
import { Building2, Check, FlaskConical, Info, Loader2, Play } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { BenchmarkCustomDataset, BenchmarkQuery, BenchmarkRun } from "@/api/types";
import { BenchmarkFilePicker, BenchmarkFusionPicker, BenchmarkRerankPicker, BenchmarkRunPicker } from "@/components/benchmark/BenchmarkInputs";
import { BenchmarkCorpusSources } from "@/components/benchmark/BenchmarkCorpusSources";
import { ResearchPanel } from "@/components/benchmark/ResearchPanel";
import { BenchmarkResults } from "@/components/benchmark/BenchmarkResults";
import { RagPipelineVisualizer } from "@/components/benchmark/RagPipelineVisualizer";
import { Badge, Button, Card, Dialog, DialogContent, DialogHeader, DialogTitle, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/primitives";
import { useBenchmarkStream } from "@/hooks/useBenchmarkStream";
import { isZhLocale, useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";

export function BenchmarkPage() {
  const tenantId = useAuthStore((state) => state.activeTenant?.tenant_id);
  const tenantName = useAuthStore((state) => state.activeTenant?.name);
  const userId = useAuthStore((state) => state.currentUser?.user_id);
  return (
    <BenchmarkSections
      key={JSON.stringify([tenantId, userId])}
      tenantId={tenantId}
      tenantName={tenantName}
      userId={userId}
    />
  );
}

function BenchmarkSections({ tenantId, tenantName, userId }: {
  tenantId?: string;
  tenantName?: string;
  userId?: string;
}) {
  const { t } = useI18n();
  const demoMode = useAuthStore((state) => state.demoMode);

  return (
    <Tabs defaultValue="research" className="mx-auto w-full max-w-[1440px] space-y-4 px-3.5 py-4 sm:px-6 sm:py-5">
      <header className="space-y-1 border-b border-hairline pb-4">
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-lg font-semibold tracking-tight text-fg sm:text-xl">{t("page.benchmark")}</h1>
          {tenantName && (
            <span className="inline-flex items-center gap-1 rounded-full border border-hairline bg-sidebar px-2 py-0.5 text-[11px] font-medium text-fg-secondary">
              <Building2 className="h-3 w-3 text-fg-muted" />
              {tenantName}
            </span>
          )}
        </div>
        <p className="text-xs leading-relaxed text-fg-muted">{t("benchmark.pageScope")}</p>
      </header>
      <TabsList aria-label={t("page.benchmark")}>
        <TabsTrigger value="research">{t("benchmark.researchTab")}</TabsTrigger>
        <TabsTrigger value="retrieval">{t("benchmark.retrievalTab")}</TabsTrigger>
      </TabsList>
      <TabsContent value="research">
        <ResearchPanel demo={demoMode} />
      </TabsContent>
      <WorkspaceBenchmark tenantId={tenantId} userId={userId} />
    </Tabs>
  );
}

function WorkspaceBenchmark({ tenantId, userId }: {
  tenantId?: string;
  userId?: string;
}) {
  const { t, locale } = useI18n();
  const demoMode = useAuthStore((state) => state.demoMode);
  const collection = useWorkspaceStore((state) => state.activeCollection);
  const [selected, setSelected] = useState("deltarag_core");
  const [mode, setMode] = useState<"sample" | "full">("full");
  const [rerank, setRerank] = useState(true);
  const [fusion, setFusion] = useState<"rrf" | "potas">("rrf");
  const [custom, setCustom] = useState<BenchmarkCustomDataset | null>(null);
  const [judgments, setJudgments] = useState<BenchmarkQuery[]>([]);
  const [fileName, setFileName] = useState("");
  const [runId, setRunId] = useState<string | null>(null);
  const [inspectedQueryIndex, setInspectedQueryIndex] = useState<number | null>(null);
  const [pipelineOpen, setPipelineOpen] = useState(false);

  const datasets = useQuery({
    queryKey: ["benchmark-datasets", tenantId, userId],
    queryFn: () => api.listBenchmarkDatasets(),
    staleTime: 60_000,
  });

  const dataset = datasets.data?.datasets.find((row) => row.id === selected);

  const recent = useQuery({
    queryKey: ["benchmark-recent", tenantId, userId],
    queryFn: () => api.listBenchmarkRuns(),
  });
  const activeRunId = runId || recent.data?.runs[0]?.run_id;
  const runQueryKey = ["benchmark-run", tenantId, userId, activeRunId] as const;

  const run = useQuery<BenchmarkRun>({
    queryKey: runQueryKey,
    queryFn: () => api.getBenchmarkRun(activeRunId as string),
    enabled: Boolean(activeRunId),
    refetchInterval: (query) => {
      const st = query.state.data?.status;
      return query.state.error || st === "completed" || st === "failed" ? false : 2500;
    },
  });

  const { connected: streamConnected } = useBenchmarkStream({
    runId: activeRunId,
    status: run.data?.status,
    queryKey: runQueryKey,
    onTerminal: () => {
      void recent.refetch();
    },
  });

  useEffect(() => {
    setInspectedQueryIndex(null);
  }, [activeRunId]);

  const start = useMutation({
    mutationFn: () =>
      api.startBenchmarkRun({
        dataset: selected,
        mode: selected.startsWith("beir_") ? mode : "full",
        top_k: 10,
        latency_mode: rerank ? "accurate" : "fast",
        fusion_mode: fusion,
        custom_dataset: selected === "custom" ? custom ?? undefined : undefined,
        collection: selected === "knowledge_base" ? collection : undefined,
        queries: selected === "knowledge_base" ? judgments : undefined,
      }),
    onSuccess: (created) => {
      setRunId(created.run_id);
      setInspectedQueryIndex(null);
      void recent.refetch();
      toast.success(t("benchmark.started"));
    },
    onError: (error: Error) => toast.error(error.message),
  });

  const result = run.data?.result;
  const status = run.data?.status;
  const isBusy = start.isPending || status === "queued" || status === "running";
  const usesKnowledgeBase = selected === "knowledge_base";
  const canRun = usesKnowledgeBase ? Boolean(collection && judgments.length)
    : selected === "custom" ? Boolean(custom) : Boolean(dataset?.available);

  useEffect(() => {
    if (status === "queued" || status === "running") setPipelineOpen(true);
  }, [status]);

  const handleInspectQuery = (index: number) => {
    setInspectedQueryIndex(index);
    setPipelineOpen(true);
  };

  return (
    <TabsContent value="retrieval" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-2xl text-xs leading-relaxed text-fg-muted">{t("benchmark.retrievalScope")}</p>
        <Button
          variant="primary"
          size="md"
          onClick={() => start.mutate()}
          disabled={isBusy || !canRun}
          className="rounded-lg px-4"
        >
          {isBusy ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Play className="h-3.5 w-3.5" />
          )}
          {t("benchmark.run")}
        </Button>
      </div>

      {demoMode && (
        <Card className="flex items-start gap-2.5 rounded-xl border-delta-reused/30 bg-delta-reused/[0.06] px-4 py-3 text-xs text-fg-secondary">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-delta-reused" />
          <span>{t("demo.benchmarkNotice")}</span>
        </Card>
      )}

      {(datasets.error || run.error) && (
        <Card className="rounded-xl border-delta-danger/30 bg-delta-danger/8 p-4 text-xs text-delta-danger">
          {(datasets.error || run.error)?.message}
        </Card>
      )}

      <BenchmarkRunPicker
        runs={recent.data?.runs ?? []}
        selected={activeRunId}
        onSelect={setRunId}
      />

      {/* Dataset Picker Card */}
      <Card className="rounded-xl border-hairline bg-card p-4 sm:p-5">
        <div className="flex items-center gap-2 text-sm font-semibold tracking-tight text-fg">
          <FlaskConical className="h-4 w-4 text-fg-muted" />
          <span>{t("benchmark.datasetTitle")}</span>
        </div>
        <p className="mt-1 text-xs text-fg-muted">{t("benchmark.datasetHint")}</p>

        <div className="mt-4 grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {!demoMode && (
          <button
            type="button"
            aria-pressed={usesKnowledgeBase}
            onClick={() => { setSelected("knowledge_base"); setMode("full"); setRunId(null); }}
            className={cn(
              "cursor-pointer rounded-xl border p-3.5 text-left transition-colors",
              usesKnowledgeBase ? "border-accent/60 bg-accent/[0.04] ring-1 ring-accent/20" : "border-hairline bg-card hover:bg-sidebar/40",
            )}
          >
            <span className="block text-[13px] font-semibold text-fg">{t("benchmark.knowledgeBase")}</span>
            <span className="mt-1.5 block text-[11.5px] leading-relaxed text-fg-muted">
              {t("benchmark.knowledgeBaseHint", { name: collection })}
            </span>
          </button>
          )}
          {(datasets.data?.datasets || []).map((row) => {
            const active = row.id === selected;
            const smoke = row.id === "deltarag_core";
            const label = smoke ? t("benchmark.smokeTitle") : isZhLocale(locale) ? row.label_zh : row.label;
            const description = smoke ? t("benchmark.smokeHint") : isZhLocale(locale) ? row.description_zh : row.description;
            return (
              <button
                key={row.id}
                type="button"
                disabled={!row.available}
                aria-pressed={active}
                onClick={() => {
                  setSelected(row.id);
                  setRunId(null);
                }}
                className={cn(
                  "group relative flex cursor-pointer flex-col rounded-xl border p-3.5 text-left transition-all",
                  active
                    ? "border-accent/60 bg-accent/[0.04] ring-1 ring-accent/20"
                    : "border-hairline bg-card hover:border-hairline-strong hover:bg-sidebar/40",
                  !row.available && "cursor-not-allowed opacity-55",
                )}
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span className="truncate text-[13px] font-semibold text-fg">{label}</span>
                    {active && (
                      <span className="inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-accent text-accent-fg">
                        <Check className="h-2.5 w-2.5 stroke-[3]" />
                      </span>
                    )}
                  </div>
                  <Badge className="shrink-0 font-mono text-[10px] tabular-nums">
                    {t("benchmark.docQueries", { docs: row.documents, queries: row.queries })}
                  </Badge>
                </div>

                <p className="mt-1.5 line-clamp-2 flex-1 text-[11.5px] leading-relaxed text-fg-muted">
                  {description}
                </p>

                <div className="mt-3 flex flex-wrap items-center gap-1.5">
                  <Badge className="font-mono text-[10px]">{row.source}</Badge>
                  {smoke ? (
                    <Badge className="text-[10px] text-fg-muted">{t("benchmark.smokeBadge")}</Badge>
                  ) : row.comparable ? (
                    <Badge className="border-delta-reused/30 bg-delta-reused/10 text-[10px] text-delta-reused">
                      {t("benchmark.comparableBadge")}
                    </Badge>
                  ) : (
                    <Badge className="text-[10px] text-fg-muted">
                      {t("benchmark.internalBadge")}
                    </Badge>
                  )}
                  {!row.available && (
                    <Badge className="border-delta-inserted/30 bg-delta-inserted/10 text-[10px] text-delta-inserted">
                      {row.demo_restricted ? t("demo.benchmarkLocked") : t("benchmark.unavailableBadge")}
                    </Badge>
                  )}
                </div>
              </button>
            );
          })}
        </div>

        {!demoMode && <BenchmarkCorpusSources datasets={datasets.data?.datasets ?? []} />}
        {!demoMode && (
        <BenchmarkFilePicker
          fileName={(selected === "custom" && custom) || (usesKnowledgeBase && judgments.length) ? fileName : ""}
          onLoad={(data, name) => {
            setFileName(name);
            if (!data) {
              setCustom(null);
              setJudgments([]);
              return;
            }
            if ("documents" in data) {
              setCustom(data);
              setJudgments([]);
              setSelected("custom");
            } else {
              setJudgments(data.queries);
              setCustom(null);
              setSelected("knowledge_base");
            }
            setMode("full");
            setRunId(null);
          }}
        />
        )}
        {usesKnowledgeBase && (
          <p className="mt-2 text-xs text-fg-muted">
            {t("benchmark.knowledgeBaseJudgments")}{" "}
            <code className="break-all">{'{"queries":[{"query":"…","qrels":{"guide.md":2}}]}'}</code>
          </p>
        )}

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-hairline pt-3.5">
          <div className="flex flex-wrap items-center gap-3">
            <BenchmarkRerankPicker enabled={rerank} onChange={setRerank} />
            <BenchmarkFusionPicker value={fusion} onChange={setFusion} />
          </div>
          {selected.startsWith("beir_") && (
            <div className="flex flex-wrap items-center gap-2.5">
              <div className="inline-flex items-center rounded-lg border border-hairline bg-sidebar p-0.5">
                {(["sample", "full"] as const).map((value) => (
                  <button
                    key={value}
                    type="button"
                    onClick={() => setMode(value)}
                    className={cn(
                      "cursor-pointer rounded-md px-3 py-1 text-xs font-medium transition-all",
                      mode === value
                        ? "bg-card text-fg shadow-2xs"
                        : "text-fg-muted hover:text-fg",
                    )}
                  >
                    {value === "sample" ? t("benchmark.modeSample") : t("benchmark.modeFull")}
                  </button>
                ))}
              </div>
              <span className="text-[11.5px] text-fg-muted">
                {mode === "sample" ? t("benchmark.modeSampleHint") : t("benchmark.modeFullHint")}
              </span>
            </div>
          )}
        </div>

        {dataset && dataset.id !== "deltarag_core" && dataset.baselines.length > 0 && (!selected.startsWith("beir_") || mode === "full") && (
          <div className="mt-3.5 flex gap-2.5 rounded-xl border border-hairline bg-sidebar/40 px-3.5 py-2.5 text-[11px] leading-relaxed text-fg-muted">
            <Info className="mt-0.5 h-3.5 w-3.5 shrink-0" />
            <div>
              {t("benchmark.baselineList", {
                systems: dataset.baselines.map((row) => row.system).join(" · "),
              })}
            </div>
          </div>
        )}
      </Card>

      {run.data && (status === "queued" || status === "running" || Boolean(result)) && (
        <div className="flex justify-end">
          <Button type="button" variant="secondary" size="sm" onClick={() => setPipelineOpen(true)}>
            {t("benchmark.pipelineTitle")}
          </Button>
        </div>
      )}
      <Dialog open={pipelineOpen && Boolean(run.data)} onOpenChange={setPipelineOpen}>
        <DialogContent className="max-h-[94dvh] max-w-[min(1440px,calc(100vw-1.5rem))] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{t("benchmark.pipelineTitle")}</DialogTitle>
          </DialogHeader>
          {run.data && (
            <RagPipelineVisualizer
              run={run.data}
              streamConnected={streamConnected}
              inspectedQueryIndex={inspectedQueryIndex}
              onSelectQueryIndex={setInspectedQueryIndex}
            />
          )}
        </DialogContent>
      </Dialog>

      {status === "failed" && (
        <Card className="rounded-xl border-delta-danger/30 bg-delta-danger/8 p-4 text-xs text-delta-danger">
          {run.data?.error}
        </Card>
      )}

      {result && (
        <BenchmarkResults
          result={result}
          selectedQueryIndex={inspectedQueryIndex}
          onInspectQuery={handleInspectQuery}
        />
      )}
    </TabsContent>
  );
}
