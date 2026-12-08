import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { createConnector, deleteConnector, updateConnector } from "@/api/connectorApi";
import { Button, ConfirmDialog } from "@/components/ui/primitives";
import { SettingsSkeleton } from "@/components/ui/Skeleton";
import { useAuthStore } from "@/stores/authStore";
import { ConnectorEditor } from "./ConnectorEditor";
import { ConnectorNotice } from "./ConnectorNotice";
import { ConnectorDemoBlocked, isForbiddenStatus } from "./contract";
import { useConnectorText } from "./copy";
import { connectorListKey } from "./keys";
import { useConnectorList, useConnectorProviders } from "./queries";
import type { ConnectorCreate, ConnectorPatch, ConnectorRecord, ConnectorScope } from "./types";

export function ConnectorSettings({ scope }: { scope: ConnectorScope }) {
  const text = useConnectorText();
  const tenantId = useAuthStore((state) => state.activeTenant?.tenant_id ?? "");
  const demoMode = useAuthStore((state) => state.demoMode);
  const list = useConnectorList(scope, tenantId);
  const providers = useConnectorProviders();
  const qc = useQueryClient();
  const [editing, setEditing] = useState<ConnectorRecord | null | "new">(null);
  const [pendingDelete, setPendingDelete] = useState<ConnectorRecord | null>(null);
  const hint = scope === "platform" ? "hintPlatform" : scope === "workspace" ? "hintWorkspace" : "hintPersonal";
  const refresh = () => qc.invalidateQueries({ queryKey: connectorListKey(scope, tenantId) });
  const save = useMutation({
    mutationFn: ({ id, version, body }: { id: string | null; version: number; body: ConnectorCreate | ConnectorPatch }) => {
      const demo = useAuthStore.getState().demoMode;
      const { provider, ...patch } = body as ConnectorCreate;
      return id
        ? updateConnector(scope, tenantId, id, version, patch, demo)
        : createConnector(scope, tenantId, { ...patch, provider }, demo);
    },
    onSuccess: async () => {
      setEditing(null);
      toast.success(text("saved"));
      await refresh();
    },
    onError: (error: Error) => toast.error(error instanceof ConnectorDemoBlocked ? text("demoLocked") : error.message),
  });
  const remove = useMutation({
    mutationFn: (item: ConnectorRecord) => deleteConnector(scope, tenantId, item.id, item.version, useAuthStore.getState().demoMode),
    onSuccess: async () => {
      setPendingDelete(null);
      toast.success(text("removed"));
      await refresh();
    },
    onError: (error: Error) => toast.error(error instanceof ConnectorDemoBlocked ? text("demoLocked") : error.message),
  });

  return (
    <section className="space-y-3" data-testid={`connectors-${scope}`}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-sm font-semibold text-fg">{text("title")}</h2>
          <p className="mt-0.5 text-xs text-fg-muted">{text(hint)}</p>
        </div>
        {list.data && list.data.length > 0 ? (
          <Button type="button" size="sm" variant="primary" disabled={demoMode} onClick={() => setEditing("new")}>
            {text("add")}
          </Button>
        ) : null}
      </div>
      {!tenantId ? <ConnectorNotice message={text("noWorkspace")} /> : null}
      {tenantId && list.isLoading ? <SettingsSkeleton sections={1} /> : null}
      {tenantId && list.isError ? (
        <ConnectorNotice
          tone="danger"
          message={isForbiddenStatus(list.error) ? text("forbidden") : list.error.message || text("loadError")}
          action={text("retry")}
          onAction={() => void list.refetch()}
        />
      ) : null}
      {tenantId && providers.isError ? (
        <ConnectorNotice tone="danger" message={providers.error.message || text("loadError")} action={text("retry")} onAction={() => void providers.refetch()} />
      ) : null}
      {tenantId && list.data && list.data.length === 0 ? (
        <ConnectorNotice
          message={text("empty")}
          action={demoMode ? undefined : text("add")}
          onAction={demoMode ? undefined : () => setEditing("new")}
          variant="primary"
        />
      ) : null}
      {list.data?.map((item) => (
        <article key={item.id} className="rounded-xl border border-hairline bg-sidebar/30 p-3">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2 text-[13px] font-medium text-fg">
                <span className="truncate">{item.name}</span>
                <span className="font-mono text-[10px] text-fg-muted">{item.provider}</span>
                {item.provider !== "github" ? (
                  <span className="rounded-full border border-hairline px-1.5 py-0.5 text-[10px] font-medium text-fg-secondary">{text("beta")}</span>
                ) : null}
                {item.status ? <span className="text-[10px] text-fg-secondary">{item.status}</span> : null}
              </div>
              {item.last_error ? <p className="mt-1 text-[11px] text-delta-danger">{item.last_error}</p> : null}
            </div>
            <div className="flex shrink-0 gap-1">
              <Button type="button" size="sm" variant="ghost" onClick={() => setEditing(item)}>{text("edit")}</Button>
              <Button type="button" size="sm" variant="danger" disabled={demoMode} onClick={() => setPendingDelete(item)}>{text("remove")}</Button>
            </div>
          </div>
        </article>
      ))}
      {demoMode ? <p className="text-xs text-fg-muted">{text("demoLocked")}</p> : null}
      <ConnectorEditor
        open={editing !== null}
        record={editing === "new" ? null : editing}
        providers={providers.data ?? []}
        providersReady={providers.isSuccess}
        demoMode={demoMode}
        pending={save.isPending}
        text={text}
        onClose={() => setEditing(null)}
        onSave={(id, version, body) => save.mutate({ id, version, body })}
      />
      <ConfirmDialog
        open={Boolean(pendingDelete)}
        onOpenChange={(open) => { if (!open) setPendingDelete(null); }}
        title={text("removeTitle")}
        description={text("removeBody")}
        preview={pendingDelete?.name}
        confirmLabel={text("remove")}
        cancelLabel={text("cancel")}
        pending={remove.isPending}
        onConfirm={() => pendingDelete && remove.mutate(pendingDelete)}
      />
    </section>
  );
}
