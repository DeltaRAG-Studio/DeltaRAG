import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { CollectionInfo } from "@/api/types";
import { CreateKnowledgeBaseDialog } from "@/components/kb/CreateKnowledgeBaseDialog";
import { KnowledgeBaseCard } from "@/components/kb/KnowledgeBaseCard";
import { ManageKnowledgeBaseDialog } from "@/components/kb/ManageKnowledgeBaseDialog";
import {
  Button,
  ConfirmDialog,
} from "@/components/ui/primitives";
import { CardGridSkeleton } from "@/components/ui/Skeleton";
import { useI18n } from "@/i18n";
import { useAuthStore } from "@/stores/authStore";
import { useWorkspaceStore } from "@/stores/workspaceStore";

export function KnowledgeBasesPage() {
  const tenantId = useAuthStore((s) => s.activeTenant?.tenant_id);
  const userId = useAuthStore((s) => s.currentUser?.user_id);
  return <WorkspaceKnowledgeBases key={JSON.stringify([tenantId, userId])} tenantId={tenantId} userId={userId} />;
}

function WorkspaceKnowledgeBases({ tenantId, userId }: { tenantId?: string; userId?: string }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const setActiveCollection = useWorkspaceStore((s) => s.setActiveCollection);
  const activeCollection = useWorkspaceStore((s) => s.activeCollection);
  const role = useAuthStore((s) => s.currentUser?.effective_role ?? s.currentUser?.role);
  const canWrite = role == null || role === "member" || role === "admin";

  const { data: collections = [], isLoading } = useQuery({
    queryKey: ["collections", tenantId, userId],
    queryFn: api.listCollections,
  });

  const [managing, setManaging] = useState<{ collection: CollectionInfo; tenantId?: string } | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<CollectionInfo | null>(null);
  const collectionToManage = managing && managing.tenantId === tenantId ? managing.collection : null;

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
        <CardGridSkeleton count={4} colsClassName="grid-cols-1 gap-3 sm:grid-cols-2" />
      ) : collections.length === 0 ? (
        <p className="text-sm text-fg-muted">{t("kb.empty")}</p>
      ) : (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {collections.map((col) => {
            const canEdit = canWrite && (!col.my_access || col.my_access === "write");
            return (
              <KnowledgeBaseCard
                key={col.collection_id}
                col={col}
                canEdit={canEdit}
                onOpen={() => openDocuments(col)}
                onManage={() => setManaging({ collection: col, tenantId })}
                onDelete={() => setDeleteTarget(col)}
              />
            );
          })}
        </ul>
      )}

      {collectionToManage && (
        <ManageKnowledgeBaseDialog
          key={collectionToManage.collection_id}
          collection={collectionToManage}
          tenantId={tenantId}
          canEdit={canWrite && (!collectionToManage.my_access || collectionToManage.my_access === "write")}
          onClose={() => setManaging(null)}
          onSaved={(previousName, updated) => {
            if (useWorkspaceStore.getState().activeCollection === previousName &&
                useAuthStore.getState().activeTenant?.tenant_id === tenantId) {
              setActiveCollection(updated.name);
            }
            setManaging((current) => current?.collection.collection_id === updated.collection_id &&
              current.tenantId === tenantId ? { ...current, collection: updated } : current);
          }}
        />
      )}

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
