import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Globe2, Link2, Loader2, Lock, Users } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { ConversationShareScope } from "@/api/types";
import { Button, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, Input } from "@/components/ui/primitives";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";

interface ShareConversationDialogProps {
  conversationId: string | null;
  title: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function ShareConversationDialog({
  conversationId,
  title,
  open,
  onOpenChange,
}: ShareConversationDialogProps) {
  const { t } = useI18n();
  const qc = useQueryClient();
  const activeTenantId = useAuthStore((state) => state.currentUser?.tenant_id ?? "default");
  const [scope, setScope] = useState<ConversationShareScope>("workspace");
  const [tenantIds, setTenantIds] = useState<string[]>([]);
  const [allowClone, setAllowClone] = useState(true);

  const shareQuery = useQuery({
    queryKey: ["conversation-share", conversationId],
    queryFn: () => api.getConversationShare(conversationId!),
    enabled: open && Boolean(conversationId),
  });
  const tenantsQuery = useQuery({
    queryKey: ["auth-status-shares"],
    queryFn: () => api.getAuthStatus(),
    enabled: open,
    staleTime: 60_000,
  });

  useEffect(() => {
    const share = shareQuery.data;
    if (!share) return;
    setScope(share.scope);
    setTenantIds(share.tenant_ids);
    setAllowClone(share.allow_clone);
  }, [shareQuery.data]);

  useEffect(() => {
    if (!open) return;
    setScope("workspace");
    setTenantIds([]);
    setAllowClone(true);
  }, [open, conversationId]);

  const saveMutation = useMutation({
    mutationFn: () =>
      api.upsertConversationShare(conversationId!, {
        scope,
        tenant_ids: scope === "tenants" ? tenantIds : [],
        allow_clone: allowClone,
      }),
    onSuccess: (share) => {
      qc.setQueryData(["conversation-share", conversationId], share);
      toast.success(t("share.saved"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const revokeMutation = useMutation({
    mutationFn: () => api.revokeConversationShare(conversationId!),
    onSuccess: () => {
      qc.setQueryData(["conversation-share", conversationId], null);
      toast.success(t("share.revoked"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const share = shareQuery.data ?? null;
  const link = share ? `${window.location.origin}${share.url_path}` : "";
  const tenants = (tenantsQuery.data?.tenants ?? []).filter(
    (tenant) => tenant.tenant_id !== activeTenantId,
  );

  const copyLink = async () => {
    if (!link) return;
    try {
      await navigator.clipboard.writeText(link);
      toast.success(t("share.copied"));
    } catch {
      toast.error(link);
    }
  };

  const toggleTenant = (tenantId: string) => {
    setTenantIds((previous) =>
      previous.includes(tenantId)
        ? previous.filter((id) => id !== tenantId)
        : [...previous, tenantId],
    );
  };

  const options: Array<{
    id: ConversationShareScope;
    icon: typeof Lock;
    label: string;
    hint: string;
  }> = [
    { id: "workspace", icon: Lock, label: t("share.scopeWorkspace"), hint: t("share.scopeWorkspaceHint") },
    { id: "tenants", icon: Users, label: t("share.scopeTenants"), hint: t("share.scopeTenantsHint") },
    { id: "public", icon: Globe2, label: t("share.scopePublic"), hint: t("share.scopePublicHint") },
  ];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] max-w-lg overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Link2 className="h-4 w-4 text-fg-muted" />
            {t("share.title")}
          </DialogTitle>
          <DialogDescription className="space-y-1">
            <span className="block truncate font-medium text-fg-secondary">{title}</span>
            <span className="block">{t("share.subtitle")}</span>
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <div className="space-y-2">
            <p className="text-[11px] font-medium uppercase tracking-wide text-fg-muted">
              {t("share.scope")}
            </p>
            <div className="grid gap-2">
              {options.map((option) => {
                const Icon = option.icon;
                const active = scope === option.id;
                return (
                  <button
                    key={option.id}
                    type="button"
                    onClick={() => setScope(option.id)}
                    className={cn(
                      "flex w-full items-start gap-2.5 rounded-xl border px-3 py-2.5 text-left transition-colors",
                      active
                        ? "border-fg/30 bg-muted/60"
                        : "border-hairline hover:border-hairline-strong hover:bg-muted/30",
                    )}
                  >
                    <span
                      className={cn(
                        "mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full border",
                        active ? "border-fg bg-fg text-canvas" : "border-hairline-strong",
                      )}
                    >
                      {active && <Check className="h-2.5 w-2.5" />}
                    </span>
                    <span className="min-w-0">
                      <span className="flex items-center gap-1.5 text-[12.5px] font-medium text-fg">
                        <Icon className="h-3.5 w-3.5 text-fg-muted" />
                        {option.label}
                      </span>
                      <span className="mt-0.5 block text-[11px] leading-relaxed text-fg-muted">
                        {option.hint}
                      </span>
                    </span>
                  </button>
                );
              })}
            </div>
          </div>

          {scope === "tenants" && (
            <div className="space-y-2 rounded-xl border border-hairline p-3">
              <p className="text-[11px] font-medium text-fg-secondary">{t("share.selectTenants")}</p>
              {tenants.length === 0 ? (
                <p className="text-[11.5px] text-fg-muted">
                  {t("share.selectTenants")} · 0
                </p>
              ) : (
                <div className="grid gap-1.5">
                  {tenants.map((tenant) => (
                    <label
                      key={tenant.tenant_id}
                      className="inline-flex cursor-pointer items-center gap-2 text-xs text-fg-secondary"
                    >
                      <input
                        type="checkbox"
                        checked={tenantIds.includes(tenant.tenant_id)}
                        onChange={() => toggleTenant(tenant.tenant_id)}
                        className="h-3.5 w-3.5 rounded accent-fg"
                      />
                      <span className="truncate">{tenant.name}</span>
                      <span className="font-mono text-[10px] text-fg-muted">{tenant.slug}</span>
                    </label>
                  ))}
                </div>
              )}
            </div>
          )}

          <label className="flex items-start gap-2 rounded-xl border border-hairline px-3 py-2.5 text-xs text-fg-secondary">
            <input
              type="checkbox"
              checked={allowClone && scope !== "public"}
              disabled={scope === "public"}
              onChange={(event) => setAllowClone(event.target.checked)}
              className="mt-0.5 h-3.5 w-3.5 rounded accent-fg disabled:opacity-40"
            />
            <span>
              {t("share.allowClone")}
              <span className="mt-0.5 block text-[11px] text-fg-muted">
                {scope === "public" ? t("share.publicNoClone") : t("share.allowCloneHint")}
              </span>
            </span>
          </label>

          {share && (
            <div className="space-y-2 rounded-xl border border-hairline bg-sidebar/40 p-3">
              <p className="text-[11px] font-medium text-fg-secondary">{t("share.existing")}</p>
              <div className="flex gap-2">
                <Input readOnly value={link} className="h-8 flex-1 font-mono text-[11px]" />
                <Button type="button" variant="secondary" size="sm" onClick={() => void copyLink()}>
                  <Copy className="h-3.5 w-3.5" />
                  {t("share.copy")}
                </Button>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => window.open(share.url_path, "_blank", "noreferrer")}
                >
                  <Globe2 className="h-3.5 w-3.5" />
                  {t("share.open")}
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={revokeMutation.isPending}
                  onClick={() => revokeMutation.mutate()}
                  className="text-delta-danger"
                >
                  {revokeMutation.isPending ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : null}
                  {t("share.revoke")}
                </Button>
              </div>
            </div>
          )}

          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => onOpenChange(false)}>
              {t("shell.cancel")}
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={saveMutation.isPending || (scope === "tenants" && tenantIds.length === 0)}
              onClick={() => saveMutation.mutate()}
            >
              {saveMutation.isPending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {share ? t("share.update") : t("share.save")}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
