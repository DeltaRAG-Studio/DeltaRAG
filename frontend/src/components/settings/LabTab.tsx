import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { LabSettingsView } from "@/api/types";
import { Badge } from "@/components/ui/primitives";
import { SettingsSkeleton } from "@/components/ui/Skeleton";
import { Switch } from "@/components/ui/Switch";
import { useI18n, type MessageKey } from "@/i18n";
import { DEFAULT_LOGIN_PRISM_STAGE, useAuthStore } from "@/stores/authStore";

const DEFAULT_LAB: LabSettingsView = {
  historical_evidence_warnings: false,
  clause_evidence_selection: false,
  snapshot_citation_binding: false,
  exact_identifier_retrieval: false,
  structural_recall_rescue: false,
  adaptive_reranking: false,
  adaptive_tree_weight: false,
  exact_query_bypass: false,
  reuse_leaf_vectors: false,
  intent_routing_default: false,
  adaptive_outline_rerank: false,
  cost_aware_ingest: false,
  term_dependencies: false,
  auto_index_maintenance: false,
  search_model_cache: true,
  routed_retrieval_default: false,
  historical_tree_boost_default: true,
  async_ingest_pipeline: false,
  tree_diff_change_routing: true,
  rrf_visual_slot_reservation_no_rerank: true,
  login_prism_stage: DEFAULT_LOGIN_PRISM_STAGE,
};

const GRADUATED_ON = new Set<keyof LabSettingsView>([
  "search_model_cache",
  "historical_tree_boost_default",
  "tree_diff_change_routing",
  "rrf_visual_slot_reservation_no_rerank",
]);

const PLATFORM_EXPERIMENTS: Array<{
  key: keyof LabSettingsView;
  titleKey: MessageKey;
  descKey: MessageKey;
  hintKey?: MessageKey;
}> = [
  { key: "historical_evidence_warnings", titleKey: "lab.historical_evidence_warnings", descKey: "lab.historical_evidence_warningsDesc" },
  { key: "clause_evidence_selection", titleKey: "lab.clause_evidence_selection", descKey: "lab.clause_evidence_selectionDesc" },
  { key: "snapshot_citation_binding", titleKey: "lab.snapshot_citation_binding", descKey: "lab.snapshot_citation_bindingDesc" },
  { key: "exact_identifier_retrieval", titleKey: "lab.exact_identifier_retrieval", descKey: "lab.exact_identifier_retrievalDesc" },
  { key: "structural_recall_rescue", titleKey: "lab.structural_recall_rescue", descKey: "lab.structural_recall_rescueDesc" },
  { key: "adaptive_reranking", titleKey: "lab.adaptive_reranking", descKey: "lab.adaptive_rerankingDesc" },
  { key: "adaptive_tree_weight", titleKey: "lab.adaptive_tree_weight", descKey: "lab.adaptive_tree_weightDesc" },
  { key: "exact_query_bypass", titleKey: "lab.exact_query_bypass", descKey: "lab.exact_query_bypassDesc" },
  { key: "reuse_leaf_vectors", titleKey: "lab.reuse_leaf_vectors", descKey: "lab.reuse_leaf_vectorsDesc" },
  { key: "intent_routing_default", titleKey: "lab.intent_routing_default", descKey: "lab.intent_routing_defaultDesc" },
  { key: "adaptive_outline_rerank", titleKey: "lab.adaptive_outline_rerank", descKey: "lab.adaptive_outline_rerankDesc" },
  { key: "cost_aware_ingest", titleKey: "lab.cost_aware_ingest", descKey: "lab.cost_aware_ingestDesc" },
  { key: "term_dependencies", titleKey: "lab.term_dependencies", descKey: "lab.term_dependenciesDesc" },
  { key: "auto_index_maintenance", titleKey: "lab.auto_index_maintenance", descKey: "lab.auto_index_maintenanceDesc" },
  { key: "search_model_cache", titleKey: "lab.search_model_cache", descKey: "lab.search_model_cacheDesc" },
  {
    key: "routed_retrieval_default",
    titleKey: "lab.routedRetrievalTitle",
    descKey: "lab.routedRetrievalDesc",
    hintKey: "lab.routedRetrievalHint",
  },
  {
    key: "historical_tree_boost_default",
    titleKey: "lab.historicalTreeBoostTitle",
    descKey: "lab.historicalTreeBoostDesc",
    hintKey: "lab.historicalTreeBoostHint",
  },
  {
    key: "async_ingest_pipeline",
    titleKey: "lab.asyncIngestTitle",
    descKey: "lab.asyncIngestDesc",
    hintKey: "lab.asyncIngestHint",
  },
  {
    key: "tree_diff_change_routing",
    titleKey: "lab.treeDiffRoutingTitle",
    descKey: "lab.treeDiffRoutingDesc",
    hintKey: "lab.treeDiffRoutingHint",
  },
  {
    key: "rrf_visual_slot_reservation_no_rerank",
    titleKey: "lab.rrfVisualReserveTitle",
    descKey: "lab.rrfVisualReserveDesc",
    hintKey: "lab.rrfVisualReserveHint",
  },
];

