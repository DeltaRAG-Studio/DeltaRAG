import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { CollectionInfo } from "@/api/types";
import { KnowledgeBaseModelFields } from "@/components/kb/KnowledgeBaseModelFields";
import {
  Button,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { Switch } from "@/components/ui/Switch";
import { useI18n } from "@/i18n";
import { useWorkspaceStore } from "@/stores/workspaceStore";

interface CreateKnowledgeBaseDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated?: (collection: CollectionInfo) => void;
  canSelectModels?: boolean;
}

export function CreateKnowledgeBaseDialog({
  open,
  onOpenChange,
  onCreated,
  canSelectModels = true,
}: CreateKnowledgeBaseDialogProps) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const setActiveCollection = useWorkspaceStore((s) => s.setActiveCollection);

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [embeddingProfileId, setEmbeddingProfileId] = useState("");
  const [rerankProfileId, setRerankProfileId] = useState("");
  const [embeddingDim, setEmbeddingDim] = useState<number | null>(null);
  const [formalOnly, setFormalOnly] = useState(false);
  const [requiresVision, setRequiresVision] = useState(false);
  const visionTouchedRef = useRef(false);

  const { data: profiles = [] } = useQuery({
    queryKey: ["collection-model-options"],
    queryFn: api.getCollectionModelOptions,
    enabled: open && canSelectModels,
    staleTime: 60_000,
  });

  const { data: health } = useQuery({
    queryKey: ["system-health"],
    queryFn: () => api.getHealth(false),
    enabled: open && canSelectModels,
    staleTime: 60_000,
  });

  const globalEmbed = health?.providers.find((p) => p.role === "embedding");
  const globalRerank = health?.providers.find((p) => p.role === "reranker");
  const globalEmbedSupportsVision = Boolean(globalEmbed?.supports_vision);
  const globalRerankVisionOk =
    !globalRerank ||
    globalRerank.provider === "none" ||
    !globalRerank.configured ||
    globalRerank.supports_vision;

  useEffect(() => {
    if (!open) return;
    visionTouchedRef.current = false;
    setName("");
    setFormalOnly(false);
    setDescription("");
    setEmbeddingProfileId("");
    setRerankProfileId("");
    setEmbeddingDim(null);
    setRequiresVision(globalEmbedSupportsVision && globalRerankVisionOk);
  }, [open, globalEmbedSupportsVision, globalRerankVisionOk]);

  useEffect(() => {
    if (!open || visionTouchedRef.current || embeddingProfileId) return;
    if (globalEmbedSupportsVision && globalRerankVisionOk) {
      setRequiresVision(true);
    }
  }, [open, embeddingProfileId, globalEmbedSupportsVision, globalRerankVisionOk]);

  const createMutation = useMutation({
    mutationFn: () =>
      api.createCollection(name.trim(), description.trim(), {
        embedding_profile_id: embeddingProfileId || undefined,
        rerank_profile_id: rerankProfileId || undefined,
        embedding_dim: embeddingDim ?? undefined,
        requires_vision: requiresVision,
        formal_only: formalOnly,
      }),
    onSuccess: (col) => {
      qc.invalidateQueries({ queryKey: ["collections"] });
      setActiveCollection(col.name);
      onOpenChange(false);
      toast.success(t("kb.created", { name: col.name }));
      onCreated?.(col);
    },
    onError: (err: Error) => toast.error(err.message),
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[88vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Plus className="h-4 w-4" />
            {t("kb.createTitle")}
          </DialogTitle>
          <DialogDescription>{t("kb.createDesc")}</DialogDescription>
        </DialogHeader>
        <form
          className="space-y-3.5"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) createMutation.mutate();
          }}
        >
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-fg-secondary">{t("kb.name")}</span>
              <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={64} required />
            </label>
            <label className="block space-y-1">
              <span className="text-[11px] font-medium text-fg-secondary">{t("kb.description")}</span>
              <Input
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder={t("kb.descriptionPlaceholder")}
              />
            </label>
          </div>

          <label className="flex cursor-pointer items-center gap-3 rounded-lg border border-hairline p-3">
            <span className="flex-1 text-xs font-medium">
              {t("kb.formalOnly")}
              <span className="mt-1 block font-normal text-fg-secondary">{t("kb.formalHint")}</span>
            </span>
            <Switch checked={formalOnly} onChange={(e) => setFormalOnly(e.target.checked)} />
          </label>

          {canSelectModels && (
            <KnowledgeBaseModelFields
              profiles={profiles}
              embeddingProfileId={embeddingProfileId}
              rerankProfileId={rerankProfileId}
              embeddingDim={embeddingDim}
              requiresVision={requiresVision}
              globalEmbedDim={globalEmbed?.dimensions ?? health?.embedding_dim ?? 1024}
              storageBackend={health?.storage_backend}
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

          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              {t("shell.cancel")}
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={!name.trim() || createMutation.isPending}
            >
              {createMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {t("kb.createBtn")}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
