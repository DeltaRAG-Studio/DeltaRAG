import type { ModelProfileView } from "@/api/types";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { Badge, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";

interface KnowledgeBaseModelFieldsProps {
  profiles: ModelProfileView[];
  embeddingProfileId: string;
  rerankProfileId: string;
  embeddingDim: number | null;
  requiresVision: boolean;
  lockEmbedding?: boolean;
  globalEmbedSupportsVision?: boolean;
  globalRerankVisionOk?: boolean;
  onEmbeddingChange: (id: string) => void;
  onRerankChange: (id: string) => void;
  onDimChange: (dim: number | null) => void;
  onVisionChange: (value: boolean, userInitiated?: boolean) => void;
}

export function KnowledgeBaseModelFields({
  profiles,
  embeddingProfileId,
  rerankProfileId,
  embeddingDim,
  requiresVision,
  lockEmbedding = false,
  globalEmbedSupportsVision = false,
  globalRerankVisionOk = true,
  onEmbeddingChange,
  onRerankChange,
  onDimChange,
  onVisionChange,
}: KnowledgeBaseModelFieldsProps) {
  const { t } = useI18n();
  const embedProfiles = profiles.filter((p) => p.role === "embedding");
  const rerankProfiles = profiles.filter((p) => p.role === "reranker");
  const selectedEmbed = embedProfiles.find((p) => p.id === embeddingProfileId);
  const selectedRerank = rerankProfiles.find((p) => p.id === rerankProfileId);

  const embedOptions = [
    {
      value: "",
      label: t("kb.modelFollowGlobal"),
      description: t("kb.modelFollowGlobalHint"),
    },
    ...embedProfiles.map((p) => ({
      value: p.id,
      label: p.label || p.model,
      description: `${p.model} · ${p.dimensions}d${p.supports_vision ? " · vision" : ""}`,
      disabled: requiresVision && !p.supports_vision,
    })),
  ];

  const rerankOptions = [
    { value: "", label: t("kb.modelFollowGlobal"), description: t("kb.modelRerankFollowHint") },
    ...rerankProfiles.map((p) => ({
      value: p.id,
      label: p.label || p.model,
      description: `${p.model}${p.supports_vision ? " · vision" : ""}`,
      disabled: requiresVision && !p.supports_vision,
    })),
  ];

  return (
    <div className="space-y-3 rounded-xl border border-hairline bg-sidebar/25 p-3.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-fg">{t("kb.modelsTitle")}</span>
        {lockEmbedding && (
          <Badge className="border-delta-inserted/30 bg-delta-inserted/10 text-[10px] text-delta-inserted">
            {t("kb.modelsLocked")}
          </Badge>
        )}
      </div>

      <label className="flex cursor-pointer select-none items-center gap-2 text-xs text-fg-secondary">
        <input
          type="checkbox"
          checked={requiresVision}
          onChange={(e) => onVisionChange(e.target.checked, true)}
          className="h-3.5 w-3.5 rounded accent-fg"
        />
        {t("kb.multimodal")}
        <span className="text-[10.5px] text-fg-muted">{t("kb.multimodalHint")}</span>
      </label>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <label className="text-[11px] font-medium text-fg-secondary">{t("kb.embedModel")}</label>
          <OptionSelect
            ariaLabel={t("kb.embedModel")}
            value={embeddingProfileId}
            disabled={lockEmbedding}
            onValueChange={(next) => {
              onEmbeddingChange(next);
              const profile = embedProfiles.find((p) => p.id === next);
              onDimChange(profile?.dimensions ?? null);
              const nextSupportsVision = next
                ? Boolean(profile?.supports_vision)
                : globalEmbedSupportsVision;
              const rerankVisionOk = rerankProfileId
                ? Boolean(rerankProfiles.find((p) => p.id === rerankProfileId)?.supports_vision)
                : globalRerankVisionOk;
              onVisionChange(nextSupportsVision && rerankVisionOk, false);
            }}
            options={embedOptions}
          />
          {selectedEmbed && (
            <p className="text-[10.5px] text-fg-muted">
              {selectedEmbed.model} · {selectedEmbed.dimensions}d
              {selectedEmbed.supports_vision ? ` · ${t("kb.visionCapable")}` : ""}
            </p>
          )}
        </div>

        <div className="space-y-1.5">
          <label className="text-[11px] font-medium text-fg-secondary">{t("kb.rerankModel")}</label>
          <OptionSelect
            ariaLabel={t("kb.rerankModel")}
            value={rerankProfileId}
            onValueChange={onRerankChange}
            options={rerankOptions}
          />
          {selectedRerank && (
            <p className="text-[10.5px] text-fg-muted">{selectedRerank.model}</p>
          )}
        </div>

        <div className="space-y-1.5">
          <label className="text-[11px] font-medium text-fg-secondary">{t("kb.vectorDim")}</label>
          <Input
            type="number"
            min={16}
            max={4096}
            disabled={lockEmbedding || !embeddingProfileId}
            value={embeddingDim ?? ""}
            placeholder={selectedEmbed ? String(selectedEmbed.dimensions) : "1024"}
            onChange={(e) => {
              const n = Number.parseInt(e.target.value, 10);
              onDimChange(Number.isNaN(n) ? null : n);
            }}
          />
          <p className="text-[10.5px] text-fg-muted">
            {embeddingProfileId ? t("kb.vectorDimHint") : t("kb.vectorDimFollowHint")}
          </p>
        </div>
      </div>

      {lockEmbedding && (
        <p className="rounded-md border border-delta-inserted/30 bg-delta-inserted/8 px-2.5 py-2 text-[11px] text-fg-secondary">
          {t("kb.modelsLockedHint")}
        </p>
      )}
    </div>
  );
}
