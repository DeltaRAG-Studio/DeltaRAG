import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, KeyRound, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
} from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { copyToClipboard, formatDateTime } from "@/lib/utils";

import { useAuthStore } from "@/stores/authStore";
import { ApiKeyCreateDialog } from "./ApiKeyCreateDialog";
import { ApiToolExamples } from "./ApiToolExamples";

export function ApiTab() {
  const workspace = useAuthStore((state) => state.activeTenant);
  const userId = useAuthStore((state) => state.currentUser?.user_id);
  if (!workspace || !userId) return null;
  return <WorkspaceApiTab key={JSON.stringify([workspace.tenant_id, userId])} tenantId={workspace.tenant_id} workspaceName={workspace.name} userId={userId} />;
}

function WorkspaceApiTab({ tenantId, workspaceName, userId }: { tenantId: string; workspaceName: string; userId: string }) {
  const { t } = useI18n();
  const demoMode = useAuthStore((state) => state.demoMode);
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [scopes, setScopes] = useState<string[]>(["search:read", "docs:read"]);
  const [created, setCreated] = useState<{ plaintext: string; name: string } | null>(null);
  const [revokeTarget, setRevokeTarget] = useState<string | null>(null);
  const [copied, setCopied] = useState("");

  const scopeCatalog = useQuery({
    queryKey: ["api-key-scopes", tenantId, userId],
    queryFn: () => api.listApiKeyScopes(tenantId),
    staleTime: 300_000,
  });
  const keys = useQuery({
    queryKey: ["api-keys", tenantId, userId],
    queryFn: () => api.listApiKeys(tenantId),
  });

  const allowedScopes = scopes.filter((scope) => scopeCatalog.data?.some((item) => item.scope === scope));
  const create = useMutation({
    mutationFn: () => api.createApiKey(tenantId, name.trim(), allowedScopes),
    onSuccess: (payload) => {
      setCreated({ plaintext: payload.plaintext, name: payload.key.name });
      setName("");
      setOpen(false);
      void qc.invalidateQueries({ queryKey: ["api-keys"] });
    },
    onError: (error: Error) => toast.error(error.message),
  });

  const revoke = useMutation({
    mutationFn: (keyId: string) => api.revokeApiKey(tenantId, keyId),
    onSuccess: () => {
      toast.success(t("api.revoked"));
      setRevokeTarget(null);
      void qc.invalidateQueries({ queryKey: ["api-keys"] });
    },
    onError: (error: Error) => toast.error(error.message),
  });

  const toggleScope = (scope: string) => {
    setScopes((prev) => {
      if (prev.includes(scope)) return prev.filter((value) => value !== scope);
      return [...prev, scope];
    });
  };

  const copy = async (value: string, marker: string) => {
    const ok = await copyToClipboard(value);
    if (ok) {
      setCopied(marker);
      window.setTimeout(() => setCopied(""), 1600);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-fg">{t("api.title")}</h2>
          <p className="mt-1 text-xs font-medium text-fg-secondary">{t("api.workspace", { name: workspaceName })}</p>
          <p className="mt-1 max-w-2xl text-sm text-fg-muted">{t("api.subtitle")}</p>
        </div>
        <Button disabled={demoMode || !scopeCatalog.data?.length} onClick={() => setOpen(true)}>
          <Plus className="h-4 w-4" />
          {t("api.create")}
        </Button>
      </div>

      {(scopeCatalog.error || keys.error) && (
        <p role="alert" className="text-sm text-delta-danger">{(scopeCatalog.error ?? keys.error)?.message}</p>
      )}

      {created && (
        <Card className="border-delta-success/40 bg-delta-success/5 p-4">
          <div className="flex items-start gap-2">
            <ShieldCheck className="mt-0.5 h-4 w-4 text-delta-success" />
            <div className="min-w-0 flex-1 space-y-2">
              <div className="text-xs font-semibold text-fg">{t("api.createdOnce")}</div>
              <div className="flex items-center gap-2">
                <code className="min-w-0 flex-1 truncate rounded-lg bg-card px-3 py-2 font-mono text-[11.5px] text-fg ring-1 ring-hairline">
                  {created.plaintext}
                </code>
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => void copy(created.plaintext, "secret")}
                >
                  {copied === "secret" ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                  {copied === "secret" ? t("api.copied") : t("api.copy")}
                </Button>
              </div>
              <p className="text-[11px] text-fg-muted">{t("api.createdOnceHint")}</p>
            </div>
            <Button variant="ghost" size="sm" onClick={() => setCreated(null)}>
              {t("api.dismiss")}
            </Button>
          </div>
        </Card>
      )}

      <Card className="p-4">
        <div className="flex items-center gap-2 text-sm font-semibold text-fg">
          <KeyRound className="h-4 w-4" />
          {t("api.keysTitle")}
        </div>
        <p className="mt-1 text-[11.5px] text-fg-muted">{t("api.keysHint")}</p>
        <div className="mt-3 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="text-[11px] uppercase tracking-wide text-fg-muted">
              <tr>
                <th className="py-2 pr-4 font-medium">{t("api.colName")}</th>
                <th className="py-2 pr-4 font-medium">{t("api.colScopes")}</th>
                <th className="py-2 pr-4 font-medium">{t("api.colLastUsed")}</th>
                <th className="py-2 font-medium" />
              </tr>
            </thead>
            <tbody>
              {(keys.data || []).map((key) => (
                <tr key={key.key_id} className="border-t border-hairline">
                  <td className="py-2.5 pr-4">
                    <div className="font-medium text-fg">{key.name}</div>
                    <div className="font-mono text-[10.5px] text-fg-muted">{key.prefix}…</div>
                  </td>
                  <td className="py-2.5 pr-4">
                    <div className="flex flex-wrap gap-1">
                      {key.scopes.map((scope) => (
                        <Badge key={scope} className="text-[10px]">
                          {scope}
                        </Badge>
                      ))}
                    </div>
                  </td>
                  <td className="py-2.5 pr-4 text-[11px] text-fg-muted">
                    {key.last_used_at
                      ? formatDateTime(key.last_used_at, "full")
                      : t("api.neverUsed")}
                  </td>
                  <td className="py-2.5 text-right">
                    {key.revoked ? (
                      <Badge className="text-[10px] text-fg-muted">{t("api.revokedBadge")}</Badge>
                    ) : (
                      <Button variant="ghost" size="sm" disabled={demoMode} onClick={() => setRevokeTarget(key.key_id)}>
                        <Trash2 className="h-3.5 w-3.5" />
                        {t("api.revoke")}
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
              {(keys.data || []).length === 0 && (
                <tr>
                  <td colSpan={4} className="py-4 text-center text-fg-muted">
                    {t("api.noKeys")}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </Card>

      <ApiToolExamples />

      <ApiKeyCreateDialog
        open={open}
        workspaceName={workspaceName}
        setOpen={setOpen}
        name={name}
        setName={setName}
        scopes={allowedScopes}
        scopeCatalog={scopeCatalog.data || []}
        toggleScope={toggleScope}
        pending={create.isPending}
        onCreate={() => create.mutate()}
      />

      <ConfirmDialog
        open={Boolean(revokeTarget)}
        onOpenChange={(next) => !next && setRevokeTarget(null)}
        title={t("api.revokeTitle")}
        description={t("api.revokeDesc")}
        confirmLabel={t("api.revoke")}
        cancelLabel={t("api.cancel")}
        variant="danger"
        onConfirm={() => revokeTarget && revoke.mutate(revokeTarget)}
      />
    </div>
  );
}
