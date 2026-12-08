import { useMutation, useQuery } from "@tanstack/react-query";
import { UserPlus } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import { Button, Input } from "@/components/ui/primitives";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";
import { ConnectorSettings } from "@/components/connectors/ConnectorSettings";
import { AdminUsersPanel } from "./AdminUsersPanel";
import { RbacPolicySection } from "./RbacPolicySection";
import { TenantWorkspacePanel } from "./TenantWorkspacePanel";

export function RbacTab() {
  const { t } = useI18n();
  const {
    initialized: rbacInitialized,
    currentUser,
    activeTenant,
  } = useAuthStore();

  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"admin" | "member" | "viewer">("member");
  const [inviteLink, setInviteLink] = useState("");

  const isAdmin = !rbacInitialized || currentUser?.role === "admin";
  const canInvite =
    isAdmin || (currentUser?.tenant_roles?.[activeTenant?.tenant_id || ""] === "admin");

  const invitesQuery = useQuery({
    queryKey: ["workspace-invites", activeTenant?.tenant_id],
    queryFn: () => api.listInvitations(activeTenant!.tenant_id),
    enabled: Boolean(activeTenant && canInvite),
  });

  const inviteMutation = useMutation({
    mutationFn: () =>
      api.createInvitation(activeTenant!.tenant_id, {
        ...(inviteEmail.includes("@")
          ? { email: inviteEmail.trim() }
          : { username: inviteEmail.trim() }),
        role: inviteRole,
      }),
    onSuccess: async (res) => {
      setInviteEmail("");
      setInviteLink(res.invite_url || "");
      await invitesQuery.refetch();
      toast.success(res.status === "joined" ? t("rbac.inviteJoined") : t("rbac.invitePending"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const invitePanel = canInvite ? (
    <section className="space-y-3" data-testid="workspace-invites">
      <div>
        <h2 className="text-sm font-semibold text-fg">{t("rbac.inviteTitle")}</h2>
        <p className="mt-0.5 text-xs text-fg-muted">
          {t("rbac.inviteSub", { workspace: activeTenant?.name || "" })}
        </p>
      </div>
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (!inviteEmail.trim()) return;
          inviteMutation.mutate();
        }}
      >
        <label className="space-y-1">
          <span className="text-[11px] font-medium text-fg-secondary">{t("rbac.inviteAccount")}</span>
          <Input
            required
            value={inviteEmail}
            onChange={(e) => setInviteEmail(e.target.value)}
            placeholder={t("rbac.inviteAccount")}
            className="w-56"
          />
        </label>
        <label className="space-y-1">
          <span className="text-[11px] font-medium text-fg-secondary">{t("rbac.inviteRole")}</span>
          <OptionSelect
            className="w-32"
            value={inviteRole}
            onValueChange={(next) => setInviteRole(next as typeof inviteRole)}
            options={[
              { value: "admin", label: "admin" },
              { value: "member", label: "member" },
              { value: "viewer", label: "viewer" },
            ]}
          />
        </label>
        <Button type="submit" variant="primary" size="sm" disabled={inviteMutation.isPending}>
          <UserPlus className="h-3.5 w-3.5" />
          {t("rbac.inviteSend")}
        </Button>
      </form>
      {inviteLink && (
        <p className="break-all font-mono text-[11px] text-fg-muted">
          {t("rbac.inviteLink")}: {inviteLink}
        </p>
      )}
      <ul className="space-y-1">
        {(invitesQuery.data ?? []).map((invite) => (
          <li key={invite.invite_id} className="flex items-center justify-between text-xs text-fg-secondary">
            <span>
              {invite.email} · {invite.role}
              {invite.status === "declined" ? ` · ${t("rbac.declined")}` : ""}
              {invite.decline_reason ? ` · ${invite.decline_reason}` : ""}
            </span>
            <button
              type="button"
              className="text-delta-danger"
              onClick={() =>
                api
                  .revokeInvitation(activeTenant!.tenant_id, invite.invite_id)
                  .then(() => invitesQuery.refetch())
                  .catch((err: Error) => toast.error(err.message))
              }
            >
              {t("chat.deleteMessage")}
            </button>
          </li>
        ))}
      </ul>
    </section>
  ) : null;

  const connectors = (
    <div className="pt-6">
      <ConnectorSettings scope="workspace" />
    </div>
  );

  if (!isAdmin) {
    return (
      <div className="flex flex-col gap-6 divide-y divide-hairline">
        {invitePanel}
        {connectors}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6 divide-y divide-hairline">
      {invitePanel}
      <section className={cn("space-y-3", invitePanel && "pt-6")}>
        <div>
          <h2 className="text-sm font-semibold text-fg">{t("rbac.title")}</h2>
          <p className="mt-0.5 text-xs text-fg-muted">{t("rbac.subtitle")}</p>
        </div>
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          {[
            { role: t("rbac.rolePlatformAdmin"), desc: t("rbac.roleAdminDesc"), cls: "text-delta-reused" },
            { role: "Member", desc: t("rbac.roleMemberDesc"), cls: "text-delta-shifted" },
            { role: "Viewer", desc: t("rbac.roleViewerDesc"), cls: "text-fg-secondary" },
            { role: "Pending", desc: t("rbac.rolePendingDesc"), cls: "text-delta-inserted" },
          ].map((r) => (
            <div key={r.role} className="rounded-xl border border-hairline bg-sidebar/25 p-3 space-y-1">
              <div className={cn("font-mono text-xs font-semibold", r.cls)}>{r.role}</div>
              <p className="text-[11px] leading-relaxed text-fg-muted">{r.desc}</p>
            </div>
          ))}
        </div>
      </section>

      <RbacPolicySection />

      <TenantWorkspacePanel className="pt-6" />
      <AdminUsersPanel className="pt-6" />
      {connectors}
    </div>
  );
}