export function LabTab({ adminToken, settingsQueryKey }: { adminToken?: string; settingsQueryKey: readonly unknown[] }) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const { currentUser, initialized, demoMode, setLoginPrismStage } = useAuthStore();

  const isPlatformAdmin = currentUser?.role === "admin" || (!initialized && Boolean(adminToken));
  const canEditPlatformLab = isPlatformAdmin && !demoMode;

  const settingsQuery = useQuery({
    queryKey: settingsQueryKey,
    queryFn: () => api.getSettings(adminToken),
    enabled: isPlatformAdmin,
    retry: false,
  });

  const { data: maintenance } = useQuery({
    queryKey: [...settingsQueryKey, "index-maintenance"],
    queryFn: () => api.indexMaintenance(adminToken),
    enabled: canEditPlatformLab && settingsQuery.isSuccess,
    refetchInterval: 60000,
    retry: false,
  });

  const labState: LabSettingsView = {
    ...DEFAULT_LAB,
    ...(settingsQuery.data?.lab ?? {}),
  };

  const updateLabMutation = useMutation({
    mutationFn: (patch: Partial<LabSettingsView>) => api.updateSettings({ lab: patch }, adminToken),
    onSuccess: (updated, patch) => {
      qc.setQueryData(settingsQueryKey, updated);
      if (typeof updated.lab?.login_prism_stage === "boolean") {
        setLoginPrismStage(updated.lab.login_prism_stage);
      }
      const enabled = Object.values(patch)[0];
      toast.success(enabled ? t("lab.enabledToast") : t("lab.disabledToast"));
    },
    onError: (err: Error) => {
      toast.error(err.message);
    },
  });

  if (settingsQuery.isLoading) {
    return <SettingsSkeleton sections={2} />;
  }

  return (
    <div className="flex flex-col gap-6 divide-y divide-hairline">
      <section className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold text-fg">{t("lab.title")}</h2>
          <Badge className="font-mono text-[10px]">{t("lab.badgeExperimental")}</Badge>
        </div>
        <p className="max-w-2xl text-xs leading-relaxed text-fg-muted">{t("lab.subtitle")}</p>
        <p className="max-w-2xl text-[11px] leading-relaxed text-fg-muted/85">{t("lab.notice")}</p>
      </section>

      <section className="space-y-4 pt-6">
        <div>
          <h3 className="text-sm font-semibold text-fg">{t("lab.engineSectionTitle")}</h3>
          <p className="mt-0.5 text-xs text-fg-muted">{t("lab.engineSectionSub")}</p>
          {settingsQuery.isError && <p role="alert" className="text-xs text-delta-danger">{settingsQuery.error.message}</p>}
          {!canEditPlatformLab && (
            <p className="mt-1 text-[11px] text-fg-muted/80">{t("lab.adminOnlyHint")}</p>
          )}
        </div>

        <div className="divide-y divide-hairline rounded-xl border border-hairline">
          {PLATFORM_EXPERIMENTS.map((item) => {
            const enabled = Boolean(labState[item.key]);
            return (
              <div
                key={item.key}
                className="flex flex-col gap-3 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between sm:gap-6"
              >
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs font-medium text-fg">{t(item.titleKey)}</span>
                    <Badge className="font-mono text-[10px] text-fg-muted">
                      {t("lab.scopePlatform")}
                    </Badge>
                    <Badge className="font-mono text-[10px]">
                      {t(enabled
                        ? (GRADUATED_ON.has(item.key) ? "lab.badgeDefaultOn" : "lab.badgeEnabled")
                        : (GRADUATED_ON.has(item.key) ? "lab.badgeOff" : "lab.badgeDefaultOff"))}
                    </Badge>
                  </div>
                  <p className="text-xs leading-relaxed text-fg-muted">{t(item.descKey)}</p>
                  {item.key === "auto_index_maintenance" && canEditPlatformLab && maintenance && (
                    <details className="text-xs text-fg-muted">
                      <summary className="cursor-pointer">
                        {maintenance.backend} · {maintenance.action}
                        {maintenance.index_bytes != null && ` · ${(maintenance.index_bytes / 1048576).toFixed(1)} MiB`}
                        {maintenance.churn_ratio != null && ` · ${(100 * maintenance.churn_ratio).toFixed(1)}%`}
                      </summary>
                      {maintenance.history?.map((entry) => (
                        <div key={entry.time}>{new Date(entry.time * 1000).toLocaleString()} · {entry.action}
                          {entry.elapsed_ms != null && ` · ${entry.elapsed_ms} ms`}</div>
                      ))}
                    </details>
                  )}
                  <p className="font-mono text-[11px] text-fg-muted/80">{item.hintKey ? t(item.hintKey) : item.key}</p>
                </div>
                <div className="flex shrink-0 items-center self-start sm:self-center">
                  <Switch
                    checked={enabled}
                    disabled={!canEditPlatformLab || !settingsQuery.isSuccess || updateLabMutation.isPending || (item.key === "auto_index_maintenance" && !enabled && maintenance?.action === "unsupported")}
                    onChange={(event) =>
                      updateLabMutation.mutate({ [item.key]: event.target.checked })
                    }
                    aria-label={t(item.titleKey)}
                  />
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <section className="space-y-4 pt-6">
        <div>
          <h3 className="text-sm font-semibold text-fg">{t("lab.interfaceSectionTitle")}</h3>
          <p className="mt-0.5 text-xs text-fg-muted">{t("lab.interfaceSectionSub")}</p>
        </div>

        <div className="divide-y divide-hairline rounded-xl border border-hairline">
          <div className="flex flex-col gap-3 px-4 py-3.5 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
            <div className="min-w-0 space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-medium text-fg">{t("lab.loginPrismTitle")}</span>
                <Badge className="font-mono text-[10px] text-fg-muted">
                  {t("lab.scopePlatform")}
                </Badge>
                <Badge className="font-mono text-[10px]">
                  {labState.login_prism_stage ? t("lab.badgeDefaultOn") : t("lab.badgeOff")}
                </Badge>
              </div>
              <p className="text-xs leading-relaxed text-fg-muted">{t("lab.loginPrismDesc")}</p>
              <p className="font-mono text-[11px] text-fg-muted/80">{t("lab.loginPrismHint")}</p>
            </div>
            <div className="flex shrink-0 items-center self-start sm:self-center">
              <Switch
                checked={Boolean(labState.login_prism_stage)}
                disabled={!canEditPlatformLab || !settingsQuery.isSuccess || updateLabMutation.isPending}
                onChange={(event) =>
                  updateLabMutation.mutate({ login_prism_stage: event.target.checked })
                }
                aria-label={t("lab.loginPrismTitle")}
              />
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
