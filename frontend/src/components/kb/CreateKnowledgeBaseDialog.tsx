import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus } from "lucide-react";
import { useEffect, useState } from "react";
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
  const [requiresVision, setRequiresVision] = useState(false);

  const { data: profiles = [] } = useQuery({
    queryKey: ["collection-model-options"],
    queryFn: api.getCollectionModelOptions,
    enabled: open && canSelectModels,
    staleTime: 60_000,
  });

  useEffect(() => {
    if (!open) return;
    setName("");
    setDescription("");
    setEmbeddingProfileId("");
    setRerankProfileId("");
    setEmbeddingDim(null);
    setRequiresVision(false);
  }, [open]);

  const createMutation = useMutation({
    mutationFn: () =>
      api.createCollection(name.trim(), description.trim(), {
        embedding_profile_id: embeddingProfileId || undefined,
        rerank_profile_id: rerankProfileId || undefined,
        embedding_dim: embeddingDim ?? undefined,
        requires_vision: requiresVision,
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

          {canSelectModels && (
            <KnowledgeBaseModelFields
              profiles={profiles}
              embeddingProfileId={embeddingProfileId}
              rerankProfileId={rerankProfileId}
              embeddingDim={embeddingDim}
              requiresVision={requiresVision}
              onEmbeddingChange={setEmbeddingProfileId}
              onRerankChange={setRerankProfileId}
              onDimChange={setEmbeddingDim}
              onVisionChange={setRequiresVision}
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
