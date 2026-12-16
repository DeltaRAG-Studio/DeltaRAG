import { useMutation, useQuery } from "@tanstack/react-query";
import { Database, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { SystemHealth } from "@/api/types";
import { Switch } from "@/components/ui/Switch";
import { Badge, Button, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn, formatBytes, formatMs } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";
import { ClearKnowledgeBase } from "./ClearKnowledgeBase";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { ParserCapability } from "./ParserCapability";
import { type SettingsDraft } from "./types";

interface EngineTabProps {
  draft: SettingsDraft;
  adminToken?: string;
  canInspect: boolean;
  health?: SystemHealth;
  onUpdateDraft: (updater: (prev: SettingsDraft) => SettingsDraft) => void;
}

function mineruNeedsApiKey(url: string): boolean {
  const value = url.trim() || "https://mineru.net/api/v4";
  try {
    const parsed = new URL(value);
    const host = parsed.hostname.toLowerCase();
    const path = parsed.pathname.replace(/\/$/, "");
    return host === "mineru.net" || host.endsWith(".mineru.net") || path.endsWith("/api/v4");
  } catch {
    return true;
  }
}

function MinerUConnection({
  draft,
  onUpdateDraft,
}: {
  draft: SettingsDraft;
  onUpdateDraft: EngineTabProps["onUpdateDraft"];
}) {
  const { t } = useI18n();
  const baseUrl = draft.parser.mineru_base_url || "https://mineru.net/api/v4";
  const needsKey = mineruNeedsApiKey(baseUrl);
  const savedKey = Boolean(draft.parser.mineru_has_api_key) && !draft.parser.clear_mineru_api_key;
  return (
    <div className="space-y-3 sm:col-span-3">
      <div className="space-y-1.5">
        <label className="text-[11px] font-medium text-fg-secondary">
          {t("settings.mineruBaseUrl")}
        </label>
        <Input
          value={baseUrl}
          spellCheck={false}
          onChange={(e) =>
            onUpdateDraft((prev) => ({
              ...prev,
              parser: { ...prev.parser, mineru_base_url: e.target.value },
            }))
          }
        />
        <p className="text-[11px] text-fg-muted">
          {needsKey ? t("settings.mineruBaseUrlHint") : t("settings.mineruDockerHint")}
        </p>
      </div>
      {needsKey && (
        <div className="space-y-1.5">
          <label className="text-[11px] font-medium text-fg-secondary">
            {t("settings.mineruApiKey")}
          </label>
          <Input
            type="password"
            autoComplete="off"
            value={draft.parser.mineru_api_key ?? ""}
            placeholder={savedKey ? draft.parser.mineru_api_key_masked : undefined}
            onChange={(e) =>
              onUpdateDraft((prev) => ({
                ...prev,
                parser: { ...prev.parser, mineru_api_key: e.target.value, clear_mineru_api_key: false },
              }))
            }
          />
          <p className="text-[11px] text-fg-muted">{t("settings.mineruApiKeyHint")}</p>
          {savedKey && draft.parser.mineru_api_key_source === "ui" && (
            <button
              type="button"
              className="text-[11px] text-delta-danger hover:underline"
              onClick={() =>
                onUpdateDraft((prev) => ({
                  ...prev,
                  parser: { ...prev.parser, mineru_api_key: "", clear_mineru_api_key: true },
                }))
              }
            >
              {t("settings.clearKey")}
            </button>
          )}
          {draft.parser.clear_mineru_api_key && (
            <p className="text-[11px] text-fg-muted">{t("settings.willClear")}</p>
          )}
        </div>
      )}
    </div>
  );
}

export function EngineTab({ draft, health, onUpdateDraft, adminToken, canInspect }: EngineTabProps) {
  const { t } = useI18n();
  const activeCollection = useWorkspaceStore((s) => s.activeCollection);
  const canWrite = useAuthStore(
    (s) => (s.currentUser?.effective_role ?? s.currentUser?.role) !== "viewer",
  );

  const { data: infraItems = [], error: infraError } = useQuery({
    queryKey: ["system-infrastructure", adminToken],
    queryFn: () => api.getInfrastructure(adminToken),
    enabled: canInspect,
    retry: false,
  });

  const compactMutation = useMutation({
    mutationFn: () => api.compactCollection(activeCollection),
    onSuccess: (res) => toast.success(t("overview.compacted", { ms: formatMs(res.elapsed_ms) })),
    onError: (err: Error) => toast.error(err.message),
  });

  return (
    <div className="flex flex-col gap-6 divide-y divide-hairline">
      <section className="space-y-4">
        <div>
          <h2 className="text-sm font-semibold text-fg">{t("settings.parserTitle")}</h2>
          <p className="text-xs text-fg-muted">{t("settings.parserSub")}</p>
          {health && <ParserCapability health={health} />}
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="space-y-1.5">
            <label className="text-[11px] font-medium text-fg-secondary">
              {t("settings.parserBackend")}
            </label>
            <OptionSelect
              value={draft.parser.backend}
              onValueChange={(next) =>
                onUpdateDraft((prev) => ({
                  ...prev,
                  parser: {
                    ...prev.parser,
                    backend: next as "docling" | "mineru",
                  },
                }))
              }
              options={[
                { value: "docling", label: "Docling" },
                { value: "mineru", label: t("settings.mineruOption") },
              ]}
            />
          </div>

          <div className="space-y-1.5">
            <label className="text-[11px] font-medium text-fg-secondary">
              {t("settings.renderDpi")}
            </label>
            <OptionSelect
              value={String(draft.parser.render_dpi)}
              onValueChange={(next) =>
                onUpdateDraft((prev) => ({
                  ...prev,
                  parser: { ...prev.parser, render_dpi: Number(next) },
                }))
              }
              options={[120, 150, 200, 300].map((dpi) => ({
                value: String(dpi),
                label: `${dpi} DPI`,
              }))}
            />
          </div>

          {draft.parser.backend === "mineru" && (
            <MinerUConnection draft={draft} onUpdateDraft={onUpdateDraft} />
          )}

          <div className="space-y-1.5">
            <label className="text-[11px] font-medium text-fg-secondary">
              {t("settings.maxChunkChars")}
            </label>
            <Input
              type="number"
              min={300}
              max={4000}
              value={draft.parser.max_text_chunk_chars}
              onChange={(e) => {
                const n = Number.parseInt(e.target.value, 10);
                onUpdateDraft((prev) => ({
                  ...prev,
                  parser: { ...prev.parser, max_text_chunk_chars: Number.isNaN(n) ? 0 : n },
                }));
              }}
              onBlur={() => {
                const cur = draft.parser.max_text_chunk_chars;
                if (cur < 300 || cur > 4000) {
                  onUpdateDraft((prev) => ({
                    ...prev,
                    parser: {
                      ...prev.parser,
                      max_text_chunk_chars: Math.min(4000, Math.max(300, cur || 1400)),
                    },
                  }));
                }
              }}
            />
          </div>
        </div>

        <label className="flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
          <Switch
            checked={draft.parser.enable_page_skip}
            onChange={(e) =>
              onUpdateDraft((prev) => ({
                ...prev,
                parser: { ...prev.parser, enable_page_skip: e.target.checked },
              }))
            }
          />
          {t("settings.pageSkip")}
        </label>
      </section>

      <section className="pt-6 space-y-4">
        <div>
          <h2 className="text-sm font-semibold text-fg">{t("settings.retrievalTitle")}</h2>
          <p className="text-xs text-fg-muted">{t("settings.retrievalSub")}</p>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="space-y-1.5">
            <label className="text-[11px] font-medium text-fg-secondary">
              {t("settings.fusionMode")}
            </label>
            <OptionSelect
              value={draft.engine.default_fusion_mode}
              onValueChange={(next) =>
                onUpdateDraft((prev) => ({
                  ...prev,
                  engine: {
                    ...prev.engine,
                    default_fusion_mode: next as "potas" | "rrf",
                  },
                }))
              }
              options={[
                { value: "potas", label: t("settings.fusionPotas") },
                { value: "rrf", label: t("settings.fusionRrf") },
              ]}
            />
          </div>

          <div className="flex items-end pb-1.5">
            <label className="flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
              <Switch
                checked={draft.engine.default_tree_boost}
                onChange={(e) =>
                  onUpdateDraft((prev) => ({
                    ...prev,
                    engine: { ...prev.engine, default_tree_boost: e.target.checked },
                  }))
                }
              />
              {t("settings.treeBoost")}
            </label>
          </div>

          <div className="flex items-end pb-1.5">
            <label className="flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
              <Switch
                checked={draft.engine.default_async_embed}
                onChange={(e) =>
                  onUpdateDraft((prev) => ({
                    ...prev,
                    engine: { ...prev.engine, default_async_embed: e.target.checked },
                  }))
                }
              />
              {t("settings.asyncEmbed")}
            </label>
          </div>
        </div>
      </section>

      <section className="flex flex-wrap items-center justify-between gap-4 pt-6">
        <div className="flex items-center gap-2.5 text-xs text-fg-secondary">
          <Database className="h-4 w-4 text-fg-muted" />
          <span>
            {t("settings.storageInfo", {
              backend: health?.storage_backend ?? "sqlite",
              count: health?.cas_blob_count ?? 0,
              size: formatBytes(health?.cas_total_bytes ?? 0),
            })}
          </span>
        </div>
        {canWrite && (
          <Button
            variant="secondary"
            size="sm"
            disabled={compactMutation.isPending}
            onClick={() => compactMutation.mutate()}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", compactMutation.isPending && "animate-spin")}
            />
            {t("settings.compactBtn", { collection: activeCollection })}
          </Button>
        )}
      </section>

      <section className="flex flex-wrap items-center justify-between gap-3 pt-6">
        <p className="text-xs text-fg-muted">
          {t("settings.clearKnowledgeBaseScope", { collection: activeCollection })}
        </p>
        <ClearKnowledgeBase collection={activeCollection} />
      </section>

      <section className="pt-6 space-y-3">
        <div>
          <h2 className="text-sm font-semibold text-fg">{t("infra.title")}</h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("infra.subtitle")}</p>
        </div>
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          {infraError && <p role="alert" className="text-xs text-delta-danger">{infraError.message}</p>}
          {canInspect && infraItems.map((item) => (
            <div
              key={item.id}
              className="rounded-xl border border-hairline bg-sidebar/25 p-3.5 space-y-1.5"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[13px] font-medium text-fg">{item.name}</span>
                <Badge
                  className={cn(
                    "text-[10px]",
                    item.active
                      ? "border-delta-reused/35 bg-delta-reused/12 text-delta-reused"
                      : "text-fg-muted",
                  )}
                >
                  {item.active ? t("infra.active") : t("infra.ready")}
                </Badge>
              </div>
              <div className="text-[11px] text-fg-muted">{item.mode}</div>
              <div className="truncate font-mono text-[10.5px] text-fg-secondary">
                {item.endpoint}
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
