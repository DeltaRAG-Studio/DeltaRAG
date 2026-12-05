import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Cpu, Images, Library, Pencil, Plus, Shield, Trash2 } from "lucide-react";
import { useEffect, useState, type CSSProperties } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { CollectionInfo } from "@/api/types";
import { CreateKnowledgeBaseDialog } from "@/components/kb/CreateKnowledgeBaseDialog";
import { KnowledgeBaseModelFields } from "@/components/kb/KnowledgeBaseModelFields";
import {
  Badge,
  Button,
  ConfirmDialog,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";

export function KnowledgeBasesPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const setActiveCollection = useWorkspaceStore((s) => s.setActiveCollection);
  const activeCollection = useWorkspaceStore((s) => s.activeCollection);
  const role = useAuthStore((s) => s.currentUser?.effective_role ?? s.currentUser?.role);
  const canWrite = role !== "viewer";

  const { data: collections = [], isLoading } = useQuery({
    queryKey: ["collections"],
    queryFn: api.listCollections,
  });

  const [editing, setEditing] = useState<CollectionInfo | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [embeddingProfileId, setEmbeddingProfileId] = useState("");
  const [rerankProfileId, setRerankProfileId] = useState("");
  const [embeddingDim, setEmbeddingDim] = useState<number | null>(null);
  const [requiresVision, setRequiresVision] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<CollectionInfo | null>(null);
  const [accessTarget, setAccessTarget] = useState<CollectionInfo | null>(null);
  const [accessMode, setAccessMode] = useState<"inherit" | "custom">("inherit");
  const [grants, setGrants] = useState<Record<string, "read" | "write" | "none">>({});

  const { data: modelOptions = [] } = useQuery({
    queryKey: ["collection-model-options"],
    queryFn: api.getCollectionModelOptions,
    staleTime: 60_000,
  });

  const accessQuery = useQuery({
    queryKey: ["collection-access", accessTarget?.name],
    queryFn: () => api.getCollectionAccess(accessTarget!.name),
    enabled: Boolean(accessTarget),
  });

  useEffect(() => {
    if (!accessQuery.data) return;
    setAccessMode(accessQuery.data.mode);
    const next: Record<string, "read" | "write" | "none"> = {};
    for (const member of accessQuery.data.members) {
      next[member.user_id] = member.access;
    }
    setGrants(next);
  }, [accessQuery.data]);

  const openEdit = (col: CollectionInfo) => {
    setEditing(col);
    setName(col.name);
    setDescription(col.description);
    setEmbeddingProfileId(col.embedding_profile_id ?? "");
    setRerankProfileId(col.rerank_profile_id ?? "");
    setEmbeddingDim(col.embedding_dim ?? null);
    setRequiresVision(Boolean(col.requires_vision));
  };

  const saveMutation = useMutation({
    mutationFn: () => {
      const locked = Boolean(editing?.has_vectors);
      return api.updateCollection(editing!.name, {
        name: name.trim(),
        description: description.trim(),
        rerank_profile_id: rerankProfileId,
        requires_vision: requiresVision,
        ...(locked
          ? {}
          : { embedding_profile_id: embeddingProfileId, embedding_dim: embeddingDim }),
      });
    },
    onSuccess: (col) => {
      if (editing && activeCollection === editing.name) {
        setActiveCollection(col.name);
      }
      qc.invalidateQueries({ queryKey: ["collections"] });
      setEditing(null);
      toast.success(t("kb.saved"));
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : String(err)),
  });

  const deleteMutation = useMutation({
    mutationFn: (colName: string) => api.deleteCollection(colName),
    onSuccess: (_res, colName) => {
      if (activeCollection === colName) {
        const next = collections.find((c) => c.name !== colName);
        if (next) setActiveCollection(next.name);
      }
      qc.invalidateQueries({ queryKey: ["collections"] });
      setDeleteTarget(null);
      toast.success(t("kb.deleted"));
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : String(err)),
  });

  const accessMutation = useMutation({
    mutationFn: () =>
      api.setCollectionAccess(accessTarget!.name, {
        mode: accessMode,
        grants: Object.fromEntries(
          Object.entries(grants).filter(([, value]) => value === "read" || value === "write"),
        ),
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["collections"] });
      setAccessTarget(null);
      toast.success(t("kb.accessSaved"));
    },
    onError: (err) => toast.error(err instanceof Error ? err.message : String(err)),
  });

  const openDocuments = (col: CollectionInfo) => {
    setActiveCollection(col.name);
    navigate("/documents");
  };

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-5 px-4 py-6 sm:px-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-fg sm:text-xl">{t("page.kb")}</h1>
          <p className="mt-1 text-sm text-fg-muted">{t("kb.subtitle")}</p>
          {!canWrite && <p className="mt-2 text-xs text-fg-muted">{t("kb.viewerHint")}</p>}
        </div>
        {canWrite && (
          <Button variant="primary" size="sm" onClick={() => setCreateOpen(true)}>
            <Plus className="h-3.5 w-3.5" />
            {t("kb.createBtn")}
          </Button>
        )}
      </div>

      {isLoading ? (
        <p className="text-sm text-fg-muted">{t("common.loading")}</p>
      ) : collections.length === 0 ? (
        <p className="text-sm text-fg-muted">{t("kb.empty")}</p>
      ) : (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {collections.map((col) => {
            const canEdit = col.my_access ? col.my_access === "write" : canWrite;
            return (
            <li key={col.collection_id}>
              <div className="flex h-full flex-col rounded-2xl border border-hairline bg-card p-4 transition-colors hover:border-hairline-strong">
                <button
                  type="button"
                  onClick={() => openDocuments(col)}
                  className="flex min-w-0 flex-1 cursor-pointer flex-col items-start gap-2 text-left"
                >
                  <span className="flex w-full items-center gap-2">
                    <Library className="h-4 w-4 shrink-0 text-fg-muted" />
                    <span className="truncate text-sm font-semibold text-fg">{col.name}</span>
                  </span>
                  <span className="line-clamp-2 min-h-10 text-xs text-fg-secondary">
                    {col.description || "—"}
                  </span>
                  <span className="text-[11px] text-fg-muted">
                    {t("kb.docs", { count: col.document_count })}
                    {" · "}
                    {t("kb.chunks", { count: col.active_chunks })}
                  </span>
                  <span className="flex flex-wrap items-center gap-1.5">
                    <Badge className="max-w-full font-mono text-[10px]">
                      <Cpu className="mr-1 h-2.5 w-2.5" />
                      <span className="truncate">
                        {col.embed_model} · {col.embedding_dim}d
                      </span>
                    </Badge>
                    {col.rerank_model && (
                      <Badge className="max-w-full font-mono text-[10px] text-fg-muted">
                        <span className="truncate">rerank: {col.rerank_model}</span>
                      </Badge>
                    )}
                    {col.requires_vision && (
                      <Badge className="border-delta-inserted/30 bg-delta-inserted/10 text-[10px] text-delta-inserted">
                        <Images className="mr-1 h-2.5 w-2.5" />
                        {t("kb.multimodalShort")}
                      </Badge>
                    )}
                    {col.has_vectors && (
                      <Badge className="text-[10px] text-fg-muted">{t("kb.modelsSealed")}</Badge>
                    )}
                  </span>
                  <span className="mt-1 flex items-center gap-1.5 text-[11px] text-fg-secondary">
                    <span className="flex items-center">
                      <Avatar
                        name={col.creator_username || "?"}
                        url={col.creator_avatar_url}
                        color={col.creator_avatar_color}
                        className="relative z-10"
                      />
                      {(col.contributors ?? []).length > 0 && (
                        <span className="ml-1 flex items-center">
                          {(col.contributors ?? []).map((person, index) => (
                            <Avatar
                              key={person.user_id}
                              name={person.username || "?"}
                              url={person.avatar_url}
                              color={person.avatar_color}
                              className="-ml-1.5 ring-2 ring-card"
                              style={{ zIndex: 8 - index }}
                              title={person.username}
                            />
                          ))}
                        </span>
                      )}
                    </span>
                    <span className="truncate">
                      {col.creator_username || t("kb.creatorUnknown")}
                    </span>
                  </span>
                </button>
                {canEdit && (
                  <div className="mt-3 flex items-center gap-2">
                    <Button type="button" variant="secondary" size="sm" onClick={() => openEdit(col)}>
                      <Pencil className="h-3.5 w-3.5" />
                      {t("kb.rename")}
                    </Button>
                    {col.can_manage_access && (
                      <Button type="button" variant="secondary" size="sm" onClick={() => setAccessTarget(col)}>
                        <Shield className="h-3.5 w-3.5" />
                        {t("kb.access")}
                      </Button>
                    )}
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => setDeleteTarget(col)}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      {t("chat.deleteMessage")}
                    </Button>
                  </div>
                )}
              </div>
            </li>
            );
          })}
        </ul>
      )}

      <Dialog open={Boolean(editing)} onOpenChange={(open) => !open && setEditing(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("kb.editTitle")}</DialogTitle>
            <DialogDescription>{editing?.name}</DialogDescription>
          </DialogHeader>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (!name.trim()) return;
              saveMutation.mutate();
            }}
          >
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
            <KnowledgeBaseModelFields
              profiles={modelOptions}
              embeddingProfileId={embeddingProfileId}
              rerankProfileId={rerankProfileId}
              embeddingDim={embeddingDim}
              requiresVision={requiresVision}
              lockEmbedding={Boolean(editing?.has_vectors)}
              onEmbeddingChange={setEmbeddingProfileId}
              onRerankChange={setRerankProfileId}
              onDimChange={setEmbeddingDim}
              onVisionChange={setRequiresVision}
            />
            <div className="flex justify-end gap-2 pt-1">
              <Button type="button" variant="ghost" onClick={() => setEditing(null)}>
                {t("shell.cancel")}
              </Button>
              <Button type="submit" variant="primary" disabled={!name.trim() || saveMutation.isPending}>
                {t("settings.save")}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={Boolean(accessTarget)} onOpenChange={(open) => !open && setAccessTarget(null)}>
        <DialogContent className="max-h-[80vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{t("kb.accessTitle")}</DialogTitle>
            <DialogDescription>{accessTarget?.name}</DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <label className="flex items-center gap-2 text-xs text-fg-secondary">
              <input
                type="radio"
                checked={accessMode === "inherit"}
                onChange={() => setAccessMode("inherit")}
              />
              {t("kb.inherit")}
            </label>
            <label className="flex items-center gap-2 text-xs text-fg-secondary">
              <input
                type="radio"
                checked={accessMode === "custom"}
                onChange={() => setAccessMode("custom")}
              />
              {t("kb.custom")}
            </label>
            {accessMode === "custom" && (
              <ul className="space-y-2">
                {(accessQuery.data?.members ?? []).map((member) => (
                  <li key={member.user_id} className="flex items-center justify-between gap-2">
                    <span className="flex min-w-0 items-center gap-2 text-xs text-fg">
                      <Avatar name={member.username} url={member.avatar_url} color={member.avatar_color} />
                      <span className="truncate">{member.username}</span>
                    </span>
                    <OptionSelect
                      className="w-28 shrink-0"
                      size="sm"
                      disabled={member.locked}
                      value={grants[member.user_id] || "none"}
                      onValueChange={(next) =>
                        setGrants((prev) => ({
                          ...prev,
                          [member.user_id]: next as "read" | "write" | "none",
                        }))
                      }
                      options={[
                        { value: "none", label: t("kb.none") },
                        { value: "read", label: t("kb.read") },
                        { value: "write", label: t("kb.write") },
                      ]}
                    />
                  </li>
                ))}
              </ul>
            )}
            <div className="flex justify-end">
              <Button
                type="button"
                variant="primary"
                size="sm"
                disabled={accessMutation.isPending}
                onClick={() => accessMutation.mutate()}
              >
                {t("settings.save")}
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <CreateKnowledgeBaseDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        canSelectModels={canWrite}
        onCreated={(col) => {
          qc.invalidateQueries({ queryKey: ["collections"] });
          setActiveCollection(col.name);
        }}
      />

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        title={t("kb.deleteTitle")}
        description={t("kb.deleteDesc", { name: deleteTarget?.name ?? "" })}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("chat.confirmDeleteBtn")}
        pending={deleteMutation.isPending}
        onConfirm={() => {
          if (deleteTarget) deleteMutation.mutate(deleteTarget.name);
        }}
      />
    </div>
  );
}

function Avatar({
  name,
  url,
  color,
  className,
  style,
  title,
}: {
  name: string;
  url?: string;
  color?: string;
  className?: string;
  style?: CSSProperties;
  title?: string;
}) {
  return (
    <span
      title={title || name}
      className={cn(
        "flex h-5 w-5 shrink-0 items-center justify-center overflow-hidden rounded-full text-[10px] font-semibold text-white",
        className,
      )}
      style={{ backgroundColor: color || "#27272a", ...style }}
    >
      {url ? <img src={url} alt="" className="h-5 w-5 object-cover" /> : name.slice(0, 1).toUpperCase()}
    </span>
  );
}
