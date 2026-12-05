import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Library, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { CollectionInfo } from "@/api/types";
import {
  Button,
  ConfirmDialog,
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  Input,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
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
  const [deleteTarget, setDeleteTarget] = useState<CollectionInfo | null>(null);

  const openEdit = (col: CollectionInfo) => {
    setEditing(col);
    setName(col.name);
    setDescription(col.description);
  };

  const saveMutation = useMutation({
    mutationFn: () =>
      api.updateCollection(editing!.name, {
        name: name.trim(),
        description: description.trim(),
      }),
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

  const openDocuments = (col: CollectionInfo) => {
    setActiveCollection(col.name);
    navigate("/documents");
  };

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-5 px-4 py-6 sm:px-6">
      <div>
        <h1 className="text-lg font-semibold text-fg sm:text-xl">{t("page.kb")}</h1>
        <p className="mt-1 text-sm text-fg-muted">{t("kb.subtitle")}</p>
        {!canWrite && <p className="mt-2 text-xs text-fg-muted">{t("kb.viewerHint")}</p>}
      </div>

      {isLoading ? (
        <p className="text-sm text-fg-muted">{t("common.loading")}</p>
      ) : collections.length === 0 ? (
        <p className="text-sm text-fg-muted">{t("kb.empty")}</p>
      ) : (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {collections.map((col) => (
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
                  <span className="mt-1 flex items-center gap-1.5 text-[11px] text-fg-secondary">
                    <span
                      className="flex h-5 w-5 shrink-0 items-center justify-center overflow-hidden rounded-full text-[10px] font-semibold text-white"
                      style={{ backgroundColor: col.creator_avatar_color || "#27272a" }}
                    >
                      {col.creator_avatar_url ? (
                        <img src={col.creator_avatar_url} alt="" className="h-5 w-5 object-cover" />
                      ) : (
                        (col.creator_username || "?").slice(0, 1).toUpperCase()
                      )}
                    </span>
                    <span className="truncate">
                      {col.creator_username || t("kb.creatorUnknown")}
                    </span>
                  </span>
                </button>
                {canWrite && (
                  <div className="mt-3 flex items-center gap-2">
                    <Button type="button" variant="secondary" size="sm" onClick={() => openEdit(col)}>
                      <Pencil className="h-3.5 w-3.5" />
                      {t("kb.rename")}
                    </Button>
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
          ))}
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
