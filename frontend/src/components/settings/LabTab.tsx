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
  routed_retrieval_default: false,
  historical_tree_boost_default: true,
  async_ingest_pipeline: false,
  tree_diff_change_routing: true,
  rrf_visual_slot_reservation_no_rerank: true,
  login_prism_stage: DEFAULT_LOGIN_PRISM_STAGE,
};

const GRADUATED_ON = new Set<keyof LabSettingsView>([
  "historical_tree_boost_default",
  "tree_diff_change_routing",
  "rrf_visual_slot_reservation_no_rerank",
]);

const PLATFORM_EXPERIMENTS: Array<{
  key: keyof LabSettingsView;
  titleKey: MessageKey;
  descKey: MessageKey;
  hintKey: MessageKey;
}> = [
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
                  <p className="font-mono text-[11px] text-fg-muted/80">{t(item.hintKey)}</p>
                </div>
                <div className="flex shrink-0 items-center self-start sm:self-center">
                  <Switch
                    checked={enabled}
                    disabled={!canEditPlatformLab || !settingsQuery.isSuccess || updateLabMutation.isPending}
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
