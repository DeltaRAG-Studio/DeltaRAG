import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { CollectionInfo } from "@/api/types";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
  Tabs,
  TabsContent,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { KnowledgeBaseAccessFields } from "./KnowledgeBaseAccessFields";
import { KnowledgeBaseModelFields } from "./KnowledgeBaseModelFields";

interface ManageProps {
  collection: CollectionInfo;
  tenantId?: string;
  canEdit: boolean;
  onClose: () => void;
  onSaved: (previousName: string, updated: CollectionInfo) => void;
}

type ManageTab = "general" | "access";

export function ManageKnowledgeBaseDialog({ collection, tenantId, canEdit, onClose, onSaved }: ManageProps) {
  const { t } = useI18n();
  const [saving, setSaving] = useState(false);
  const canManageAccess = Boolean(collection.can_manage_access);
  const tabs: { id: ManageTab; label: string }[] = [
    ...(canEdit ? [{ id: "general" as const, label: t("kb.general") }] : []),
    ...(canManageAccess ? [{ id: "access" as const, label: t("kb.access") }] : []),
  ];
  const [activeTab, setActiveTab] = useState<ManageTab>(tabs[0]?.id ?? "general");
  const [slideDir, setSlideDir] = useState<"left" | "right" | null>(null);
  const activeIndex = Math.max(0, tabs.findIndex((tab) => tab.id === activeTab));

  const switchTab = (next: ManageTab) => {
    if (next === activeTab) return;
    const nextIndex = tabs.findIndex((tab) => tab.id === next);
    setSlideDir(nextIndex > activeIndex ? "right" : "left");
    setActiveTab(next);
  };

  return (
    <Dialog open onOpenChange={(next) => { if (!next && !saving) onClose(); }}>
      <DialogContent className="max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{t("kb.manageTitle")}</DialogTitle>
          <DialogDescription className="break-words">{collection.name}</DialogDescription>
        </DialogHeader>
        <Tabs value={activeTab} onValueChange={(value) => switchTab(value as ManageTab)}>
          {tabs.length > 0 && (
            <div
              role="tablist"
              aria-label={t("kb.manageTitle")}
              className="relative inline-grid rounded-lg border border-hairline bg-sidebar p-0.5"
              style={{ gridTemplateColumns: `repeat(${tabs.length}, minmax(88px, 1fr))` }}
            >
              {/* Smooth sliding pill indicator */}
              <span
                aria-hidden="true"
                className="pointer-events-none absolute bottom-0.5 left-0.5 top-0.5 rounded-[6px] bg-card shadow-xs transition-transform duration-200 ease-[cubic-bezier(0.22,1,0.36,1)]"
                style={{
                  width: `calc((100% - 4px) / ${tabs.length})`,
                  transform: `translateX(${activeIndex * 100}%)`,
                }}
              />
              {tabs.map((tab) => {
                const selected = tab.id === activeTab;
                return (
                  <button
                    key={tab.id}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    onClick={() => switchTab(tab.id)}
                    className={cn(
                      "relative z-10 cursor-pointer whitespace-nowrap rounded-[6px] px-3 py-1.5 text-center text-xs font-medium transition-colors duration-200",
                      selected ? "text-fg" : "text-fg-muted hover:text-fg",
                    )}
                  >
                    {tab.label}
                  </button>
                );
              })}
            </div>
          )}

          {canEdit && (
            <TabsContent
              forceMount
              value="general"
              className={cn(
                "mt-3.5 data-[state=inactive]:hidden",
                activeTab === "general" && slideDir === "left" && "tab-slide-left",
                activeTab === "general" && slideDir === "right" && "tab-slide-right",
              )}
            >
              <GeneralFields collection={collection} saving={saving} setSaving={setSaving} onSaved={onSaved} />
            </TabsContent>
          )}
          {canManageAccess && (
            <TabsContent
              forceMount
              value="access"
              className={cn(
                "mt-3.5 data-[state=inactive]:hidden",
                activeTab === "access" && slideDir === "right" && "tab-slide-right",
                activeTab === "access" && slideDir === "left" && "tab-slide-left",
              )}
            >
              <KnowledgeBaseAccessFields collection={collection} tenantId={tenantId} saving={saving} setSaving={setSaving} />
            </TabsContent>
          )}
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}

function GeneralFields({ collection, saving, setSaving, onSaved }: {
  collection: CollectionInfo;
  saving: boolean;
  setSaving: (saving: boolean) => void;
  onSaved: ManageProps["onSaved"];
}) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const [name, setName] = useState(collection.name);
  const [description, setDescription] = useState(collection.description);
  const [embeddingProfileId, setEmbeddingProfileId] = useState(collection.embedding_profile_id ?? "");
  const [rerankProfileId, setRerankProfileId] = useState(collection.rerank_profile_id ?? "");
  const [embeddingDim, setEmbeddingDim] = useState<number | null>(collection.embedding_dim);
  const [requiresVision, setRequiresVision] = useState(Boolean(collection.requires_vision));
  const visionTouchedRef = useRef(false);

  const modelOptions = useQuery({
    queryKey: ["collection-model-options"],
    queryFn: api.getCollectionModelOptions,
    staleTime: 60_000,
  });

  const health = useQuery({
    queryKey: ["system-health"],
    queryFn: () => api.getHealth(false),
    staleTime: 60_000,
  });

  const globalEmbed = health.data?.providers.find((p) => p.role === "embedding");
  const globalRerank = health.data?.providers.find((p) => p.role === "reranker");
  const globalEmbedSupportsVision = Boolean(globalEmbed?.supports_vision);
  const globalRerankVisionOk =
    !globalRerank ||
    globalRerank.provider === "none" ||
    !globalRerank.configured ||
    globalRerank.supports_vision;

  // Auto-default multimodal checked when the KB's active embedding model supports vision
  useEffect(() => {
    if (visionTouchedRef.current || requiresVision) return;
    const profiles = modelOptions.data ?? [];
    const activeEmbedSupportsVision = embeddingProfileId
      ? Boolean(profiles.find((p) => p.role === "embedding" && p.id === embeddingProfileId)?.supports_vision)
      : globalEmbedSupportsVision;
    const activeRerankVisionOk = rerankProfileId
      ? Boolean(profiles.find((p) => p.role === "reranker" && p.id === rerankProfileId)?.supports_vision)
      : globalRerankVisionOk;
    if (activeEmbedSupportsVision && activeRerankVisionOk) {
      setRequiresVision(true);
    }
  }, [
    embeddingProfileId,
    rerankProfileId,
    requiresVision,
    modelOptions.data,
    globalEmbedSupportsVision,
    globalRerankVisionOk,
  ]);

  const mutation = useMutation({
    mutationFn: () => api.updateCollection(collection.name, {
      name: name.trim(),
      description: description.trim(),
      rerank_profile_id: rerankProfileId,
      requires_vision: requiresVision,
      ...(collection.has_vectors ? {} : { embedding_profile_id: embeddingProfileId, embedding_dim: embeddingDim }),
    }),
    onMutate: () => setSaving(true),
    onSettled: () => setSaving(false),
    onSuccess: (updated) => {
      onSaved(collection.name, updated);
      void qc.invalidateQueries({ queryKey: ["collections"] });
      toast.success(t("kb.saved"));
    },
  });

  return (
    <form className="space-y-3" onSubmit={(event) => {
      event.preventDefault();
      if (name.trim() && !saving && modelOptions.isSuccess) mutation.mutate();
    }}>
      <label className="block space-y-1 text-xs text-fg-secondary">
        <span>{t("kb.name")}</span>
        <Input value={name} onChange={(event) => setName(event.target.value)} maxLength={64} readOnly={collection.name === "default"} required />
      </label>
      <label className="block space-y-1 text-xs text-fg-secondary">
        <span>{t("kb.description")}</span>
        <Input value={description} onChange={(event) => setDescription(event.target.value)} placeholder={t("kb.descriptionPlaceholder")} />
      </label>
      {modelOptions.isSuccess && (
        <KnowledgeBaseModelFields
          profiles={modelOptions.data}
          embeddingProfileId={embeddingProfileId}
          rerankProfileId={rerankProfileId}
          embeddingDim={embeddingDim}
          requiresVision={requiresVision}
          lockEmbedding={Boolean(collection.has_vectors)}
          globalEmbedDim={globalEmbed?.dimensions ?? health.data?.embedding_dim ?? 1024}
          storageBackend={health.data?.storage_backend}
          globalEmbedSupportsVision={globalEmbedSupportsVision}
          globalRerankVisionOk={globalRerankVisionOk}
          onEmbeddingChange={setEmbeddingProfileId}
          onRerankChange={setRerankProfileId}
          onDimChange={setEmbeddingDim}
          onVisionChange={(next, userInitiated) => {
            if (userInitiated) visionTouchedRef.current = true;
            setRequiresVision(next);
          }}
        />
      )}
      {modelOptions.isPending && <p className="text-sm text-fg-muted">{t("common.loading")}</p>}
      {(modelOptions.error || mutation.error) && (
        <p role="alert" className="text-xs text-delta-danger">{(modelOptions.error || mutation.error)?.message}</p>
      )}
      <div className="flex justify-end">
        <Button type="submit" variant="primary" disabled={!name.trim() || saving || !modelOptions.isSuccess}>
          {t("settings.save")}
        </Button>
      </div>
    </form>
  );
}
