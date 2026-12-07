import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, FolderKey, Pencil, Plus, Search, Trash2, UserPlus, Users } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { api } from "@/api/client";
import type { TenantView, UserRole, UserView } from "@/api/types";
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
import { Switch } from "@/components/ui/Switch";
import { OptionSelect } from "@/components/ui/OptionSelect";
import { useI18n } from "@/i18n";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/authStore";

type PendingUserChange = {
  user: UserView;
  role?: UserRole;
  is_active?: boolean;
};

export function RbacTab() {
  const qc = useQueryClient();
  const { t } = useI18n();
  const {
    initialized: rbacInitialized,
    currentUser,
    activeTenant,
    tenants,
    allowOpenSignup,
    defaultSignupRole,
    minPasswordLength,
    sessionTtlHours,
    allowedEmailDomains,
    allowWorkspaceCreation,
    refresh: refreshAuth,
  } = useAuthStore();

  const [newTenantName, setNewTenantName] = useState("");
  const [newTenantPlan, setNewTenantPlan] = useState<"personal" | "team" | "enterprise">("team");
  const [tenantSearch, setTenantSearch] = useState("");
  const [editTenant, setEditTenant] = useState<TenantView | null>(null);
  const [editTenantName, setEditTenantName] = useState("");
  const [editTenantPlan, setEditTenantPlan] = useState<"personal" | "team" | "enterprise">("team");
  const [deleteTenantTarget, setDeleteTenantTarget] = useState<TenantView | null>(null);
  const [pendingUserChange, setPendingUserChange] = useState<PendingUserChange | null>(null);
  const [deleteUserTarget, setDeleteUserTarget] = useState<UserView | null>(null);
  const [addMemberOpen, setAddMemberOpen] = useState(false);
  const [newMemberEmail, setNewMemberEmail] = useState("");
  const [newMemberName, setNewMemberName] = useState("");
  const [newMemberPassword, setNewMemberPassword] = useState("");
  const [newMemberRole, setNewMemberRole] = useState<UserRole>("member");
  const [newMemberTenants, setNewMemberTenants] = useState<string[]>(["default"]);
  const [wsAccessUser, setWsAccessUser] = useState<UserView | null>(null);
  const [wsDraftIds, setWsDraftIds] = useState<string[]>([]);
  const [wsDraftRoles, setWsDraftRoles] = useState<Record<string, UserRole>>({});
  const [domainsDraft, setDomainsDraft] = useState("");
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<"admin" | "member" | "viewer">("member");
  const [inviteLink, setInviteLink] = useState("");

  useEffect(() => {
    setDomainsDraft(allowedEmailDomains.join(", "));
  }, [allowedEmailDomains]);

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

  const filteredTenants = useMemo(() => {
    const q = tenantSearch.trim().toLowerCase();
    if (!q) return tenants;
    return tenants.filter(
      (tn) =>
        tn.name.toLowerCase().includes(q) ||
        tn.slug.toLowerCase().includes(q) ||
        tn.plan.toLowerCase().includes(q),
    );
  }, [tenants, tenantSearch]);

  const { data: adminUsers = [], refetch: refetchAdminUsers } = useQuery({
    queryKey: ["admin-users", currentUser?.user_id],
    queryFn: api.listAdminUsers,
    enabled: isAdmin,
    retry: false,
  });

  const createTenantMutation = useMutation({
    mutationFn: () =>
      api.createTenant({ name: newTenantName.trim(), plan: newTenantPlan }),
    onSuccess: async (tn) => {
      setNewTenantName("");
      await refreshAuth();
      toast.success(t("rbac.tenantCreated", { name: tn.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const updateTenantMutation = useMutation({
    mutationFn: ({
      tenantId,
      name,
      plan,
    }: {
      tenantId: string;
      name: string;
      plan: "personal" | "team" | "enterprise";
    }) => api.updateTenant(tenantId, { name, plan }),
    onSuccess: async (updated) => {
      setEditTenant(null);
      await refreshAuth();
      toast.success(t("rbac.tenantUpdated", { name: updated.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const deleteTenantMutation = useMutation({
    mutationFn: (tenantId: string) => api.deleteTenant(tenantId),
    onSuccess: async (res) => {
      setDeleteTenantTarget(null);
      await refreshAuth();
      qc.invalidateQueries();
      toast.success(t("rbac.tenantDeleted", { name: res.name }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const createMemberMutation = useMutation({
    mutationFn: () =>
      api.createAdminUser({
        email: newMemberEmail.trim(),
        username: newMemberName.trim(),
        password: newMemberPassword,
        role: newMemberRole,
        tenant_ids: newMemberTenants.length > 0 ? newMemberTenants : [tenants[0]?.tenant_id ?? "default"],
      }),
    onSuccess: async (u) => {
      setAddMemberOpen(false);
      setNewMemberEmail("");
      setNewMemberName("");
      setNewMemberPassword("");
      setNewMemberRole("member");
      await refetchAdminUsers();
      await refreshAuth();
      toast.success(t("rbac.memberCreated", { name: u.username }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const updateUserMutation = useMutation({
    mutationFn: ({
      userId,
      role,
      is_active,
      tenant_ids,
      tenant_roles,
    }: {
      userId: string;
      role?: UserRole;
      is_active?: boolean;
      tenant_ids?: string[];
      tenant_roles?: Record<string, UserRole>;
    }) => api.updateAdminUser(userId, { role, is_active, tenant_ids, tenant_roles }),
    onSuccess: async () => {
      setPendingUserChange(null);
      setWsAccessUser(null);
      await refetchAdminUsers();
      await refreshAuth();
      toast.success(t("rbac.userUpdated"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const deleteMemberMutation = useMutation({
    mutationFn: (userId: string) => api.deleteAdminUser(userId),
    onSuccess: async (res) => {
      setDeleteUserTarget(null);
      await refetchAdminUsers();
      await refreshAuth();
      toast.success(t("rbac.memberDeleted", { name: res.username }));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const updatePolicyMutation = useMutation({
    mutationFn: (payload: {
      allow_open_signup?: boolean;
      default_signup_role?: string;
      min_password_length?: number;
      session_ttl_hours?: number;
      allowed_email_domains?: string[];
      allow_workspace_creation?: boolean;
    }) => api.updateAdminPolicy(payload),
    onSuccess: async () => {
      await refreshAuth();
      toast.success(t("settings.savedToast"));
    },
    onError: (err: Error) => toast.error(err.message),
  });

  const openEditTenant = (tn: TenantView) => {
    setEditTenant(tn);
    setEditTenantName(tn.name);
    setEditTenantPlan(tn.plan);
  };

  const openWsAccessModal = (u: UserView) => {
    setWsAccessUser(u);
    setWsDraftIds(u.tenant_ids?.length ? [...u.tenant_ids] : [u.tenant_id]);
    setWsDraftRoles({ ...(u.tenant_roles ?? {}) });
  };

  const invitePanel = canInvite ? (
    <section className="space-y-3">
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

  if (!isAdmin) {
    return <div className="flex flex-col gap-6">{invitePanel}</div>;
  }

  return (
    <div className="flex flex-col gap-6 divide-y divide-hairline">
      {invitePanel}
      {/* Role Matrix Summary */}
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
            <div
              key={r.role}
              className="rounded-xl border border-hairline bg-sidebar/25 p-3 space-y-1"
            >
              <div className={cn("font-mono text-xs font-semibold", r.cls)}>{r.role}</div>
              <p className="text-[11px] leading-relaxed text-fg-muted">{r.desc}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Login & Signup Security Policy */}
      <section className="pt-6 space-y-4">
        <h2 className="text-sm font-semibold text-fg">{t("rbac.policyTitle")}</h2>
        <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
          <label className="inline-flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
            <Switch
              checked={allowOpenSignup}
              disabled={updatePolicyMutation.isPending}
              onChange={(e) =>
                updatePolicyMutation.mutate({ allow_open_signup: e.target.checked })
              }
            />
            {t("rbac.allowOpenSignup")}
          </label>

          <label className="inline-flex items-center gap-2 text-xs text-fg-secondary cursor-pointer">
            <Switch
              checked={allowWorkspaceCreation}
              disabled={updatePolicyMutation.isPending}
              onChange={(e) =>
                updatePolicyMutation.mutate({ allow_workspace_creation: e.target.checked })
              }
            />
            {t("rbac.allowWorkspaceCreation")}
          </label>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <div className="space-y-1">
            <label className="text-xs text-fg-secondary">{t("rbac.defaultRole")}</label>
            <OptionSelect
              value={defaultSignupRole}
              disabled={!isAdmin}
              onValueChange={(next) => updatePolicyMutation.mutate({ default_signup_role: next })}
              options={[
                { value: "member", label: "member" },
                { value: "viewer", label: "viewer" },
                { value: "pending", label: "pending", description: "approval" },
              ]}
            />
          </div>

          <div className="space-y-1">
            <label className="text-xs text-fg-secondary">{t("rbac.minPasswordLen")}</label>
            <OptionSelect
              value={String(minPasswordLength)}
              disabled={!isAdmin}
              onValueChange={(next) =>
                updatePolicyMutation.mutate({ min_password_length: Number(next) })
              }
              options={["6", "8", "10", "12"].map((item) => ({ value: item, label: item }))}
            />
          </div>

          <div className="space-y-1">
            <label className="text-xs text-fg-secondary">{t("rbac.sessionTtl")}</label>
            <OptionSelect
              value={String(sessionTtlHours)}
              disabled={!isAdmin}
              onValueChange={(next) =>
                updatePolicyMutation.mutate({ session_ttl_hours: Number(next) })
              }
              options={[
                { value: "24", label: "24h (1d)" },
                { value: "72", label: "72h (3d)" },
                { value: "168", label: "168h (7d)" },
                { value: "720", label: "720h (30d)" },
              ]}
            />
          </div>
        </div>

        <form
          id="registration-domains-form"
          onSubmit={(e) => {
            e.preventDefault();
            const domains = domainsDraft
              .split(",")
              .map((d) => d.trim().toLowerCase().replace(/^@/, ""))
              .filter(Boolean);
            updatePolicyMutation.mutate({ allowed_email_domains: domains });
          }}
          className="space-y-1.5"
        >
          <label className="text-xs text-fg-secondary">{t("rbac.allowedDomains")}</label>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              value={domainsDraft}
              disabled={!isAdmin}
              onChange={(e) => setDomainsDraft(e.target.value)}
              placeholder={t("rbac.allowedDomainsPlaceholder")}
              className="w-full sm:max-w-md"
            />
            <Button
              type="submit"
              variant="secondary"
              size="sm"
              disabled={!isAdmin || updatePolicyMutation.isPending || domainsDraft === allowedEmailDomains.join(", ")}
            >
              {t("rbac.saveDomains")}
            </Button>
          </div>
        </form>
      </section>

      {/* Tenant Workspaces (Full CRUD + Search + Confirmation Dialogs) */}
      <section className="pt-6 space-y-3.5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-fg flex items-center gap-1.5">
              <Building2 className="h-4 w-4 text-fg-muted" />
              {t("rbac.workspaces")} ({tenants.length})
            </h2>
            <p className="mt-0.5 text-xs text-fg-muted">{t("rbac.workspacesSub")}</p>
          </div>

          <div className="relative w-full sm:w-64">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-fg-muted" />
            <Input
              value={tenantSearch}
              onChange={(e) => setTenantSearch(e.target.value)}
              placeholder={t("rbac.searchWorkspaces")}
              className="pl-8"
            />
          </div>
        </div>

        {filteredTenants.length === 0 ? (
          <div className="rounded-xl border border-dashed border-hairline px-4 py-6 text-center text-xs text-fg-muted">
            {t("rbac.noWorkspacesMatch")}
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {filteredTenants.map((tn) => {
              const isCurrent = activeTenant?.tenant_id === tn.tenant_id;
              const isDefault = tn.tenant_id === "default";
              return (
                <div
                  key={tn.tenant_id}
                  className={cn(
                    "group flex items-center justify-between gap-2 rounded-xl border px-3.5 py-2.5 transition-colors",
                    isCurrent
                      ? "border-delta-reused/40 bg-delta-reused/5"
                      : "border-hairline bg-sidebar/25 hover:border-hairline-strong",
                  )}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-[13px] font-medium text-fg">{tn.name}</span>
                      {isCurrent && (
                        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-delta-reused" />
                      )}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5">
                      <span className="truncate font-mono text-[10.5px] text-fg-muted">
                        {tn.slug}
                      </span>
                      <Badge className="font-mono text-[9.5px] uppercase">{tn.plan}</Badge>
                      {tn.member_count != null && (
                        <span className="font-mono text-[10px] text-fg-muted">
                          {t("rbac.workspaceStats", {
                            members: tn.member_count,
                            kbs: tn.collection_count ?? 0,
                          })}
                        </span>
                      )}
                    </div>
                  </div>

                  {isAdmin && (
                    <div className="flex items-center gap-0.5 shrink-0">
                      <button
                        type="button"
                        aria-label={t("rbac.editTenant")}
                        title={t("rbac.editTenant")}
                        onClick={() => openEditTenant(tn)}
                        className="rounded-md p-1.5 text-fg-muted hover:bg-muted hover:text-fg transition-colors cursor-pointer"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </button>
                      {!isDefault && tenants.length > 1 && (
                        <button
                          type="button"
                          aria-label={t("rbac.deleteTenant")}
                          title={t("rbac.deleteTenant")}
                          onClick={() => setDeleteTenantTarget(tn)}
                          className="rounded-md p-1.5 text-fg-muted hover:bg-delta-danger/10 hover:text-delta-danger transition-colors cursor-pointer"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {isAdmin && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (newTenantName.trim()) createTenantMutation.mutate();
            }}
            className="flex flex-wrap items-center gap-2 pt-1"
          >
            <Input
              value={newTenantName}
              onChange={(e) => setNewTenantName(e.target.value)}
              placeholder={t("rbac.newTenantPlaceholder")}
              className="w-full sm:max-w-xs"
            />
            <OptionSelect
              className="w-36"
              value={newTenantPlan}
              onValueChange={(next) => setNewTenantPlan(next as "personal" | "team" | "enterprise")}
              options={[
                { value: "personal", label: "personal" },
                { value: "team", label: "team" },
                { value: "enterprise", label: "enterprise" },
              ]}
            />
            <Button
              type="submit"
              variant="primary"
              size="sm"
              disabled={!newTenantName.trim() || createTenantMutation.isPending}
            >
              <Plus className="h-3.5 w-3.5" />
              {t("rbac.createTenant")}
            </Button>
          </form>
        )}
      </section>

      {/* Users & Role Management */}
      <section className="pt-6 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-fg flex items-center gap-1.5">
            <Users className="h-4 w-4 text-fg-muted" />
            {t("rbac.usersTitle")} ({adminUsers.length})
          </h2>
          {isAdmin && (
            <Button
              type="button"
              variant="primary"
              size="sm"
              onClick={() => {
                setNewMemberTenants([activeTenant?.tenant_id ?? tenants[0]?.tenant_id ?? "default"]);
                setAddMemberOpen(true);
              }}
            >
              <UserPlus className="h-3.5 w-3.5" />
              {t("rbac.addMember")}
            </Button>
          )}
        </div>

        {adminUsers.length === 0 ? (
          <div className="rounded-xl border border-dashed border-hairline px-4 py-6 text-center text-xs text-fg-muted">
            {t("rbac.usersEmpty")}
          </div>
        ) : (
          <div className="space-y-2">
            {adminUsers.map((u) => {
              const isSelf = currentUser?.user_id === u.user_id;
              const overrideCount = Object.keys(u.tenant_roles ?? {}).length;
              return (
                <div
                  key={u.user_id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-hairline bg-sidebar/25 px-3.5 py-2.5"
                >
                  <div className="flex items-center gap-2.5 min-w-0">
                    {u.avatar_url ? (
                      <img
                        src={u.avatar_url}
                        alt={u.username}
                        className="h-8 w-8 shrink-0 rounded-full border border-hairline object-cover"
                      />
                    ) : (
                      <div
                        className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-semibold text-white"
                        style={{ backgroundColor: u.avatar_color }}
                      >
                        {u.username.slice(0, 2).toUpperCase()}
                      </div>
                    )}
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[13px] font-medium text-fg truncate">
                          {u.username}
                        </span>
                        <Badge className="font-mono text-[9.5px]">
                          {u.role === "admin"
                            ? t("rbac.allWorkspacesAccess")
                            : t("rbac.assignedWorkspacesCount", {
                                count: u.tenant_ids?.length || 1,
                              })}
                        </Badge>
                        {overrideCount > 0 && (
                          <Badge className="border-delta-shifted/30 bg-delta-shifted/10 font-mono text-[9.5px] text-delta-shifted">
                            +{overrideCount} role
                          </Badge>
                        )}
                      </div>
                      <div className="text-[11px] text-fg-muted truncate">{u.email}</div>
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    {isAdmin && u.role !== "admin" && (
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        onClick={() => openWsAccessModal(u)}
                        className="h-7 px-2 text-[11px]"
                      >
                        <FolderKey className="h-3 w-3" />
                        {t("rbac.manageWorkspaces")}
                      </Button>
                    )}

                    <OptionSelect
                      className="w-40"
                      size="sm"
                      value={u.role}
                      disabled={!isAdmin}
                      onValueChange={(next) => {
                        const nextRole = next as UserRole;
                        if (nextRole !== u.role) setPendingUserChange({ user: u, role: nextRole });
                      }}
                      options={[
                        { value: "admin", label: t("rbac.rolePlatformAdmin") },
                        { value: "member", label: "member" },
                        { value: "viewer", label: "viewer" },
                        { value: "pending", label: "pending" },
                      ]}
                    />

                    <label className="inline-flex items-center gap-1.5 text-xs text-fg-secondary cursor-pointer">
                      <Switch
                        aria-label={u.username}
                        checked={u.is_active}
                        disabled={!isAdmin}
                        onChange={(e) =>
                          setPendingUserChange({ user: u, is_active: e.target.checked })
                        }
                      />
                      <span>{u.is_active ? t("common.enabled") : t("common.disabled")}</span>
                    </label>

                    {isAdmin && !isSelf && (
                      <button
                        type="button"
                        aria-label={t("rbac.deleteMember")}
                        title={t("rbac.deleteMember")}
                        onClick={() => setDeleteUserTarget(u)}
                        className="rounded-md p-1.5 text-fg-muted hover:bg-delta-danger/10 hover:text-delta-danger transition-colors cursor-pointer"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>

      {/* Edit Tenant Workspace Dialog */}
      <Dialog
        open={Boolean(editTenant)}
        onOpenChange={(open) => {
          if (!open) setEditTenant(null);
        }}
      >
        <DialogContent className="max-w-md rounded-2xl">
          <DialogHeader>
            <DialogTitle>{t("rbac.editTenantTitle")}</DialogTitle>
            <DialogDescription>{t("rbac.editTenantDesc")}</DialogDescription>
          </DialogHeader>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (!editTenant || !editTenantName.trim()) return;
              updateTenantMutation.mutate({
                tenantId: editTenant.tenant_id,
                name: editTenantName.trim(),
                plan: editTenantPlan,
              });
            }}
          >
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">
                {t("shell.workspaceNameLabel")}
              </label>
              <Input
                required
                minLength={2}
                value={editTenantName}
                onChange={(e) => setEditTenantName(e.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">
                {t("shell.workspacePlanLabel")}
              </label>
              <OptionSelect
                value={editTenantPlan}
                onValueChange={(next) => setEditTenantPlan(next as "personal" | "team" | "enterprise")}
                options={[
                  { value: "personal", label: "personal" },
                  { value: "team", label: "team" },
                  { value: "enterprise", label: "enterprise" },
                ]}
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button type="button" variant="ghost" size="sm" onClick={() => setEditTenant(null)}>
                {t("shell.cancel")}
              </Button>
              <Button
                type="submit"
                variant="primary"
                size="sm"
                disabled={!editTenantName.trim() || updateTenantMutation.isPending}
              >
                {t("settings.save")}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      {/* Delete Tenant Workspace Confirmation */}
      <ConfirmDialog
        open={Boolean(deleteTenantTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteTenantTarget(null);
        }}
        title={t("rbac.confirmDeleteTenantTitle", { name: deleteTenantTarget?.name ?? "" })}
        description={t("rbac.confirmDeleteTenantDesc")}
        preview={deleteTenantTarget ? `${deleteTenantTarget.slug} · ${deleteTenantTarget.plan}` : undefined}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("chat.confirmDeleteBtn")}
        pending={deleteTenantMutation.isPending}
        onConfirm={() => {
          if (deleteTenantTarget) deleteTenantMutation.mutate(deleteTenantTarget.tenant_id);
        }}
      />

      {/* Add Member Modal */}
      <Dialog open={addMemberOpen} onOpenChange={setAddMemberOpen}>
        <DialogContent className="max-w-md rounded-2xl">
          <DialogHeader>
            <DialogTitle>{t("rbac.addMemberTitle")}</DialogTitle>
            <DialogDescription>{t("rbac.addMemberDesc")}</DialogDescription>
          </DialogHeader>
          <form
            className="space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              if (!newMemberEmail.trim() || !newMemberName.trim() || !newMemberPassword) return;
              createMemberMutation.mutate();
            }}
          >
            <div className="space-y-1">
              <label className="text-xs font-medium text-fg-secondary">{t("auth.username")}</label>
              <Input
                required
                minLength={2}
                value={newMemberName}
                onChange={(e) => setNewMemberName(e.target.value)}
                placeholder="alice"
              />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-fg-secondary">{t("auth.email")}</label>
              <Input
                required
                type="email"
                value={newMemberEmail}
                onChange={(e) => setNewMemberEmail(e.target.value)}
                placeholder="alice@company.com"
              />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-fg-secondary">
                {t("auth.password", { min: minPasswordLength })}
              </label>
              <Input
                required
                type="password"
                minLength={minPasswordLength}
                value={newMemberPassword}
                onChange={(e) => setNewMemberPassword(e.target.value)}
                placeholder="••••••••"
              />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-fg-secondary">
                {t("rbac.defaultRole")}
              </label>
              <OptionSelect
                value={newMemberRole}
                onValueChange={(next) => setNewMemberRole(next as UserRole)}
                options={[
                  { value: "member", label: "member" },
                  { value: "viewer", label: "viewer" },
                  { value: "admin", label: "admin" },
                ]}
              />
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-fg-secondary">
                {t("rbac.workspaces")}
              </label>
              <div className="max-h-36 space-y-1.5 overflow-y-auto rounded-lg border border-hairline bg-sidebar/30 p-2.5">
                {tenants.map((tn) => {
                  const checked = newMemberTenants.includes(tn.tenant_id);
                  return (
                    <label
                      key={tn.tenant_id}
                      className="flex items-center justify-between gap-2 text-xs text-fg cursor-pointer"
                    >
                      <span className="inline-flex items-center gap-2 truncate">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) => {
                            setNewMemberTenants((prev) =>
                              e.target.checked
                                ? [...prev, tn.tenant_id]
                                : prev.length > 1
                                  ? prev.filter((id) => id !== tn.tenant_id)
                                  : prev,
                            );
                          }}
                          className="h-3.5 w-3.5 rounded accent-fg"
                        />
                        <span className="truncate">{tn.name}</span>
                      </span>
                      <span className="font-mono text-[10px] text-fg-muted">{tn.slug}</span>
                    </label>
                  );
                })}
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={() => setAddMemberOpen(false)}
              >
                {t("shell.cancel")}
              </Button>
              <Button
                type="submit"
                variant="primary"
                size="sm"
                disabled={createMemberMutation.isPending}
              >
                {t("rbac.addMember")}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      {/* Per-User Workspace Access & Role Override Modal */}
      <Dialog
        open={Boolean(wsAccessUser)}
        onOpenChange={(open) => {
          if (!open) setWsAccessUser(null);
        }}
      >
        <DialogContent className="max-w-lg rounded-2xl">
          <DialogHeader>
            <DialogTitle>
              {t("rbac.manageWorkspacesTitle", { name: wsAccessUser?.username ?? "" })}
            </DialogTitle>
            <DialogDescription>{t("rbac.manageWorkspacesDesc")}</DialogDescription>
          </DialogHeader>
          <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
            {tenants.map((tn) => {
              const checked = wsDraftIds.includes(tn.tenant_id);
              const overrideRole = wsDraftRoles[tn.tenant_id] ?? "";
              return (
                <div
                  key={tn.tenant_id}
                  className={cn(
                    "flex flex-col sm:flex-row sm:items-center justify-between gap-2 rounded-lg border px-3 py-2",
                    checked ? "border-hairline-strong bg-card" : "border-hairline bg-sidebar/20",
                  )}
                >
                  <label className="flex items-center gap-2 text-xs text-fg cursor-pointer min-w-0">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) => {
                        setWsDraftIds((prev) =>
                          e.target.checked
                            ? [...prev, tn.tenant_id]
                            : prev.length > 1
                              ? prev.filter((id) => id !== tn.tenant_id)
                              : prev,
                        );
                      }}
                      className="h-3.5 w-3.5 rounded accent-fg"
                    />
                    <span className="truncate font-medium">{tn.name}</span>
                    <span className="font-mono text-[10px] text-fg-muted">{tn.slug}</span>
                  </label>

                  <OptionSelect
                    className="w-40"
                    size="sm"
                    disabled={!checked}
                    value={overrideRole}
                    onValueChange={(next) => {
                      const val = next as UserRole | "";
                      setWsDraftRoles((prev) => {
                        const roles = { ...prev };
                        if (!val) delete roles[tn.tenant_id];
                        else roles[tn.tenant_id] = val;
                        return roles;
                      });
                    }}
                    options={[
                      {
                        value: "",
                        label: t("rbac.workspaceRoleInherit", { role: wsAccessUser?.role ?? "member" }),
                      },
                      { value: "member", label: "member" },
                      { value: "viewer", label: "viewer" },
                      { value: "admin", label: t("rbac.roleWorkspaceAdmin") },
                    ]}
                  />
                </div>
              );
            })}
          </div>
          <div className="mt-4 flex justify-end gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => setWsAccessUser(null)}>
              {t("shell.cancel")}
            </Button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={updateUserMutation.isPending || wsDraftIds.length === 0}
              onClick={() => {
                if (!wsAccessUser) return;
                updateUserMutation.mutate({
                  userId: wsAccessUser.user_id,
                  tenant_ids: wsDraftIds,
                  tenant_roles: wsDraftRoles,
                });
              }}
            >
              {t("settings.save")}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      {/* Delete Member Confirmation */}
      <ConfirmDialog
        open={Boolean(deleteUserTarget)}
        onOpenChange={(open) => {
          if (!open) setDeleteUserTarget(null);
        }}
        title={t("rbac.confirmDeleteMemberTitle", { name: deleteUserTarget?.username ?? "" })}
        description={t("rbac.confirmDeleteMemberDesc")}
        preview={deleteUserTarget?.email}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("chat.confirmDeleteBtn")}
        pending={deleteMemberMutation.isPending}
        onConfirm={() => {
          if (deleteUserTarget) deleteMemberMutation.mutate(deleteUserTarget.user_id);
        }}
      />

      {/* User Role / Active Status Change Confirmation */}
      <ConfirmDialog
        open={Boolean(pendingUserChange)}
        onOpenChange={(open) => {
          if (!open) setPendingUserChange(null);
        }}
        title={t("rbac.confirmUserChangeTitle")}
        description={
          pendingUserChange?.role
            ? t("rbac.confirmUserRoleDesc", {
                name: pendingUserChange.user.username,
                from: pendingUserChange.user.role,
                to: pendingUserChange.role,
              })
            : pendingUserChange?.is_active === false
              ? t("rbac.confirmUserDisableDesc", { name: pendingUserChange.user.username })
              : t("rbac.confirmUserEnableDesc", { name: pendingUserChange?.user.username ?? "" })
        }
        preview={pendingUserChange?.user.email}
        cancelLabel={t("shell.cancel")}
        confirmLabel={t("rbac.confirmApply")}
        variant={pendingUserChange?.is_active === false ? "danger" : "primary"}
        pending={updateUserMutation.isPending}
        onConfirm={() => {
          if (!pendingUserChange) return;
          updateUserMutation.mutate({
            userId: pendingUserChange.user.user_id,
            role: pendingUserChange.role,
            is_active: pendingUserChange.is_active,
          });
        }}
      />
    </div>
  );
}
